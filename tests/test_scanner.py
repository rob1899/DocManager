import os

import pytest

from docmanager import db, scanner, settings


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


@pytest.fixture
def source(conn, tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    sid = conn.execute(
        "INSERT INTO sources(type, name, root) VALUES('local','t',?)", (str(root),)).lastrowid
    conn.commit()
    return sid, root


def active_paths(conn):
    return {r["path"] for r in conn.execute("SELECT path FROM documents WHERE status='active'")}


def test_new_files_and_fileyear_tag(conn, source):
    sid, root = source
    (root / "a.pdf").write_bytes(b"aaa")
    (root / "ignore.xyz").write_bytes(b"zzz")
    stats = scanner.scan_local_source(conn, sid)
    assert stats["new"] == 1
    tags = [r["name"] for r in conn.execute("SELECT name FROM tags")]
    assert len(tags) == 1 and tags[0].startswith("fileyear:")
    assert scanner.scan_local_source(conn, sid)["new"] == 0


def test_move_detected_and_tags_kept(conn, source):
    sid, root = source
    f = root / "a.pdf"
    f.write_bytes(b"content")
    scanner.scan_local_source(conn, sid)
    doc_id = conn.execute("SELECT id FROM documents").fetchone()["id"]
    (root / "sub").mkdir()
    os.replace(f, root / "sub" / "b.pdf")
    stats = scanner.scan_local_source(conn, sid)
    assert stats["moved"] == 1 and stats["new"] == 0 and stats["deleted"] == 0
    row = conn.execute("SELECT * FROM documents").fetchone()
    assert row["id"] == doc_id and row["path"].endswith("b.pdf") and row["status"] == "active"
    assert conn.execute("SELECT COUNT(*) c FROM document_tags").fetchone()["c"] == 1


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


def test_settings_defaults_and_override(conn):
    assert settings.get(conn, "tags.filter_logic") == "and"
    settings.set_value(conn, "tags.filter_logic", "or")
    assert settings.get_all(conn)["tags.filter_logic"] == "or"
    with pytest.raises(KeyError):
        settings.set_value(conn, "nope", 1)
