"""No network and refused sign-ins: nothing is marked as an error, nothing is
lost, and syncing resumes by itself."""

import json
import threading
from datetime import datetime, timedelta, timezone

import httplib2
import pytest
from conftest import wait_for
from fakedrive import FakeDrive
from google.auth.exceptions import RefreshError

from gdrivesync import auth, config, drive as drive_mod
from gdrivesync import daemon as daemon_mod
from gdrivesync.daemon import OFFLINE, ONLINE, SIGNED_OUT, Daemon
from gdrivesync.drive import FOLDER_MIME, AuthExpired, NetworkError, with_retry
from gdrivesync.engine import SyncEngine
from gdrivesync.pull import pull
from gdrivesync.state import StateDB


@pytest.fixture
def env(tmp_path):
    drive = FakeDrive()
    d = drive.add("Folder", mime=FOLDER_MIME)
    drive.add("a.txt", parent=d["id"], data=b"a")
    db = StateDB(tmp_path / "state.db")
    root = tmp_path / "Drive"
    pull(drive, db, root, log=lambda m: None)
    return drive, SyncEngine(drive, db, root, settle_s=0), root, d


# ------------------------------------------------------------ classification

def test_with_retry_classifies_failures(monkeypatch):
    monkeypatch.setattr(drive_mod, "NETWORK_RETRY_S", 0)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionResetError("blip")
        return "ok"

    assert with_retry(flaky) == "ok"  # one quick retry absorbs a blip

    def down():
        raise httplib2.ServerNotFoundError("Unable to find the server at www.googleapis.com")

    with pytest.raises(NetworkError):
        with_retry(down)

    def refused():
        raise RefreshError("invalid_grant: Token has been expired or revoked.")

    with pytest.raises(AuthExpired):
        with_retry(refused)

    def disk_full():
        raise OSError(28, "No space left on device")

    with pytest.raises(OSError) as e:  # a local problem, not "offline"
        with_retry(disk_full)
    assert not isinstance(e.value, NetworkError)


def test_service_credentials_load_without_network(tmp_path, monkeypatch):
    token = tmp_path / "token.json"
    token.write_text(json.dumps({
        "token": "old", "refresh_token": "r", "client_id": "c", "client_secret": "s",
        "token_uri": "https://oauth2.googleapis.com/token",
        "expiry": (datetime.now(timezone.utc) - timedelta(hours=1))
        .strftime("%Y-%m-%dT%H:%M:%SZ"),
    }))
    monkeypatch.setattr(config, "TOKEN_FILE", token)
    creds = auth.load_credentials(refresh=False)  # would need the network otherwise
    assert creds.expired and creds.refresh_token == "r"


# ------------------------------------------------------------ engine

def test_offline_local_pass_leaves_items_pending(env):
    drive, eng, root, _ = env
    (root / "Folder/new.txt").write_bytes(b"new")
    (root / "Folder/a.txt").write_bytes(b"edited")
    drive.offline = True
    with pytest.raises(NetworkError):
        eng.local_pass()
    assert eng.errors == {}  # not the files' fault
    drive.offline = False
    eng.local_pass()
    assert drive.live()["Folder/new.txt"] == b"new"
    assert drive.live()["Folder/a.txt"] == b"edited"


def test_offline_remote_pass_keeps_feed_position(env, monkeypatch):
    drive, eng, root, folder = env
    drive.add("b.txt", parent=folder["id"], data=b"b")
    token = eng.db.page_token
    real = FakeDrive.download

    def down(self, fid, dest):  # the feed was read, then the connection dropped
        raise NetworkError("connection dropped (simulated)")

    monkeypatch.setattr(FakeDrive, "download", down)
    with pytest.raises(NetworkError):
        eng.remote_pass()
    assert eng.db.page_token == token and eng.errors == {}
    monkeypatch.setattr(FakeDrive, "download", real)
    drive.offline = False
    eng.remote_pass()
    assert (root / "Folder/b.txt").read_bytes() == b"b"


# ------------------------------------------------------------ daemon

@pytest.fixture
def running(env, monkeypatch):
    monkeypatch.setattr(daemon_mod, "DEBOUNCE_S", 0.1)
    monkeypatch.setattr(daemon_mod, "MAX_DELAY_S", 0.5)
    monkeypatch.setattr(daemon_mod, "PROBE_MIN_S", 0.2)
    monkeypatch.setattr(daemon_mod, "PROBE_MAX_S", 0.4)
    drive, eng, root, folder = env
    new_login = threading.Event()

    def reload_auth():
        if new_login.is_set():
            new_login.clear()
            drive.signed_out = False
            return True
        return False

    dm = Daemon(eng, poll_interval_s=0.2, full_check_s=0, reload_auth=reload_auth)
    states = []
    dm.state_listeners.append(lambda: states.append(dm.connection))
    t = threading.Thread(target=dm.run, daemon=True)
    t.start()
    yield drive, eng, root, folder, dm, states, new_login
    dm.stop()
    t.join(timeout=5)
    assert not t.is_alive()


def test_daemon_rides_out_an_outage(running):
    drive, eng, root, folder, dm, states, _ = running
    drive.offline = True
    assert wait_for(lambda: dm.connection == OFFLINE)
    (root / "Folder/while-offline.txt").write_bytes(b"x")
    drive.add("from-web.txt", parent=folder["id"], data=b"w")
    assert not wait_for(lambda: eng.errors, timeout=1.0)
    drive.offline = False
    assert wait_for(lambda: dm.connection == ONLINE)
    assert wait_for(lambda: drive.live().get("Folder/while-offline.txt") == b"x")
    assert wait_for(lambda: (root / "Folder/from-web.txt").exists())
    assert states == [OFFLINE, ONLINE] and eng.errors == {}


def test_daemon_waits_for_a_new_sign_in(running):
    drive, eng, root, folder, dm, states, new_login = running
    drive.signed_out = True
    assert wait_for(lambda: dm.connection == SIGNED_OUT)
    assert "sign-in refused" in dm.connection_error
    (root / "Folder/later.txt").write_bytes(b"l")
    assert not wait_for(lambda: dm.connection != SIGNED_OUT, timeout=1.0)  # same token: stay put
    new_login.set()  # `gdrivesync login` wrote a new token
    assert wait_for(lambda: dm.connection == ONLINE)
    assert wait_for(lambda: drive.live().get("Folder/later.txt") == b"l")
    assert states == [SIGNED_OUT, ONLINE]


def test_connection_state_over_dbus(service):
    drive, root, d, call, *_ = service
    assert json.loads(call("GetState"))["connection"] == "online"
    drive.offline = True
    d.sync_now()
    assert wait_for(lambda: json.loads(call("GetState"))["connection"] == "offline")
    drive.offline = False
    d.sync_now()  # also retries the connection right away
    assert wait_for(lambda: json.loads(call("GetState"))["connection"] == "online")
