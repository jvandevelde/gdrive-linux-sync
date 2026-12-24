"""Parallel transfers in the engine: real concurrency, bounded batches, and
structural changes waiting for transfers in flight."""

import shutil
import threading
import time

import pytest
from fakedrive import FakeDrive

from gdrivesync import engine as engine_mod
from gdrivesync.drive import FOLDER_MIME, NetworkError
from gdrivesync.engine import SyncEngine
from gdrivesync.pull import pull
from gdrivesync.state import StateDB


class SlowDrive(FakeDrive):
    """Transfers take a while; records how many overlap."""

    def __init__(self, delay=0.2):
        super().__init__()
        self.delay = delay
        self.running = 0
        self.peak = 0
        self._count = threading.Lock()

    def _slow(self):
        with self._count:
            self.running += 1
            self.peak = max(self.peak, self.running)
        time.sleep(self.delay)
        with self._count:
            self.running -= 1

    def upload_new(self, *a, **kw):
        self._slow()
        return super().upload_new(*a, **kw)

    def download(self, fid, dest):
        self._slow()
        return super().download(fid, dest)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "trash_local",
                        lambda p: shutil.rmtree(p) if p.is_dir() else p.unlink())
    drive = SlowDrive()
    folder = drive.add("Folder", mime=FOLDER_MIME)
    root = tmp_path / "Drive"
    db = StateDB(tmp_path / "s.db")
    pull(drive, db, root, log=lambda m: None)
    eng = SyncEngine(drive, db, root, settle_s=0, max_transfers=4)
    return drive, eng, root, folder


def test_uploads_run_in_parallel(env):
    drive, eng, root, _ = env
    for i in range(8):
        (root / f"Folder/f{i}.txt").write_bytes(b"%d" % i)
    t0 = time.monotonic()
    stats = eng.local_pass()
    took = time.monotonic() - t0
    assert stats.uploaded == 8 and stats.errors == []
    assert drive.peak == 4 and took < 1.0  # sequentially: 8 × 0.2 s
    assert eng.active == set()
    assert all(drive.live()[f"Folder/f{i}.txt"] == b"%d" % i for i in range(8))


def test_downloads_run_in_parallel(env):
    drive, eng, root, folder = env
    for i in range(8):
        drive.add(f"web{i}.txt", parent=folder["id"], data=b"w")
    t0 = time.monotonic()
    assert eng.remote_pass().downloaded == 8
    assert drive.peak == 4 and time.monotonic() - t0 < 1.0
    assert sorted(p.name for p in (root / "Folder").iterdir()) == [f"web{i}.txt" for i in range(8)]


def test_batch_limit_hands_back_to_the_daemon(env):
    drive, eng, root, _ = env
    drive.delay = 0
    eng.batch_limit = 3
    for i in range(10):
        (root / f"Folder/f{i}.txt").write_bytes(b"x")
    stats = eng.local_pass({"Folder"})
    assert stats.uploaded == 3 and stats.deferred == 7 and eng.deferred_dirs == {"Folder"}
    done = [stats.uploaded]
    while stats.deferred:  # the daemon comes back for the rest
        stats = eng.local_pass(eng.deferred_dirs)
        done.append(stats.uploaded)
    assert done == [3, 3, 3, 1]
    assert len([p for p in drive.live() if p.startswith("Folder/f")]) == 10


def test_folder_move_waits_for_downloads_into_it(env):
    drive, eng, root, folder = env
    drive.add("late.txt", parent=folder["id"], data=b"late")  # download starts first…
    drive.edit(folder, name="Renamed")  # …then the folder is renamed, same batch
    stats = eng.remote_pass()
    assert stats.errors == []
    assert (root / "Renamed/late.txt").read_bytes() == b"late"
    assert not (root / "Folder").exists()


def test_same_name_downloads_get_distinct_paths(env):
    drive, eng, root, folder = env
    drive.add("dup.txt", parent=folder["id"], data=b"one")
    drive.add("dup.txt", parent=folder["id"], data=b"two")
    assert eng.remote_pass().errors == []
    files = sorted(p.read_bytes() for p in (root / "Folder").iterdir())
    assert files == [b"one", b"two"]


def test_offline_mid_batch_stops_cleanly(env, monkeypatch):
    drive, eng, root, _ = env
    for i in range(6):
        (root / f"Folder/f{i}.txt").write_bytes(b"x")
    real = SlowDrive.upload_new
    calls = []

    def flaky(self, *a, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise NetworkError("dropped (simulated)")
        return real(self, *a, **kw)

    monkeypatch.setattr(SlowDrive, "upload_new", flaky)
    with pytest.raises(NetworkError):
        eng.local_pass()
    assert eng.errors == {} and eng.active == set() and not eng._tasks.busy
    monkeypatch.setattr(SlowDrive, "upload_new", real)
    eng.local_pass()
    assert len([p for p in drive.live() if p.startswith("Folder/f")]) == 6
