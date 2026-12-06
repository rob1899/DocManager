import sqlite3

from docmanager import backup, db, scan_service, settings


def make_db(tmp_path, **cfg):
    path = tmp_path / "data" / "t.db"
    conn = db.connect(path)
    conn.execute("INSERT INTO tags(name) VALUES('keepme')")
    conn.commit()
    for k, v in cfg.items():
        settings.set_value(conn, k.replace("__", "."), v)
    conn.close()
    return path


def test_backup_is_a_valid_copy_in_default_folder(tmp_path):
    path = make_db(tmp_path)
    r = backup.run_backup(path)
    assert r["errors"] == [] and len(r["files"]) == 1
    assert r["files"][0].startswith(str(tmp_path / "data" / "backups"))
    copy = sqlite3.connect(r["files"][0])
    assert copy.execute("SELECT name FROM tags").fetchone()[0] == "keepme"
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    copy.close()
    conn = db.open_conn(path)
    assert "1 copies" in settings.get(conn, "backup.last")
    conn.close()


def test_local_and_mirror_copies_and_retention(tmp_path):
    local, mirror = tmp_path / "loc", tmp_path / "gd" / "sub"
    path = make_db(tmp_path, backup__local_dir=str(local), backup__gdrive_folder=str(mirror),
                   backup__retention=2)
    for old in ("20200101-000000", "20200102-000000", "20200103-000000"):  # pre-existing, oldest
        for folder in (local, mirror):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"docmanager-{old}.db").write_bytes(b"x")
    (local / "unrelated.db").write_bytes(b"x")  # foreign files are never pruned
    r = backup.run_backup(path)
    assert len(r["files"]) == 2 and r["errors"] == []
    for folder in (local, mirror):
        kept = sorted(p.name for p in folder.glob("docmanager-*.db"))
        assert len(kept) == 2 and kept[0] == "docmanager-20200103-000000.db"
        assert not list(folder.glob("*.part"))
    assert (local / "unrelated.db").exists()


def test_unreachable_mirror_is_reported_not_fatal(tmp_path):
    blocker = tmp_path / "file.txt"
    blocker.write_text("x")  # a file where the mirror folder should be
    path = make_db(tmp_path, backup__gdrive_folder=str(blocker / "sub"))
    r = backup.run_backup(path)
    assert len(r["files"]) == 1 and r["errors"] and r["errors"][0].startswith("Mirror folder")


def test_daily_auto_scan_triggers_backup_but_manual_scan_does_not(tmp_path):
    path = make_db(tmp_path, ocr__enabled=False)
    scan_service.run_sync(path, "manual")
    assert not (tmp_path / "data" / "backups").exists()
    scan_service.run_sync(path, "auto")
    assert len(list((tmp_path / "data" / "backups").glob("docmanager-*.db"))) == 1
    conn = db.open_conn(path)
    settings.set_value(conn, "backup.auto_after_scan", False)
    conn.close()
    for f in (tmp_path / "data" / "backups").glob("*.db"):
        f.unlink()
    scan_service.run_sync(path, "auto")
    assert not list((tmp_path / "data" / "backups").glob("*.db"))


def test_backup_api(tmp_path, monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    path = make_db(tmp_path, ocr__enabled=False)
    monkeypatch.setenv("DOCMANAGER_DB", str(path))
    monkeypatch.setenv("DOCMANAGER_NO_AUTOSCAN", "1")
    from docmanager import deps, main, routes_docs, routes_ocr
    for m in (deps, routes_docs, routes_ocr, main):
        importlib.reload(m)
    with TestClient(main.app) as c:
        r = c.post("/api/backup/run")
        assert r.status_code == 200 and len(r.json()["files"]) == 1
        assert "1 copies" in c.get("/api/settings").json()["backup.last"]
