import importlib
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCMANAGER_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("DOCMANAGER_NO_AUTOSCAN", "1")
    from docmanager import db, deps, main, routes_docs, routes_ocr, settings
    importlib.reload(deps)
    importlib.reload(routes_docs)
    importlib.reload(routes_ocr)
    importlib.reload(main)
    c0 = db.connect(tmp_path / "t.db")
    settings.set_value(c0, "ocr.auto_after_scan", False)  # keep API tests free of OCR threads
    c0.close()
    root = tmp_path / "docs"
    root.mkdir()
    (root / "report.pdf").write_bytes(b"%PDF-1.4 test")
    (root / "photo.jpg").write_bytes(b"jpg")
    with TestClient(main.app) as c:
        c.root = root
        yield c


def wait_scan(client):
    for _ in range(100):
        s = client.get("/api/scan/status").json()
        if not s["running"] and s["finished_at"]:
            return s
        time.sleep(0.05)
    raise AssertionError("scan did not finish")


def test_full_flow(client):
    assert client.get("/").status_code == 200
    bad = client.post("/api/sources", json={"name": "x", "root": str(client.root / "nope")})
    assert bad.status_code == 400
    assert client.post("/api/sources", json={"name": "docs", "root": str(client.root)}).status_code == 200
    assert client.post("/api/scan").json()["started"] is True
    assert wait_scan(client)["results"]["docs"]["new"] == 2

    docs = client.get("/api/documents").json()
    assert docs["total"] == 2
    ids = [d["id"] for d in docs["items"]]
    assert any(t["kind"] == "location" for t in docs["items"][0]["tags"])

    r = client.post("/api/tags/add-by-name", json={"document_ids": ids, "name": "Tax:2025"})
    assert r.json()["created"] and r.json()["added"] == 2
    again = client.post("/api/tags/add-by-name", json={"document_ids": ids, "name": "tax:2025"}).json()
    assert not again["created"] and again["added"] == 0
    assert client.post("/api/tags/add-by-name", json={"document_ids": ids, "name": "fileyear:1"}).status_code == 400
    tag_id = r.json()["tag_id"]

    found = client.get(f"/api/documents?q=report&tag_ids={tag_id}&logic=and").json()
    assert found["total"] == 1
    assert client.get("/api/documents?logic=bad").status_code == 400

    assert client.post("/api/tags", json={"name": "x", "color": "nope"}).status_code == 400
    assert client.post("/api/tags", json={"name": "Tax:2025"}).status_code == 409

    s = client.put("/api/settings", json={"tags.filter_logic": "or"}).json()
    assert s["tags.filter_logic"] == "or"
    assert client.put("/api/settings", json={"bogus": 1}).status_code == 400
    assert client.put("/api/settings", json={"tags.filter_logic": "or", "backup.retention": 0}).status_code == 400

    tags = client.get("/api/tags").json()
    assert [t for t in tags if t["name"] == "Tax:2025"][0]["count"] == 2
    assert client.delete(f"/api/tags/{tag_id}").status_code == 200


def test_changing_location_roots_retags(client):
    client.post("/api/sources", json={"name": "docs", "root": str(client.root)})
    client.post("/api/scan")
    wait_scan(client)
    client.put("/api/settings", json={"location.roots": [{"label": "Mirror", "path": str(client.root)}]})
    names = {t["name"] for t in client.get("/api/tags").json() if t["kind"] == "location"}
    assert names == {"Mirror"}


def test_changing_auto_tag_color_recolors_existing_tags(client):
    client.post("/api/sources", json={"name": "docs", "root": str(client.root)})
    client.post("/api/scan")
    wait_scan(client)
    client.put("/api/settings", json={"tags.location_color": "#AA0000"})
    colors = {t["color"] for t in client.get("/api/tags").json() if t["kind"] == "location"}
    assert colors == {"#aa0000"}
    others = {t["color"] for t in client.get("/api/tags").json() if t["kind"] == "fileyear"}
    assert "#aa0000" not in others


def test_open_document_uses_configured_viewer(client, monkeypatch, tmp_path):
    from docmanager import routes_docs
    client.post("/api/sources", json={"name": "docs", "root": str(client.root)})
    client.post("/api/scan")
    wait_scan(client)
    docs = {d["name"]: d["id"] for d in client.get("/api/documents").json()["items"]}
    launched = []
    monkeypatch.setattr(routes_docs.subprocess, "Popen", lambda args, **kw: launched.append(args))
    monkeypatch.setattr(routes_docs.os, "startfile", lambda p: launched.append(["default", p]),
                        raising=False)

    viewer = tmp_path / "viewer.exe"
    viewer.write_bytes(b"")
    client.put("/api/settings", json={"viewer.pdf_path": str(viewer)})
    assert client.post(f"/api/documents/{docs['report.pdf']}/open").status_code == 200
    assert launched[-1][0] == str(viewer) and launched[-1][1].endswith("report.pdf")
    client.post(f"/api/documents/{docs['photo.jpg']}/open")
    assert launched[-1][0] == "default"  # non-PDFs use the Windows default application

    client.put("/api/settings", json={"viewer.pdf_path": str(tmp_path / "missing.exe")})
    assert client.post(f"/api/documents/{docs['report.pdf']}/open").status_code == 400
    assert client.post("/api/documents/9999/open").status_code == 404
    (client.root / "report.pdf").unlink()
    client.put("/api/settings", json={"viewer.pdf_path": str(viewer)})
    assert client.post(f"/api/documents/{docs['report.pdf']}/open").status_code == 404
