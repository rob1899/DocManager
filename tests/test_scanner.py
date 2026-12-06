import os

import pytest

from docmanager import scanner, settings


def tag_names(conn, kind=None):
    sql = "SELECT name FROM tags" + (" WHERE kind = ?" if kind else "")
    return {r["name"] for r in conn.execute(sql, (kind,) if kind else ())}


def test_new_files_and_fileyear_tag(conn, source):
    sid, root = source
    (root / "a.pdf").write_bytes(b"aaa")
    (root / "ignore.xyz").write_bytes(b"zzz")
    assert scanner.scan_local_source(conn, sid)["new"] == 1
    years = tag_names(conn, "fileyear")
    assert len(years) == 1 and next(iter(years)).startswith("fileyear:")
    assert scanner.scan_local_source(conn, sid)["new"] == 0


def test_move_detected_and_tags_kept(conn, source):
    sid, root = source
    f = root / "a.pdf"
    f.write_bytes(b"content")
    scanner.scan_local_source(conn, sid)
    doc_id = conn.execute("SELECT id FROM documents").fetchone()["id"]
    n_before = conn.execute("SELECT COUNT(*) c FROM document_tags").fetchone()["c"]
    (root / "sub").mkdir()
    os.replace(f, root / "sub" / "b.pdf")
    stats = scanner.scan_local_source(conn, sid)
    assert stats["moved"] == 1 and stats["new"] == 0 and stats["deleted"] == 0
    row = conn.execute("SELECT * FROM documents").fetchone()
    assert row["id"] == doc_id and row["path"].endswith("b.pdf") and row["status"] == "active"
    # the location tags follow the file to its new folder, the year tag stays
    assert any(n.endswith(":sub") for n in tag_names(conn, "location"))
    assert conn.execute("SELECT COUNT(*) c FROM document_tags").fetchone()["c"] == n_before + 1


def test_delete_marked_and_restored(conn, source):
    sid, root = source
    f = root / "a.pdf"
    f.write_bytes(b"content")
    scanner.scan_local_source(conn, sid)
    f.unlink()
    assert scanner.scan_local_source(conn, sid)["deleted"] == 1
    assert conn.execute("SELECT status FROM documents").fetchone()["status"] == "deleted"
    f.write_bytes(b"content")
    stats = scanner.scan_local_source(conn, sid)
    assert stats["restored"] == 1 and stats["new"] == 0


def test_changed_file_rehashed(conn, source):
    sid, root = source
    f = root / "a.pdf"
    f.write_bytes(b"one")
    scanner.scan_local_source(conn, sid)
    f.write_bytes(b"two!")
    assert scanner.scan_local_source(conn, sid)["changed"] == 1


def test_unreadable_folder_aborts_scan_without_marking_deleted(conn, source, monkeypatch):
    sid, root = source
    (root / "a.pdf").write_bytes(b"x")
    scanner.scan_local_source(conn, sid)
    real_walk = os.walk

    def failing_walk(top, onerror=None, **kw):
        onerror(PermissionError("denied"))
        return iter(())
    monkeypatch.setattr(scanner.os, "walk", failing_walk)
    with pytest.raises(PermissionError):
        scanner.scan_local_source(conn, sid)
    monkeypatch.setattr(scanner.os, "walk", real_walk)
    assert conn.execute("SELECT status FROM documents").fetchone()["status"] == "active"


def test_cloud_placeholder_not_hashed(conn, source, monkeypatch):
    sid, root = source
    (root / "a.pdf").write_bytes(b"cloud")
    monkeypatch.setattr(scanner, "is_cloud_placeholder", lambda st: True)
    scanner.scan_local_source(conn, sid)
    assert conn.execute("SELECT content_hash FROM documents").fetchone()[0] is None
    monkeypatch.setattr(scanner, "is_cloud_placeholder", lambda st: False)
    scanner.scan_local_source(conn, sid)  # file is now local: hash gets filled in
    assert conn.execute("SELECT content_hash FROM documents").fetchone()[0] is not None


def test_settings_defaults_validation(conn):
    assert settings.get(conn, "tags.filter_logic") == "and"
    settings.set_value(conn, "tags.filter_logic", "or")
    assert settings.get_all(conn)["tags.filter_logic"] == "or"
    with pytest.raises(KeyError):
        settings.set_value(conn, "nope", 1)
    for key, bad in [("tags.filter_logic", "xor"), ("tags.location_color", "red"),
                     ("location.roots", [{"label": "", "path": "x"}]), ("backup.retention", 0),
                     ("scan.auto_daily", "yes"), ("scan.extensions", "pdf")]:
        with pytest.raises(ValueError):
            settings.set_value(conn, key, bad)
