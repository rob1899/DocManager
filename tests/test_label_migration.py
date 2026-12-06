import json

from docmanager import db


def test_v3_abbreviates_labels_and_renames_tags_in_place(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    conn.execute("PRAGMA user_version = 2")  # pretend this database predates the abbreviation
    roots = [{"label": "OneDrive", "path": "C:/o"}, {"label": "GoogleDrive", "path": "G:/My Drive"},
             {"label": "Other", "path": "D:/x"}]
    conn.execute("INSERT INTO settings(key, value) VALUES('location.roots', ?)", (json.dumps(roots),))
    for name in ("OneDrive", "OneDrive:Ramiere 7", "GoogleDrive:Familie", "OneDriveBackup", "Other:OneDrive"):
        conn.execute("INSERT INTO tags(name, kind) VALUES(?, 'location')", (name,))
    conn.execute("INSERT INTO tags(name, kind) VALUES('OneDrive:user', 'user')")  # user tags stay as they are
    conn.commit()
    conn.close()

    conn = db.connect(path)
    names = {r["name"] for r in conn.execute("SELECT name FROM tags")}
    assert names == {"OD", "OD:Ramiere 7", "GD:Familie", "OneDriveBackup", "Other:OneDrive", "OneDrive:user"}
    saved = json.loads(conn.execute("SELECT value FROM settings WHERE key='location.roots'").fetchone()[0])
    assert [r["label"] for r in saved] == ["OD", "GD", "Other"]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.close()


def test_v3_does_not_merge_into_an_existing_abbreviated_tree(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    conn.execute("PRAGMA user_version = 2")
    for name in ("OneDrive", "OD"):
        conn.execute("INSERT INTO tags(name, kind) VALUES(?, 'location')", (name,))
    conn.commit()
    conn.close()
    conn = db.connect(path)  # must not raise a UNIQUE violation
    assert {r["name"] for r in conn.execute("SELECT name FROM tags")} == {"OneDrive", "OD"}
    conn.close()
