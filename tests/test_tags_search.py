import pytest

from docmanager import scanner, search, tags


@pytest.fixture
def docs(conn, source):
    sid, root = source
    for name, data in [("tax statement 2025.pdf", b"1"), ("invoice café.pdf", b"22"),
                       ("holiday.jpg", b"333")]:
        (root / name).write_bytes(data)
    scanner.scan_local_source(conn, sid)
    return conn


def doc_id(conn, name):
    return conn.execute("SELECT id FROM documents WHERE name = ?", (name,)).fetchone()["id"]


def names(result):
    return {i["name"] for i in result["items"]}


def test_tag_crud_and_validation(docs):
    conn = docs
    tid = tags.create_tag(conn, "tax", "#FF0000")
    with pytest.raises(tags.TagError):
        tags.create_tag(conn, "tax")
    with pytest.raises(tags.TagError):
        tags.create_tag(conn, "bad", "red")
    with pytest.raises(tags.TagError):
        tags.create_tag(conn, "  ")
    with pytest.raises(tags.TagError):
        tags.create_tag(conn, "a::b")
    with pytest.raises(tags.TagError):
        tags.create_tag(conn, "FileYear:2030")  # reserved for automatic tags
    assert tags.create_tag(conn, "fileyearbook") > 0  # only the first segment is reserved
    tags.update_tag(conn, tid, name="taxes", color="#00ff00")
    row = [t for t in tags.list_tags(conn) if t["id"] == tid][0]
    assert row["name"] == "taxes" and row["color"] == "#00ff00"
    with pytest.raises(LookupError):
        tags.update_tag(conn, 9999, name="x")


def test_automatic_tags_cannot_be_renamed_but_recolored(docs):
    auto = docs.execute("SELECT id FROM tags WHERE kind = 'fileyear'").fetchone()["id"]
    with pytest.raises(tags.TagError):
        tags.update_tag(docs, auto, name="mine")
    tags.update_tag(docs, auto, color="#123456")


def test_hierarchy_name_normalised_and_get_or_create(docs):
    tid, created = tags.get_or_create_tag(docs, "Tax : 2025 ")
    assert created
    assert docs.execute("SELECT name FROM tags WHERE id = ?", (tid,)).fetchone()[0] == "Tax:2025"
    assert tags.get_or_create_tag(docs, "tax:2025") == (tid, False)  # case-insensitive match


def test_add_by_name_creates_and_tags(docs):
    ids = [doc_id(docs, "holiday.jpg"), doc_id(docs, "invoice café.pdf")]
    r = tags.add_by_name(docs, ids, "travel", "#112233")
    assert r["created"] and r["added"] == 2
    r2 = tags.add_by_name(docs, ids[:1], "Travel")
    assert not r2["created"] and r2["added"] == 0


def test_batch_add_remove(docs):
    conn = docs
    t1 = tags.create_tag(conn, "tax")
    ids = [doc_id(conn, "tax statement 2025.pdf"), doc_id(conn, "holiday.jpg")]
    assert tags.batch_update(conn, ids, add=[t1]) == {"documents": 2, "added": 2, "removed": 0}
    assert tags.batch_update(conn, ids, add=[t1])["added"] == 0  # idempotent
    assert tags.batch_update(conn, ids[:1], remove=[t1])["removed"] == 1
    with pytest.raises(tags.TagError):
        tags.batch_update(conn, ids, add=[t1], remove=[t1])
    with pytest.raises(LookupError):
        tags.batch_update(conn, ids, add=[9999])


def test_tag_filter_and_or(docs):
    conn = docs
    tax, y25 = tags.create_tag(conn, "tax"), tags.create_tag(conn, "y2025")
    a, b = doc_id(conn, "tax statement 2025.pdf"), doc_id(conn, "invoice café.pdf")
    tags.batch_update(conn, [a, b], add=[tax])
    tags.batch_update(conn, [a], add=[y25])
    assert names(search.search_documents(conn, tag_ids=[tax, y25], logic="and")) == {
        "tax statement 2025.pdf"}
    assert names(search.search_documents(conn, tag_ids=[tax, y25], logic="or")) == {
        "tax statement 2025.pdf", "invoice café.pdf"}
    with pytest.raises(ValueError):
        search.search_documents(conn, logic="xor")


def test_keyword_search_prefix_diacritics_and_text(docs):
    conn = docs
    assert names(search.search_documents(conn, q="tax")) == {"tax statement 2025.pdf"}
    assert names(search.search_documents(conn, q="cafe")) == {"invoice café.pdf"}
    d = doc_id(conn, "holiday.jpg")
    conn.execute("UPDATE documents_fts SET text = ? WHERE doc_id = ?", ("Rechnung Zahnarzt Basel", d))
    res = search.search_documents(conn, q="zahnarzt")
    assert names(res) == {"holiday.jpg"} and "Zahnarzt" in res["items"][0]["snippet"]
    search.search_documents(conn, q='"( OR AND *')  # hostile input must not break FTS syntax


def test_keyword_plus_tags_and_sorting(docs):
    conn = docs
    t = tags.create_tag(conn, "x")
    tags.batch_update(conn, [doc_id(conn, "holiday.jpg")], add=[t])
    assert search.search_documents(conn, q="tax", tag_ids=[t])["total"] == 0
    res = search.search_documents(conn, sort="name", descending=False)
    listed = [i["name"] for i in res["items"]]
    assert listed == sorted(listed, key=str.lower)
    with pytest.raises(ValueError):
        search.search_documents(conn, sort="bogus")


def test_recent_window_and_status(docs):
    conn = docs
    assert search.search_documents(conn, since_days=1)["total"] == 3
    conn.execute("UPDATE documents SET first_seen_at = '2000-01-01T00:00:00+00:00' "
                 "WHERE name = 'holiday.jpg'")
    assert search.search_documents(conn, since_days=1)["total"] == 2
    conn.execute("UPDATE documents SET status = 'deleted' WHERE name = 'holiday.jpg'")
    assert search.search_documents(conn)["total"] == 2
    assert search.search_documents(conn, status="deleted")["total"] == 1
    assert search.search_documents(conn, status="all")["total"] == 3
