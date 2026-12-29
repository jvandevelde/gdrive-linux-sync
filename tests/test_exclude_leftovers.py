"""Excluding a folder removes its local copy: only files that are on Drive may be
deleted for good, and nothing may be trashed on Drive."""

import os
import shutil
from pathlib import Path

import pytest
from fakedrive import FakeDrive

from gdrivesync import engine as engine_mod
from gdrivesync.config import BUILTIN_IGNORES
from gdrivesync.drive import FOLDER_MIME
from gdrivesync.engine import SyncEngine
from gdrivesync.localfs import IgnoreRules
from gdrivesync.pull import pull
from gdrivesync.state import StateDB


@pytest.fixture
def env(tmp_path, monkeypatch):
    class Env:
        root = (tmp_path / "Drive").resolve()
        trash = tmp_path / "trash"
        drive = FakeDrive()
        db = StateDB(":memory:")

        def engine(self, *patterns, dry_run=False):
            eng = SyncEngine(self.drive, self.db.snapshot() if dry_run else self.db, self.root,
                             settle_s=0, excluded=[self.work["id"]], dry_run=dry_run,
                             rules=IgnoreRules([*BUILTIN_IGNORES, *patterns]))
            return eng

        def in_trash(self):
            return sorted(str(p.relative_to(self.trash)) for p in self.trash.rglob("*")
                          if p.is_symlink() or not p.is_dir())

        def all_on_drive(self):
            return not any(f.get("trashed") for f in self.drive.files.values())

    e = Env()
    e.trash.mkdir()
    monkeypatch.setattr(engine_mod, "trash_local",
                        lambda p: shutil.move(str(p), str(e.trash / p.name)))
    e.work = e.drive.add("Work", mime=FOLDER_MIME)
    sub = e.drive.add("Sub", mime=FOLDER_MIME, parent=e.work["id"])
    e.drive.add("a.txt", parent=e.work["id"], data=b"a")
    e.drive.add("b.iso", parent=sub["id"], data=b"b")
    pull(e.drive, e.db, e.root, log=lambda m: None)
    return e


def ops(eng):
    return [(o["op"], o["path"]) for o in eng.oplog.recent]


def exclude(env, *patterns):
    """Dry run, then for real; both must report the same operations."""
    dry = env.engine(*patterns, dry_run=True)
    dry.local_pass()
    eng = env.engine(*patterns)
    assert eng.local_pass().errors == []
    assert ops(dry) == ops(eng)
    assert not (env.root / "Work").exists()
    assert env.all_on_drive()
    assert eng.local_pass().changed is False
    return ops(eng)


def test_nothing_to_keep(env):
    assert exclude(env) == [("delete_local", "Work")]
    assert env.in_trash() == []


def test_ignored_files_go_to_the_trash(env):
    (env.root / "Work/Sub/notes.tmp").write_text("never uploaded")
    assert exclude(env) == [("delete_local", "Work"), ("trash_local", "Work")]
    assert env.in_trash() == ["Work/Sub/notes.tmp"]
    assert (env.trash / "Work/Sub/notes.tmp").read_text() == "never uploaded"


def test_ignored_folder_goes_to_the_trash(env):
    (env.root / "Work/build").mkdir()
    (env.root / "Work/build/out.o").write_text("x")
    exclude(env, "build")
    assert env.in_trash() == ["Work/build/out.o"]


def test_synced_file_edited_after_it_was_ignored(env):
    (env.root / "Work/Sub/b.iso").write_bytes(b"edited, not uploaded")
    exclude(env, "*.iso")
    assert env.in_trash() == ["Work/Sub/b.iso"]


def test_symlinks_are_trashed_not_followed(env, tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("x")
    (env.root / "Work/dirlink").symlink_to(target)
    (env.root / "Work/filelink").symlink_to(target / "keep.txt")
    exclude(env)
    assert env.in_trash() == ["Work/dirlink", "Work/filelink"]
    assert (target / "keep.txt").exists()


@pytest.mark.parametrize("scope", [None, {"Work"}])
def test_interrupted_removal_deletes_nothing_on_drive(env, monkeypatch, scope):
    (env.root / "Work/notes.tmp").write_text("x")
    real = engine_mod.trash_local

    def broken(p: Path):
        raise OSError("trash is full")

    monkeypatch.setattr(engine_mod, "trash_local", broken)
    eng = env.engine()
    assert "trash is full" in str(eng.local_pass(scope).errors)
    assert not (env.root / "Work/a.txt").exists()
    assert os.path.exists(env.root / "Work/notes.tmp")
    assert env.all_on_drive()

    monkeypatch.setattr(engine_mod, "trash_local", real)
    assert eng.local_pass(scope).errors == []
    assert env.in_trash() == ["Work/notes.tmp"]
    assert env.all_on_drive()
