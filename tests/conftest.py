import pytest

from docmanager import db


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
