"""Big trees: passes scoped to the folders the watcher saw change must do what a
full pass would, and stay fast at 100k files (`pytest -m slow` for the timing)."""

import os
import shutil
import time

import pytest
from fakedrive import FakeDrive

from gdrivesync import engine as engine_mod
from gdrivesync.drive import FOLDER_MIME
from gdrivesync.engine import SyncEngine
from gdrivesync.pull import pull
from gdrivesync.state import StateDB


def build(drive, tops, subs, files):
    for t in range(tops):
        top = drive.add(f"top{t}", mime=FOLDER_MIME)
        for s in range(subs):
            sub = drive.add(f"sub{s}", parent=top["id"], mime=FOLDER_MIME)
            for i in range(files):
                drive.add(f"f{i}.txt", parent=sub["id"], data=b"x")


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "trash_local",
                        lambda p: shutil.rmtree(p) if p.is_dir() else p.unlink())
    drive = FakeDrive()
    build(drive, 3, 3, 3)
    root = tmp_path / "Drive"
    db = StateDB(tmp_path / "s.db")
    pull(drive, db, root, log=lambda m: None)
    return drive, SyncEngine(drive, db, root, settle_s=0), root


def test_scoped_pass_matches_full_pass(tree):
    drive, eng, root = tree
    (root / "top0/sub0/new.txt").write_bytes(b"new")  # new file
    (root / "top0/sub1/f0.txt").write_bytes(b"edited")  # edit
    os.remove(root / "top0/sub2/f1.txt")  # delete
    shutil.rmtree(root / "top1/sub0")  # delete a folder
    os.rename(root / "top1/sub1/f0.txt", root / "top1/sub2/moved.txt")  # cross-folder move
    (root / "top2/fresh/deep").mkdir(parents=True)  # new nested folders with content
    (root / "top2/fresh/deep/a.txt").write_bytes(b"a")
    (root / "top2/fresh/b.txt").write_bytes(b"b")
    os.remove(root / "top2/sub0/f0.txt")  # a file replaced by a folder
    (root / "top2/sub0/f0.txt").mkdir()
    # what the watcher would report: the parent folder of every event
    scope = {"top0/sub0", "top0/sub1", "top0/sub2", "top1", "top1/sub1", "top1/sub2",
             "top2", "top2/sub0"}
    stats = eng.local_pass(scope)
    assert stats.errors == []
    assert stats.moved == 1 and drive.uploads.count("moved.txt") == 0  # moved, not re-uploaded

    live = drive.live()
    assert live["top0/sub0/new.txt"] == b"new"
    assert live["top0/sub1/f0.txt"] == b"edited"
    assert "top0/sub2/f1.txt" not in live
    assert not any(p.startswith("top1/sub0") for p in live)
    assert live["top1/sub2/moved.txt"] == b"x"
    assert live["top2/fresh/deep/a.txt"] == b"a" and live["top2/fresh/b.txt"] == b"b"
    assert live["top2/sub0/f0.txt"] == "dir"
    # nothing left for a full pass to find
    assert not eng.local_pass().changed


def test_scope_of_a_deleted_folder_falls_back_to_its_parent(tree):
    drive, eng, root = tree
    shutil.rmtree(root / "top0/sub0")
    eng.local_pass({"top0/sub0"})  # the folder itself no longer exists
    assert not any(p.startswith("top0/sub0") for p in drive.live())


def test_scoped_pass_leaves_other_folders_alone(tree):
    drive, eng, root = tree
    (root / "top0/sub0/here.txt").write_bytes(b"h")
    (root / "top1/sub0/elsewhere.txt").write_bytes(b"e")
    os.remove(root / "top2/sub0/f0.txt")
    eng.local_pass({"top0/sub0"})
    live = drive.live()
    assert "top0/sub0/here.txt" in live
    assert "top1/sub0/elsewhere.txt" not in live and "top2/sub0/f0.txt" in live
    eng.local_pass()  # the periodic full pass catches the rest
    live = drive.live()
    assert "top1/sub0/elsewhere.txt" in live and "top2/sub0/f0.txt" not in live


def test_still_being_written_is_reported_by_folder(tree):
    drive, eng, root = tree
    eng.settle_s = 3600
    (root / "top0/sub0/big.iso").write_bytes(b"...")
    stats = eng.local_pass({"top0/sub0"})
    assert stats.deferred == 1 and eng.deferred_dirs == {"top0/sub0"}


@pytest.mark.slow
def test_100k_files(tmp_path):
    drive = FakeDrive()
    build(drive, 50, 20, 100)  # 100,000 files in 1,050 folders
    root = tmp_path / "Drive"
    db = StateDB(tmp_path / "s.db")
    t0 = time.monotonic()
    assert pull(drive, db, root, log=lambda m: None).errors == []
    t_pull = time.monotonic() - t0
    eng = SyncEngine(drive, db, root, settle_s=0)

    t0 = time.monotonic()
    assert not eng.local_pass().changed
    t_full = time.monotonic() - t0

    (root / "top7/sub3/new.txt").write_bytes(b"n")
    t0 = time.monotonic()
    assert eng.local_pass({"top7/sub3"}).uploaded == 1
    t_scoped = time.monotonic() - t0

    for i in range(200):  # a burst of remote changes in one folder
        drive.add(f"web{i}.txt", parent=drive.files[db.by_path("top9/sub9").file_id]["id"],
                  data=b"w")
    t0 = time.monotonic()
    assert eng.remote_pass().downloaded == 200
    t_remote = time.monotonic() - t0

    print(f"\n100k files: pull {t_pull:.1f}s, full pass {t_full:.2f}s, "
          f"scoped pass {t_scoped * 1000:.0f}ms, 200 remote changes {t_remote:.2f}s")
    assert t_scoped < 0.1
    assert t_full < 3.0
    assert t_remote < 2.0
