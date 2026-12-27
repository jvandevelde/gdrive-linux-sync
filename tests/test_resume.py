"""Interrupted transfers continue where they stopped instead of starting over."""

import hashlib
import json
import os
import shutil
import time

import httplib2
import pytest
from fakedrive import FakeDrive
from googleapiclient.discovery import build

from gdrivesync import drive as drive_mod
from gdrivesync import engine as engine_mod
from gdrivesync.drive import DriveClient, NetworkError
from gdrivesync.engine import SyncEngine
from gdrivesync.pull import clean_tmp, fetch_part, pull
from gdrivesync.state import StateDB


# ------------------------------------------------------------ real DriveClient

class FakeHttp:
    """Just enough of Drive's media endpoints, speaking HTTP to googleapiclient."""

    def __init__(self, content=b""):
        self.content = content  # for downloads
        self.requests = []  # (method, uri, headers)
        self.received = bytearray()  # resumable upload session
        self.sessions = 0
        self.fail_puts = 0  # next N chunk PUTs drop the connection

    def request(self, uri, method="GET", body=None, headers=None, **_kw):
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.requests.append((method, uri, headers))
        if method == "GET" and "alt=media" in uri:
            start, end = map(int, headers["range"].split("=")[1].split("-"))
            chunk = self.content[start:end + 1]
            return httplib2.Response({
                "status": 206,
                "content-range": f"bytes {start}-{start + len(chunk) - 1}/{len(self.content)}",
            }), chunk
        if method in ("POST", "PATCH") and "uploadType=resumable" in uri:
            self.sessions += 1
            self.received = bytearray()
            return httplib2.Response({"status": 200, "location": "https://upload.test/s1"}), b""
        if method == "PUT" and uri == "https://upload.test/s1":
            rng = headers.get("content-range", "")
            if rng.startswith("bytes */"):  # "how much do you have?"
                return self._progress()
            if self.fail_puts:
                self.fail_puts -= 1
                raise ConnectionResetError("connection dropped (simulated)")
            start = int(rng.split(" ")[1].split("-")[0])
            total = int(rng.split("/")[1])
            data = body.read() if hasattr(body, "read") else body
            assert start == len(self.received), "chunk doesn't continue the upload"
            self.received += data
            if len(self.received) == total:
                return httplib2.Response({"status": 200}), json.dumps({
                    "id": "new-id", "md5Checksum": hashlib.md5(self.received).hexdigest(),
                }).encode()
            return self._progress()
        raise AssertionError(f"unexpected {method} {uri}")

    def _progress(self):
        h = {"status": 308}
        if self.received:
            h["range"] = f"bytes=0-{len(self.received) - 1}"
        return httplib2.Response(h), b""


def real_client(http):
    client = DriveClient(None)
    client._local.svc = build("drive", "v3", http=http, static_discovery=True)
    client._local.gen = 0
    return client


def test_download_continues_from_the_part_file(tmp_path, monkeypatch):
    monkeypatch.setattr(drive_mod, "CHUNK_SIZE", 4)
    http = FakeHttp(b"hello world!")
    part = tmp_path / "x.part"
    part.write_bytes(b"hello ")  # from an interrupted attempt
    real_client(http).download("fid", part)
    assert part.read_bytes() == b"hello world!"
    ranges = [h["range"] for m, _, h in http.requests]
    assert ranges[0] == "bytes=6-9"  # never re-fetched the first 6 bytes


@pytest.fixture
def big_file(tmp_path, monkeypatch):
    monkeypatch.setattr(drive_mod, "RESUMABLE_THRESHOLD", 1000)
    monkeypatch.setattr(drive_mod, "CHUNK_SIZE", 256 * 1024)
    monkeypatch.setattr(drive_mod, "NETWORK_RETRY_S", 0)
    path = tmp_path / "big.bin"
    path.write_bytes(os.urandom(600 * 1024))  # 3 chunks
    return path


def test_upload_continues_in_the_saved_session(tmp_path, big_file):
    http = FakeHttp()
    client = real_client(http)
    resume = tmp_path / "tmp"
    http.fail_puts = 99
    orig_put = http.request
    sent = {"n": 0}

    def flaky(uri, method="GET", body=None, headers=None, **kw):
        # let the first chunk through, then drop the connection for good
        if method == "PUT" and "bytes */" not in str((headers or {}).get("Content-Range", "")):
            sent["n"] += 1
            http.fail_puts = 0 if sent["n"] == 1 else 99
        return orig_put(uri, method, body, headers, **kw)

    http.request = flaky
    with pytest.raises(NetworkError):
        client.upload_new(big_file, "big.bin", "root", file_id="gen1", resume_dir=resume)
    session = resume / "create-gen1.upload"
    assert json.loads(session.read_text())["uri"] == "https://upload.test/s1"
    assert len(http.received) == 256 * 1024

    http.request, http.fail_puts = orig_put, 0  # back online
    f = client.upload_new(big_file, "big.bin", "root", file_id="gen1", resume_dir=resume)
    assert f["md5Checksum"] == hashlib.md5(big_file.read_bytes()).hexdigest()
    assert http.sessions == 1  # same session: the first chunk wasn't sent again
    assert not session.exists()


def test_changed_file_starts_a_new_session(tmp_path, big_file):
    http = FakeHttp()
    resume = tmp_path / "tmp"
    resume.mkdir()
    (resume / "update-fid.upload").write_text(json.dumps(
        {"uri": "https://upload.test/s1", "size": 1, "mtime_ns": 1}))  # for older content
    real_client(http).update_content("fid", big_file, resume_dir=resume)
    assert http.sessions == 1 and len(http.received) == big_file.stat().st_size
    assert not (resume / "update-fid.upload").exists()


def test_first_chunk_failure_still_saves_the_session(tmp_path, big_file):
    http = FakeHttp()
    http.fail_puts = 99
    resume = tmp_path / "tmp"
    with pytest.raises(NetworkError):
        real_client(http).upload_new(big_file, "big.bin", "root", file_id="g2", resume_dir=resume)
    assert (resume / "create-g2.upload").exists()


# ------------------------------------------------------------ engine

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "trash_local",
                        lambda p: shutil.rmtree(p) if p.is_dir() else p.unlink())
    drive = FakeDrive()
    root = tmp_path / "Drive"
    db = StateDB(tmp_path / "s.db")
    pull(drive, db, root, log=lambda m: None)
    return drive, SyncEngine(drive, db, root, settle_s=0), root


def test_engine_resumes_an_interrupted_download(env):
    drive, eng, root = env
    data = b"0123456789" * 100
    f = drive.add("big.bin", data=data)
    drive.interrupt_downloads.add(f["id"])
    with pytest.raises(NetworkError):
        eng.remote_pass()
    assert list((root / ".gdrivesync-tmp").glob(f"{f['id']}.*.part"))
    assert not (root / "big.bin").exists() and eng.errors == {}
    eng.remote_pass()
    assert (root / "big.bin").read_bytes() == data
    assert drive.downloaded_bytes == len(data)  # nothing fetched twice
    assert not list((root / ".gdrivesync-tmp").glob("*.part"))


def test_new_revision_discards_the_old_part(env):
    drive, eng, root = env
    f = drive.add("doc.txt", data=b"version one" * 50)
    drive.interrupt_downloads.add(f["id"])
    with pytest.raises(NetworkError):
        eng.remote_pass()
    drive.set_content(drive.files[f["id"]], b"version two" * 50)
    eng.remote_pass()
    assert (root / "doc.txt").read_bytes() == b"version two" * 50
    assert len(list((root / ".gdrivesync-tmp").glob("*.part"))) == 0


def test_parts_of_other_files_are_left_alone(tmp_path):
    drive = FakeDrive()
    f6 = drive.add("a", data=b"a", id="id6")
    f64 = drive.add("b", data=b"b", id="id6-4")  # an id that starts with the other
    other = tmp_path / f"id6-4.{f64['headRevisionId']}.part"
    other.write_bytes(b"in progress")
    fetch_part(drive, f6, tmp_path)
    assert other.read_bytes() == b"in progress"


def test_clean_tmp_only_removes_old_leftovers(tmp_path):
    old, new = tmp_path / "old.part", tmp_path / "new.part"
    old.write_bytes(b"o")
    new.write_bytes(b"n")
    week_ago = time.time() - 8 * 24 * 3600
    os.utime(old, (week_ago, week_ago))
    clean_tmp(tmp_path)
    assert not old.exists() and new.exists()
