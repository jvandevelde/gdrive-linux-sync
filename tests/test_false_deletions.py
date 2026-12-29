"""Files the local scan doesn't see haven't necessarily been deleted: nothing may
be trashed on Drive unless it's really gone from the sync folder."""

import os
import shutil

import pytest
from fakedrive import FakeDrive

from gdrivesync import engine as engine_mod
from gdrivesync.config import BUILTIN_IGNORES
from gdrivesync.drive import FOLDER_MIME
from gdrivesync.engine import ROOT_KEY, MassDeleteError, SyncEngine, SyncError
from gdrivesync.localfs import IgnoreRules
from gdrivesync.pull import ROOT_IDENTITY_KEY, pull
from gdrivesync.state import StateDB


class Env:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.root = tmp_path / "Drive"
        self.drive = FakeDrive()
        self.db = StateDB(":memory:")
        self.work = self.drive.add("Work", mime=FOLDER_MIME)
        self.files = [
            self.drive.add(f"f{i}.iso", parent=self.work["id"], data=b"%d" % i) for i in range(3)
        ]
        pull(self.drive, self.db, self.root, log=lambda m: None)

    def engine(self, *patterns):
        return SyncEngine(self.drive, self.db, self.root, settle_s=0,
                          rules=IgnoreRules([*BUILTIN_IGNORES, *patterns]))

    def on_drive(self, *files):
        return all(not self.drive.get_file(f["id"]).get("trashed")
                   for f in files or [self.work, *self.files])


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "trash_local",
                        lambda p: shutil.rmtree(p) if p.is_dir() else p.unlink())
    return Env(tmp_path)


def sync(eng, scope=None):
    eng.remote_pass()
    return eng.local_pass(scope)


# --- ignored files


def test_drive_file_matching_builtin_ignore(env):
    f = env.drive.add("backup.tmp", data=b"x")
    eng = env.engine()
    for scope in (None, {""}):
        assert sync(eng, scope).errors == []
        assert env.on_drive(f)


def test_adding_an_ignore_pattern(env):
    assert not sync(env.engine("*.iso")).changed
    assert env.on_drive()
    # Removing the pattern again picks up where it left off.
    (env.root / "Work/f0.iso").write_bytes(b"edited")
    sync(env.engine())
    assert env.on_drive()
    assert not list(env.root.rglob("*conflicted*"))
    assert env.drive.get_file(env.files[0]["id"])["size"] == "6"


def test_ignoring_a_whole_folder(env):
    assert not sync(env.engine("Work")).changed
    assert env.on_drive()


def test_deleting_a_folder_with_ignored_files_still_works(env):
    shutil.rmtree(env.root / "Work")
    sync(env.engine("*.iso"))
    assert not env.on_drive(env.work)


# --- unreadable folders


@pytest.fixture
def unreadable(monkeypatch):
    """Paths whose contents can't be listed or looked at (chmod doesn't stop root)."""
    denied = set()

    def wrap(name):
        real = getattr(os, name)

        def fn(path, *a, **kw):
            p = os.fspath(path)
            if any(p == d if name == "scandir" else p.startswith(d + "/") for d in denied):
                raise PermissionError(13, "Permission denied", p)
            return real(path, *a, **kw)

        monkeypatch.setattr(os, name, fn)

    wrap("scandir")
    wrap("lstat")
    return denied


@pytest.mark.parametrize("scope", [None, {"Work"}])
def test_unreadable_folder(env, unreadable, scope):
    eng = env.engine()
    unreadable.add(str(eng.root / "Work"))
    assert [rel for rel, _ in eng.local_pass(scope).errors] == ["Work"]
    assert env.on_drive()
    assert "Permission denied" in eng.errors["Work"]
    unreadable.clear()
    assert eng.local_pass().errors == []
    assert eng.errors == {}


def test_excluding_an_unreadable_folder_keeps_it(env, unreadable):
    eng = env.engine()
    eng.excluded = {env.work["id"]}
    unreadable.add(str(eng.root / "Work"))
    eng.local_pass()
    unreadable.clear()
    assert (env.root / "Work/f0.iso").exists()


# --- symlinks


@pytest.mark.parametrize("scope", [None, {""}, {"Work"}])
@pytest.mark.parametrize("dangling", [False, True])
def test_folder_replaced_by_symlink(env, scope, dangling):
    eng = env.engine()
    target = env.tmp / "elsewhere"
    shutil.move(env.root / "Work", target)
    (env.root / "Work").symlink_to(target)
    if dangling:
        shutil.rmtree(target)
    assert [rel for rel, _ in eng.local_pass(scope).errors] == ["Work"]
    assert env.on_drive()
    # Changes on Drive aren't written through the link.
    env.drive.add("new.txt", parent=env.work["id"], data=b"new")
    eng.remote_pass()
    assert not (target / "new.txt").exists()
    # Putting the folder back resumes syncing.
    if not dangling:
        (env.root / "Work").unlink()
        shutil.move(target, env.root / "Work")
        assert sync(eng).errors == []
        assert eng.errors == {}
        assert env.on_drive()
        assert (env.root / "Work/new.txt").read_bytes() == b"new"


def test_file_replaced_by_symlink(env):
    f = env.root / "Work/f0.iso"
    f.rename(env.tmp / "f0.iso")
    f.symlink_to(env.tmp / "f0.iso")
    sync(env.engine())
    assert env.on_drive()


def test_excluding_a_symlinked_folder_leaves_its_target(env):
    target = env.tmp / "elsewhere"
    shutil.move(env.root / "Work", target)
    (env.root / "Work").symlink_to(target)
    eng = env.engine()
    eng.excluded = {env.work["id"]}
    assert eng.local_pass().errors == []
    assert (target / "f0.iso").exists()
    assert env.on_drive()


# --- the sync folder itself


@pytest.fixture
def unmount(env):
    disk = env.tmp / "disk"

    def go():
        env.root.rename(disk)
        env.root.mkdir()

    def remount():
        shutil.rmtree(env.root)
        disk.rename(env.root)

    go.remount = remount
    return go


def test_unmounted_disk(env, unmount):
    eng = env.engine()
    unmount()
    new = env.drive.add("new.txt", data=b"new")
    (env.root / "stray.txt").write_text("written while unmounted")
    for run in (eng.remote_pass, eng.local_pass, eng.full_check, lambda: eng.local_pass({""})):
        with pytest.raises(MassDeleteError, match="mounted"):
            run()
    assert ROOT_KEY in eng.errors
    assert not (env.root / "new.txt").exists()

    unmount.remount()
    eng.remote_pass()
    assert eng.dirty and eng.errors == {}
    assert eng.local_pass().errors == []
    assert env.on_drive(env.work, *env.files, new)
    assert (env.root / "new.txt").exists()


def test_unmounted_disk_after_upgrade(env, unmount):
    env.db.set(ROOT_IDENTITY_KEY, "")
    env.db.conn.execute("DELETE FROM kv WHERE key = ?", (ROOT_IDENTITY_KEY,))
    unmount()
    with pytest.raises(MassDeleteError):
        env.engine().local_pass()
    assert env.on_drive()


def test_replaced_folder_with_everything_in_it(env):
    """E.g. restored from a backup or moved to a new disk."""
    env.root.rename(env.tmp / "old")
    shutil.copytree(env.tmp / "old", env.root)
    eng = env.engine()
    assert not sync(eng).changed
    (env.root / "Work/f0.iso").unlink()  # from now on, a normal deletion
    sync(eng)
    assert not env.on_drive(env.files[0])
    assert env.on_drive(env.work, *env.files[1:])


def test_allow_mass_delete_accepts_the_new_folder(env, unmount):
    unmount()
    eng = env.engine()
    eng.allow_mass_delete = True
    sync(eng)
    assert not env.on_drive(env.work)


def test_deleting_everything_in_a_small_folder_still_works(env):
    shutil.rmtree(env.root / "Work")
    sync(env.engine())
    assert not env.on_drive(env.work)


def test_missing_root_is_not_recreated_by_a_download(env):
    eng = env.engine()
    shutil.rmtree(env.root)
    env.drive.add("new.txt", data=b"new")
    with pytest.raises(SyncError, match="missing"):
        eng.remote_pass()
    assert not env.root.exists()
