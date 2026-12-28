"""Deletion safeguards: folder deletions vs. changes on Drive, and mass deletions."""

import shutil

import pytest
from test_engine import DOC, env, write  # noqa: F401 — env is a fixture

from gdrivesync.daemon import Daemon
from gdrivesync.drive import FOLDER_MIME, SHORTCUT_MIME
from gdrivesync.engine import (
    FULL_CHECK_KEY, LOCAL_DELETE_KEY, REMOTE_DELETE_KEY, MassDeleteError, SyncEngine,
)
from gdrivesync.pull import LIST_FOLDERS, list_subtree


@pytest.fixture
def tree(env):  # noqa: F811
    """Work/{a.txt, notes.gdoc, sub/{b.txt, c.txt}, other/d.txt}"""
    d = env.drive
    env.work = d.add("Work", mime=FOLDER_MIME)
    env.a = d.add("a.txt", env.work["id"], data=b"a")
    env.doc = d.add("notes", env.work["id"], mime=DOC)
    env.sub = d.add("sub", env.work["id"], mime=FOLDER_MIME)
    env.b = d.add("b.txt", env.sub["id"], data=b"b")
    env.c = d.add("c.txt", env.sub["id"], data=b"c")
    env.other = d.add("other", env.work["id"], mime=FOLDER_MIME)
    env.dd = d.add("d.txt", env.other["id"], data=b"d")
    env.start()
    return env


def local(e):
    return {str(p.relative_to(e.root)) for p in e.root.rglob("*") if ".gdrivesync" not in str(p)}


def settle(e):
    """Sync until quiet; both sides must agree."""
    for _ in range(3):
        e.sync()
    stats = e.sync()
    assert not stats[0].changed and not stats[1].changed
    names = {p.removesuffix(".gdoc") for p in local(e)}
    assert names == set(e.drive.live())


def test_untouched_folder_is_trashed_in_one_go(tree):
    shutil.rmtree(tree.root / "Work")
    stats = tree.eng.local_pass()
    assert stats.trashed_remote == 1
    assert [f["name"] for f in tree.drive.files.values() if f["trashed"]] == ["Work"]
    settle(tree)
    assert local(tree) == set()


@pytest.mark.parametrize("local_first", [True, False])
def test_edited_file_survives_folder_deletion(tree, local_first):
    shutil.rmtree(tree.root / "Work")
    tree.drive.set_content(tree.b, b"edited on Drive")
    if local_first:
        assert tree.eng.local_pass().errors == []
    settle(tree)
    assert local(tree) == {"Work", "Work/sub", "Work/sub/b.txt"}
    assert (tree.root / "Work/sub/b.txt").read_bytes() == b"edited on Drive"


@pytest.mark.parametrize("local_first", [True, False])
def test_new_items_survive_folder_deletion(tree, local_first):
    shutil.rmtree(tree.root / "Work")
    new = tree.drive.add("new", tree.other["id"], mime=FOLDER_MIME)
    tree.drive.add("n.txt", new["id"], data=b"new")
    if local_first:
        assert tree.eng.local_pass().errors == []
        assert len(tree.drive.downloads) == 1
    settle(tree)
    assert local(tree) == {"Work", "Work/other", "Work/other/new", "Work/other/new/n.txt"}


@pytest.mark.parametrize("local_first", [True, False])
def test_edited_google_doc_survives(tree, local_first):
    shutil.rmtree(tree.root / "Work")
    tree.drive.edit(tree.doc, modifiedTime="2025-01-01T00:00:00.000Z")
    if local_first:
        assert tree.eng.local_pass().errors == []
    settle(tree)
    assert local(tree) == {"Work", "Work/notes.gdoc"}


def test_edited_google_doc_survives_link_deletion(tree):
    (tree.root / "Work/notes.gdoc").unlink()
    tree.drive.edit(tree.doc, modifiedTime="2025-01-01T00:00:00.000Z")
    tree.eng.local_pass()
    assert (tree.root / "Work/notes.gdoc").exists() and not tree.doc["trashed"]
    (tree.root / "Work/notes.gdoc").unlink()  # deleting it again, now up to date, works
    settle(tree)
    assert tree.doc["trashed"]


def test_file_moved_in_on_drive_survives(tree):
    f = tree.drive.add("keep.txt", data=b"k")
    tree.sync()
    shutil.rmtree(tree.root / "Work")
    tree.drive.edit(f, parents=[tree.sub["id"]])
    assert tree.eng.local_pass().errors == []
    settle(tree)
    assert local(tree) == {"Work", "Work/sub", "Work/sub/keep.txt"}


def test_file_moved_out_on_drive_is_left_alone(tree):
    shutil.rmtree(tree.root / "Work")
    tree.drive.edit(tree.b, parents=["root"])
    assert tree.eng.local_pass().errors == []
    settle(tree)
    assert local(tree) == {"b.txt"}


def test_excluded_folder_stays_on_drive(tree):
    tree.eng.excluded = {tree.sub["id"]}
    tree.sync()
    assert not (tree.root / "Work/sub").exists()
    shutil.rmtree(tree.root / "Work")
    tree.sync()
    assert set(tree.drive.live()) == {"Work", "Work/sub", "Work/sub/b.txt", "Work/sub/c.txt"}
    assert local(tree) == {"Work"}


def test_shortcut_does_not_keep_a_folder(tree):
    tree.drive.add("link", tree.sub["id"], mime=SHORTCUT_MIME)
    shutil.rmtree(tree.root / "Work")
    tree.eng.local_pass()
    assert tree.work["trashed"]


def test_folder_replaced_by_a_file(tree):
    shutil.rmtree(tree.root / "Work")
    write(tree.root / "Work", b"now a file")
    tree.drive.set_content(tree.b, b"edited on Drive")
    settle(tree)
    assert (tree.root / "Work/sub/b.txt").read_bytes() == b"edited on Drive"
    aside = [p for p in tree.root.iterdir() if "conflicted copy" in p.name]
    assert [p.read_bytes() for p in aside] == [b"now a file"]


def test_nothing_is_trashed_if_drive_cant_be_checked(tree, monkeypatch):
    shutil.rmtree(tree.root / "Work")
    tree.drive.set_content(tree.b, b"edited on Drive")
    real = tree.drive.list_children_of

    def boom(ids):
        raise RuntimeError("Drive hiccup")

    monkeypatch.setattr(tree.drive, "list_children_of", boom)
    assert len(tree.eng.local_pass().errors) == 1
    assert not any(f["trashed"] for f in tree.drive.files.values())
    monkeypatch.setattr(tree.drive, "list_children_of", real)
    settle(tree)
    assert local(tree) == {"Work", "Work/sub", "Work/sub/b.txt"}


def test_dry_run_predicts_partial_deletion(tree):
    shutil.rmtree(tree.root / "Work")
    tree.drive.set_content(tree.b, b"edited on Drive")
    dry = SyncEngine(tree.drive, tree.db.snapshot(), tree.root, settle_s=0, dry_run=True)
    dry.oplog.echo = lambda m: None
    dry.local_pass()
    assert local(tree) == set() and not any(f["trashed"] for f in tree.drive.files.values())
    tree.eng.local_pass()

    def ops(e):
        return sorted((r["op"], r["path"]) for r in e.oplog.recent)

    assert ops(dry) == ops(tree.eng)


def test_list_subtree_batches_and_orders(env):  # noqa: F811
    top = env.drive.add("top", mime=FOLDER_MIME)
    for i in range(LIST_FOLDERS + 5):
        d = env.drive.add(f"d{i}", top["id"], mime=FOLDER_MIME)
        env.drive.add("f", d["id"], data=b"x")
    seen = {top["id"]}
    out = list_subtree(env.drive, top["id"])
    for f in out:
        assert f["parents"][0] in seen
        seen.add(f["id"])
    assert len(out) == 2 * (LIST_FOLDERS + 5)


# ---------------------------------------------------------------- mass deletions


@pytest.fixture
def many(env):  # noqa: F811
    env.box = env.drive.add("Box", mime=FOLDER_MIME)
    env.fs = [env.drive.add(f"f{i}.txt", env.box["id"], data=b"x%d" % i) for i in range(5)]
    env.start()
    env.eng.mass_delete_limit = 3
    return env


@pytest.mark.parametrize("how", ["folder", "files", "moved out"])
def test_mass_delete_on_drive_is_held_back(many, how):
    if how == "folder":
        many.drive.remote_trash(many.box)
    for f in many.fs:
        if how == "files":
            many.drive.remote_trash(f)
        elif how == "moved out":
            many.drive.edit(f, parents=["someone-elses-folder"])
    token = many.db.page_token
    for _ in range(2):
        with pytest.raises(MassDeleteError):
            many.eng.remote_pass()
    assert many.db.page_token == token and many.trashed == []
    assert "5 of 5" in many.eng.errors[REMOTE_DELETE_KEY]
    write(many.root / "Box/new.txt", b"new")
    with pytest.raises(MassDeleteError):  # would go into a trashed folder
        many.eng.local_pass()
    assert many.drive.uploads == []


def test_restoring_on_drive_resumes(many):
    many.drive.remote_trash(many.box)
    with pytest.raises(MassDeleteError):
        many.eng.remote_pass()
    write(many.root / "Box/new.txt", b"new")
    many.drive.edit(many.box, trashed=False)
    many.sync()
    assert many.eng.errors == {} and many.trashed == []
    assert many.drive.live()["Box/new.txt"] == b"new"


def test_allowed_mass_delete_goes_ahead(many):
    many.drive.remote_trash(many.box)
    with pytest.raises(MassDeleteError):
        many.eng.remote_pass()
    many.eng.allow_mass_delete = True
    many.sync()
    assert local(many) == set() and many.eng.errors == {}


def test_not_a_mass_delete(many):
    # moved within the pair, into a folder that's new in the same batch
    new = many.drive.add("New", mime=FOLDER_MIME)
    for f in many.fs:
        many.drive.edit(f, parents=[new["id"]])
    many.drive.remote_trash(many.box)
    many.sync()
    assert len(list((many.root / "New").iterdir())) == 5
    # deleted on both sides
    shutil.rmtree(many.root / "New")
    many.drive.remote_trash(new)
    many.eng.remote_pass()
    assert many.db.count_files() == 0


def test_mass_delete_only_the_full_check_sees(many):
    many.drive.silently(many.box, trashed=True)
    for f in many.fs:
        many.drive.silently(f, trashed=True)
    with pytest.raises(MassDeleteError, match="--full"):
        many.eng.full_check()
    many.eng.remote_pass()  # the feed knows nothing about it: still held
    assert REMOTE_DELETE_KEY in many.eng.errors
    many.drive.silently(many.box, trashed=False)
    for f in many.fs:
        many.drive.silently(f, trashed=False)
    many.eng.full_check()
    assert many.eng.errors == {}
    many.sync()


def test_mass_delete_while_recovering_the_feed(many):
    many.drive.remote_trash(many.box)
    for f in many.fs:
        many.drive.remote_trash(f)
    many.drive.reject_old_positions()
    with pytest.raises(MassDeleteError):
        many.eng.remote_pass()
    many.eng.allow_mass_delete = True  # not stopped by the retry cooldown
    many.eng.remote_pass()
    assert local(many) == set()


def test_local_mass_delete_shows_until_resolved(many):
    saved = {f["name"]: (many.root / "Box" / f["name"]).read_bytes() for f in many.fs}
    shutil.rmtree(many.root / "Box")
    with pytest.raises(MassDeleteError):
        many.eng.local_pass()
    assert LOCAL_DELETE_KEY in many.eng.errors
    for name, data in saved.items():
        write(many.root / "Box" / name, data)
    many.eng.local_pass()
    assert many.eng.errors == {}


def test_daemon_holds_and_retries_full_check_later(many):
    many.drive.silently(many.box, trashed=True)
    for f in many.fs:
        many.drive.silently(f, trashed=True)
    many.db.set(FULL_CHECK_KEY, "1")
    d = Daemon(many.eng, watch=False, full_check_s=3600)
    d.full_checks_due()
    assert many.trashed == [] and REMOTE_DELETE_KEY in many.eng.errors
    after_first = many.db.get(FULL_CHECK_KEY)
    d.full_checks_due()  # not listed again right away
    assert many.db.get(FULL_CHECK_KEY) == after_first
