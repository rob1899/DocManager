import datetime
import sqlite3

from docmanager import autotags, db, scan_service, scanner, settings

ROOTS = [{"label": "OneDrive", "path": r"C:\Users\Rob\OneDrive"},
         {"label": "OneDrive Sub", "path": r"C:\Users\Rob\OneDrive\Special"},
         {"label": "GoogleDrive", "path": r"G:\My Drive"}]


def test_location_ancestors_use_roots():
    f = autotags.location_ancestors
    assert f(r"C:\Users\Rob\OneDrive\Ramiere 5\Tax\a.pdf", ROOTS) == [
        "OneDrive", "OneDrive:Ramiere 5", "OneDrive:Ramiere 5:Tax"]
    assert f(r"C:\Users\Rob\OneDrive\a.pdf", ROOTS) == ["OneDrive"]
    assert f(r"g:\my drive\Familie\Julien\a.pdf", ROOTS) == [
        "GoogleDrive", "GoogleDrive:Familie", "GoogleDrive:Familie:Julien"]  # case-insensitive
    assert f(r"C:\Users\Rob\OneDrive\Special\X\a.pdf", ROOTS)[0] == "OneDrive Sub"  # longest root
    assert f(r"C:\Users\Rob\OneDriveBackup\a.pdf", ROOTS) == [
        "Local", "Local:C", "Local:C:Users", "Local:C:Users:Rob", "Local:C:Users:Rob:OneDriveBackup"]


def test_colon_in_folder_name_is_sanitised():
    assert autotags.location_ancestors(r"G:\My Drive\A:B\x.pdf", ROOTS)[-1] == "GoogleDrive:A-B"


def test_scan_creates_location_tags_with_color_and_backfills(conn, source):
    sid, root = source
    (root / "Tax" / "2025").mkdir(parents=True)
    (root / "Tax" / "2025" / "a.pdf").write_bytes(b"1")
    settings.set_value(conn, "location.roots", [{"label": "Home", "path": str(root)}])
    settings.set_value(conn, "tags.location_color", "#abcdef")
    scanner.scan_local_source(conn, sid)
    rows = {r["name"]: r["color"] for r in conn.execute("SELECT name, color FROM tags WHERE kind='location'")}
    assert rows == {"Home": "#abcdef", "Home:Tax": "#abcdef", "Home:Tax:2025": "#abcdef"}
    # a document without location tags (e.g. scanned by an older version) is backfilled
    conn.execute("DELETE FROM document_tags WHERE tag_id IN (SELECT id FROM tags WHERE kind='location')")
    scanner.scan_local_source(conn, sid)
    assert conn.execute("SELECT COUNT(*) FROM document_tags dt JOIN tags t ON t.id=dt.tag_id "
                        "WHERE t.kind='location'").fetchone()[0] == 3


def test_retag_when_roots_change(conn, source):
    sid, root = source
    (root / "Sub").mkdir()
    (root / "Sub" / "a.pdf").write_bytes(b"1")
    scanner.scan_local_source(conn, sid)
    settings.set_value(conn, "location.roots", [{"label": "Mirror", "path": str(root)}])
    autotags.retag_locations(conn)
    names = {r["name"] for r in conn.execute("SELECT name FROM tags WHERE kind='location'")}
    assert names == {"Mirror", "Mirror:Sub"}  # old Local:* tags are gone


def test_migration_keeps_existing_tags_and_links(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(db._SCHEMA_A + db.TAGS_DDL.format(name="tags").replace(
        ",'location'", "") + ";" + db._SCHEMA_B)
    old.execute("INSERT INTO sources(type,name,root) VALUES('local','s','x')")
    old.execute("INSERT INTO documents(source_id,path,name,size,first_seen_at) VALUES(1,'p','n',1,'t')")
    old.execute("INSERT INTO tags(name,kind) VALUES('fileyear:2024','fileyear')")
    old.execute("INSERT INTO document_tags(document_id,tag_id) VALUES(1,1)")
    old.commit()
    old.close()
    conn = db.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM document_tags").fetchone()[0] == 1
    conn.execute("INSERT INTO tags(name,kind) VALUES('OneDrive','location')")  # now allowed
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    db.connect(path).close()  # idempotent


def test_auto_scan_once_per_day(tmp_path):
    path = tmp_path / "t.db"
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.pdf").write_bytes(b"1")
    conn = db.connect(path)
    conn.execute("INSERT INTO sources(type,name,root) VALUES('local','s',?)", (str(root),))
    conn.commit()
    settings.set_value(conn, "ocr.auto_after_scan", False)  # no background OCR thread in this test
    assert scan_service.maybe_auto_scan(path) is True
    assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
    assert settings.get(conn, "scan.last_auto_date") == datetime.date.today().isoformat()
    assert scan_service.maybe_auto_scan(path) is False  # same day: no second scan
    settings.set_value(conn, "scan.last_auto_date", "2000-01-01")
    settings.set_value(conn, "scan.auto_daily", False)
    assert scan_service.maybe_auto_scan(path) is False  # disabled
    settings.set_value(conn, "scan.auto_daily", True)
    assert scan_service.maybe_auto_scan(path) is True  # new day


def test_failing_source_does_not_stop_others(conn, source):
    sid, root = source
    (root / "a.pdf").write_bytes(b"1")
    conn.execute("INSERT INTO sources(type,name,root) VALUES('local','gone',?)", (str(root / "nope"),))
    conn.commit()
    res = scan_service.scan_all(conn)
    assert "error" in res["gone"] and res["t"]["new"] == 1


def test_manual_scan_rejected_while_running(tmp_path):
    assert scan_service._lock.acquire(blocking=False)
    try:
        assert scan_service.start(tmp_path / "x.db") is False
    finally:
        scan_service._lock.release()
