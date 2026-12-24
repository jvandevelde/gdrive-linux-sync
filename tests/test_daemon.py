import os
import threading
import time

import pytest
from fakedrive import FakeDrive

from gdrivesync import daemon as daemon_mod
from gdrivesync.daemon import Daemon
from gdrivesync.drive import FOLDER_MIME
from gdrivesync.engine import SyncEngine
from gdrivesync.pull import pull
from gdrivesync.state import StateDB


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def running(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon_mod, "DEBOUNCE_S", 0.2)
    monkeypatch.setattr(daemon_mod, "MAX_DELAY_S", 1.0)
    drive = FakeDrive()
    d = drive.add("Folder", mime=FOLDER_MIME)
    drive.add("a.txt", parent=d["id"], data=b"a")
    db = StateDB(tmp_path / "state.db")
    root = tmp_path / "Drive"
    pull(drive, db, root, log=lambda m: None)
    eng = SyncEngine(drive, db, root, settle_s=0.3)
    dm = Daemon(eng, poll_interval_s=0.3)
    t = threading.Thread(target=dm.run, daemon=True)
    t.start()
    yield drive, root, d
    dm.stop()
    t.join(timeout=5)
    assert not t.is_alive()


def test_daemon_end_to_end(running):
    drive, root, folder = running

    # local new file is uploaded
    (root / "Folder/new.txt").write_bytes(b"hello")
    assert wait_for(lambda: drive.live().get("Folder/new.txt") == b"hello")

    # local folder rename is a single remote rename (watcher move event)
    os.rename(root / "Folder", root / "Renamed")
    assert wait_for(lambda: drive.files[folder["id"]]["name"] == "Renamed")
    time.sleep(1.0)
    assert drive.uploads == ["new.txt"]
    assert not drive.files[folder["id"]]["trashed"]

    # remote change arrives locally
    drive.add("from-web.txt", parent=folder["id"], data=b"web")
    assert wait_for(lambda: (root / "Renamed/from-web.txt").exists())


def test_daemon_multiple_pairs(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon_mod, "DEBOUNCE_S", 0.2)
    monkeypatch.setattr(daemon_mod, "MAX_DELAY_S", 1.0)
    drive = FakeDrive()
    a = drive.add("A", mime=FOLDER_MIME)
    b = drive.add("B", mime=FOLDER_MIME)
    engines = []
    for f in (a, b):
        db = StateDB(tmp_path / f"{f['name']}.db")
        root = tmp_path / f"local-{f['name']}"
        pull(drive, db, root, root_id=f["id"], log=lambda m: None)
        engines.append(SyncEngine(drive, db, root, remote_root_id=f["id"], settle_s=0.3, name=f["name"]))
    dm = Daemon(engines, poll_interval_s=0.3)
    t = threading.Thread(target=dm.run, daemon=True)
    t.start()
    try:
        (tmp_path / "local-A/one.txt").write_bytes(b"1")
        (tmp_path / "local-B/two.txt").write_bytes(b"2")
        assert wait_for(lambda: drive.live().get("A/one.txt") == b"1")
        assert wait_for(lambda: drive.live().get("B/two.txt") == b"2")
        drive.add("from-web.txt", parent=b["id"], data=b"w")
        assert wait_for(lambda: (tmp_path / "local-B/from-web.txt").exists())
        assert not (tmp_path / "local-A/from-web.txt").exists()
    finally:
        dm.stop()
        t.join(timeout=5)


def test_daemon_falls_back_to_scanning_when_the_watcher_dies(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon_mod, "DEBOUNCE_S", 0.1)
    monkeypatch.setattr(daemon_mod, "FULL_SCAN_NO_WATCH_S", 0.5)
    drive = FakeDrive()
    db = StateDB(tmp_path / "state.db")
    root = tmp_path / "Drive"
    pull(drive, db, root, log=lambda m: None)
    dm = Daemon(SyncEngine(drive, db, root, settle_s=0), poll_interval_s=0.3)
    t = threading.Thread(target=dm.run, daemon=True)
    t.start()
    try:
        assert wait_for(lambda: dm.watching)
        for e in list(dm._observer.emitters):  # as if inotify gave up
            e.stop()
            e.join()
        assert wait_for(lambda: not dm.watching)
        (root / "unwatched.txt").write_bytes(b"u")  # no events now: found by the scans
        assert wait_for(lambda: drive.live().get("unwatched.txt") == b"u")
    finally:
        dm.stop()
        t.join(timeout=5)
