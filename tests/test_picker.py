import os

from docmanager import routes_fs, scan_service

from test_api import client, wait_scan  # noqa: F401  (fixture + helper)


def test_list_dirs_sorted_dirs_only_and_parent(tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "A").mkdir()
    (tmp_path / "$Recycle").mkdir()
    (tmp_path / "file.txt").write_text("x")
    r = routes_fs.list_dirs(str(tmp_path))
    assert [d["name"] for d in r["dirs"]] == ["A", "b"]  # sorted case-insensitively, no files/hidden
    assert r["parent"] == str(tmp_path.parent)


def test_list_dirs_drive_list_and_drive_root_parent():
    roots = routes_fs.list_dirs("")
    assert roots["parent"] is None and roots["dirs"]
    top = roots["dirs"][0]["path"]
    assert routes_fs.list_dirs(top)["parent"] == ""  # the parent of a drive root is the drive list


def test_list_dirs_rejects_missing_folder(tmp_path):
    try:
        routes_fs.list_dirs(str(tmp_path / "nope"))
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_fs_api_error(client):  # noqa: F811
    assert client.get("/api/fs/list", params={"path": str(client.root / "nope")}).status_code == 400
    assert client.get("/api/fs/list", params={"path": str(client.root)}).json()["dirs"] == []


def make_folders(client):  # noqa: F811
    paths = []
    for name in ("one", "two", "three"):
        d = client.root / name
        d.mkdir()
        (d / f"{name}.pdf").write_bytes(b"%PDF-1.4 " + name.encode())
        paths.append(str(d))
    return paths


def test_bulk_add_skips_duplicates_and_missing(client):  # noqa: F811
    one, two, _ = make_folders(client)
    r = client.post("/api/sources/bulk", json={"roots": [one, two, one, str(client.root / "nope")]}).json()
    assert [a["name"] for a in r["added"]] == ["one", "two"]
    assert sorted(s["reason"] for s in r["skipped"]) == ["Already added", "Folder does not exist"]
    again = client.post("/api/sources/bulk", json={"roots": [one.upper() if os.name == "nt" else one]}).json()
    assert again["added"] == [] and again["skipped"][0]["reason"] == "Already added"
    assert len(client.get("/api/sources").json()) == 2


def test_scan_only_selected_sources_even_if_disabled(client):  # noqa: F811
    one, two, three = make_folders(client)
    ids = [a["id"] for a in client.post("/api/sources/bulk", json={"roots": [one, two, three]}).json()["added"]]
    client.patch(f"/api/sources/{ids[1]}", json={"enabled": False})

    assert client.post("/api/scan", json={"source_ids": [ids[1]]}).json()["started"]
    s = wait_scan(client)
    assert list(s["results"]) == ["two"]  # only the ticked (disabled) folder was scanned
    assert client.get("/api/documents").json()["total"] == 1

    scan_service._status["finished_at"] = None
    assert client.post("/api/scan").json()["started"]  # no body: all enabled sources
    s = wait_scan(client)
    assert sorted(s["results"]) == ["one", "three"]
    assert client.get("/api/documents").json()["total"] == 3  # "two" kept, "one" and "three" added
