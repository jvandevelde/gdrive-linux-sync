from gdrivesync.state import Item, StateDB


def test_upsert_and_lookup():
    db = StateDB(":memory:")
    item = Item("f1", "root", "a.txt", "a.txt", False, "text/plain", md5="abc", size=3)
    db.upsert(item)
    assert db.by_id("f1") == item
    assert db.by_path("a.txt") == item

    item.name = item.rel_path = "b.txt"
    db.upsert(item)
    assert db.by_path("a.txt") is None
    assert db.by_path("b.txt").file_id == "f1"
    assert [i.file_id for i in db.children("root")] == ["f1"]

    db.delete("f1")
    assert db.all() == []


def test_page_token():
    db = StateDB(":memory:")
    assert db.page_token is None
    db.page_token = "123"
    assert db.page_token == "123"


def _add(db, rel, folder=False):
    db.upsert(Item(rel, None, rel.rsplit("/", 1)[-1], rel, folder, "text/plain"))


def test_folder_queries_with_tricky_names():
    db = StateDB(":memory:")
    for rel in ["a", "a/x.txt", "a/sub", "a/sub/y", "a b", "a b/z", "a-1", "a-1/w", "a0",
                "a.txt", "é", "é/ü.txt", "top.txt"]:
        _add(db, rel, folder="." not in rel.rsplit("/", 1)[-1])
    names = lambda items: sorted(i.rel_path for i in items)  # noqa: E731
    assert names(db.in_dir("")) == ["a", "a b", "a-1", "a.txt", "a0", "top.txt", "é"]
    assert names(db.in_dir("a")) == ["a/sub", "a/x.txt"]
    assert names(db.in_dir("a/sub")) == ["a/sub/y"]
    assert names(db.in_dir("é")) == ["é/ü.txt"]
    assert names(db.descendants("a")) == ["a/sub", "a/sub/y", "a/x.txt"]
    assert names(db.descendants("a b")) == ["a b/z"]
    assert db.count_files() == 4


def test_schema_1_is_migrated(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)  # a schema-1 DB as milestone 4 wrote it
    conn.executescript("""
        CREATE TABLE items (file_id TEXT PRIMARY KEY, parent_id TEXT, name TEXT NOT NULL,
            rel_path TEXT NOT NULL UNIQUE, is_folder INTEGER NOT NULL, mime_type TEXT NOT NULL,
            md5 TEXT, size INTEGER, remote_rev TEXT, remote_mtime TEXT, local_mtime_ns INTEGER,
            local_size INTEGER);
        CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO kv VALUES ('schema_version', '1'), ('page_token', '42');
        INSERT INTO items (file_id, name, rel_path, is_folder, mime_type)
            VALUES ('d', 'Docs', 'Docs', 1, 'f'), ('f', 'x.txt', 'Docs/x.txt', 0, 't');
    """)
    conn.commit()
    conn.close()
    db = StateDB(path)
    assert db.get("schema_version") == "2" and db.page_token == "42"
    assert [i.file_id for i in db.in_dir("Docs")] == ["f"]
    assert db.by_id("f").rel_path == "Docs/x.txt"
    db.close()
    StateDB(path).close()  # reopening a migrated DB is a no-op
