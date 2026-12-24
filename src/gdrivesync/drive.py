"""Thin wrapper over the Google Drive v3 API."""

from __future__ import annotations

import logging
import mimetypes
import random
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

import httplib2
from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

log = logging.getLogger("gdrivesync.drive")

FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
GOOGLE_APPS_PREFIX = "application/vnd.google-apps."

FILE_FIELDS = (
    "id, name, mimeType, parents, md5Checksum, size, createdTime, modifiedTime, "
    "headRevisionId, trashed, webViewLink, ownedByMe, capabilities/canDownload"
)

RESUMABLE_THRESHOLD = 5 * 1024 * 1024
CHUNK_SIZE = 8 * 1024 * 1024

T = TypeVar("T")

# HTTP statuses changes.list answers with when the page token itself is bad
# (Google documents tokens as non-expiring, but a token from a restored backup,
# another account, or corruption is rejected; reports cite 400 and 410).
INVALID_TOKEN_STATUSES = {400, 404, 410}


class InvalidPageToken(RuntimeError):
    """Drive rejected our saved change-feed position."""


class NetworkError(RuntimeError):
    """Drive couldn't be reached (no network, DNS failure, timeout). Nothing is
    wrong with the item being synced; try again once the connection is back."""


class AuthExpired(RuntimeError):
    """Google refused our stored sign-in (revoked, or expired after 7 days in
    "Testing" mode). Nothing syncs until `gdrivesync login` is run again."""


# Failures that mean "can't reach Google", as opposed to e.g. a full disk.
_NETWORK_ERRORS = (
    ConnectionError, TimeoutError, socket.gaierror, ssl.SSLError,
    httplib2.HttpLib2Error, TransportError,
)
NETWORK_RETRY_S = 2.0


def _q(s: str) -> str:
    """Escape a value for a Drive query string literal."""
    return s.replace("\\", "\\\\").replace("'", "\\'")


def _rfc3339(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

_RETRY_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "backendError"}


def _should_retry(err: HttpError) -> bool:
    status = err.resp.status
    if status == 429 or status >= 500:
        return True
    if status == 403:
        try:
            reasons = {e.get("reason") for e in err.error_details or []}
        except Exception:
            reasons = set()
        return bool(reasons & _RETRY_REASONS)
    return False


def _is_rate_limit(err: HttpError) -> bool:
    if err.resp.status == 429:
        return True
    try:
        return any(e.get("reason") in ("rateLimitExceeded", "userRateLimitExceeded")
                   for e in err.error_details or [])
    except Exception:  # noqa: BLE001
        return False


def _retry_after(err: HttpError) -> float | None:
    try:
        return max(0.0, float(err.resp.get("retry-after")))
    except (TypeError, ValueError):
        return None


class RateLimiter:
    """Token buckets shared by every thread using one DriveClient: one for all
    requests, a slower one for writes (Drive throttles sustained writes at a few
    per second per user). When Drive says "slow down", ``cool_down`` makes every
    thread wait, so parallel transfers back off together instead of each
    retrying into the limit."""

    def __init__(self, rate: float = 10.0, burst: float = 20.0,
                 write_rate: float = 3.0, write_burst: float = 10.0):
        self._lock = threading.Lock()
        self._buckets = {False: [rate, burst, burst], True: [write_rate, write_burst, write_burst]}
        self._last = time.monotonic()
        self._cooldown_until = 0.0

    def _refill(self, now: float) -> None:
        dt, self._last = now - self._last, now
        for b in self._buckets.values():
            b[2] = min(b[1], b[2] + dt * b[0])

    def acquire(self, write: bool = False) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                self._refill(now)
                if now < self._cooldown_until:
                    wait = self._cooldown_until - now
                else:
                    need = [self._buckets[False]] + ([self._buckets[True]] if write else [])
                    short = [(1 - b[2]) / b[0] for b in need if b[2] < 1]
                    if not short:
                        for b in need:
                            b[2] -= 1
                        return
                    wait = max(short)
            time.sleep(wait)

    def cool_down(self, seconds: float) -> None:
        with self._lock:
            until = time.monotonic() + seconds
            if until <= self._cooldown_until:
                return
            if self._cooldown_until < time.monotonic():
                log.warning("Google Drive asked us to slow down; pausing requests for %.0f s",
                            seconds)
            self._cooldown_until = until


def with_retry(fn: Callable[[], T], attempts: int = 6, *,
               limiter: RateLimiter | None = None, write: bool = False) -> T:
    """Call fn, retrying with exponential backoff + jitter on transient errors.
    Connection problems get one quick retry, then raise NetworkError; a refused
    sign-in raises AuthExpired. With a limiter, each attempt waits its turn and
    a rate-limit answer pauses every caller of that limiter."""
    network_failures = 0
    for i in range(attempts):
        if limiter is not None:
            limiter.acquire(write)
        try:
            return fn()
        except HttpError as err:
            if i == attempts - 1 or not _should_retry(err):
                raise
            delay = min(2**i, 32) + random.random()
            if _is_rate_limit(err):
                delay = max(delay, _retry_after(err) or 0.0)
                if limiter is not None:
                    limiter.cool_down(delay)
                    continue
            time.sleep(delay)
        except RefreshError as err:
            if getattr(err, "retryable", False):
                raise NetworkError(f"couldn't refresh the Google sign-in: {err}") from err
            raise AuthExpired(f"Google sign-in is no longer valid: {err}") from err
        except _NETWORK_ERRORS as err:
            network_failures += 1
            if network_failures >= 2:
                raise NetworkError(f"can't reach Google Drive: {type(err).__name__}: {err}") from err
            time.sleep(NETWORK_RETRY_S)
    raise AssertionError("unreachable")


def is_google_doc(mime: str) -> bool:
    return mime.startswith(GOOGLE_APPS_PREFIX) and mime not in (FOLDER_MIME, SHORTCUT_MIME)


class DriveClient:
    """Drive API client. Safe to share across threads: the underlying
    googleapiclient service (httplib2) is not thread-safe, so each thread
    lazily builds its own."""

    limiter: RateLimiter | None = None

    def __init__(self, credentials: Any):
        self.limiter = RateLimiter()
        self._creds = credentials
        self._creds_gen = 0
        self._local = threading.local()
        self._ids: list[str] = []
        self._ids_lock = threading.Lock()

    def set_credentials(self, credentials: Any) -> None:
        """Switch to a new sign-in (after `gdrivesync login`) without restarting."""
        self._creds = credentials
        self._creds_gen += 1

    def _retry(self, fn: Callable[[], T], write: bool = False) -> T:
        return with_retry(fn, limiter=self.limiter, write=write)

    @property
    def _svc(self) -> Any:
        svc = getattr(self._local, "svc", None)
        if svc is None or self._local.gen != self._creds_gen:
            svc = build("drive", "v3", credentials=self._creds, cache_discovery=False)
            self._local.svc, self._local.gen = svc, self._creds_gen
        return svc

    # --- account -----------------------------------------------------------
    def about(self) -> dict:
        return self._retry(
            lambda: self._svc.about()
            .get(fields="user(displayName, emailAddress), storageQuota")
            .execute()
        )

    def root_id(self) -> str:
        return self._retry(lambda: self._svc.files().get(fileId="root", fields="id").execute())["id"]

    # --- listing -----------------------------------------------------------
    def get_file(self, file_id: str) -> dict | None:
        """File metadata, or None if it no longer exists / isn't accessible."""
        try:
            return self._retry(
                lambda: self._svc.files().get(fileId=file_id, fields=FILE_FIELDS).execute()
            )
        except HttpError as err:
            if err.resp.status == 404:
                return None
            raise

    def list_children(self, folder_id: str) -> Iterator[dict]:
        q = f"'{_q(folder_id)}' in parents and trashed = false"
        yield from self._paged_files(q)

    def find_children(self, parent_id: str, name: str) -> list[dict]:
        q = f"'{_q(parent_id)}' in parents and name = '{_q(name)}' and trashed = false"
        return list(self._paged_files(q))

    def list_all(self) -> Iterator[dict]:
        """Every non-trashed item visible to me. Callers build the My Drive
        tree from the root; items not reachable from it (e.g. "Shared with
        me") are ignored. Includes others' files inside my folders."""
        yield from self._paged_files("trashed = false")

    def list_trashed(self) -> Iterator[dict]:
        """Everything currently in Drive's trash (kept there ~30 days)."""
        yield from self._paged_files("trashed = true")

    def _paged_files(self, q: str) -> Iterator[dict]:
        token = None
        while True:
            resp = self._retry(
                lambda: self._svc.files()
                .list(
                    q=q,
                    spaces="drive",
                    pageSize=1000,
                    pageToken=token,
                    fields=f"nextPageToken, files({FILE_FIELDS})",
                )
                .execute()
            )
            yield from resp.get("files", [])
            token = resp.get("nextPageToken")
            if not token:
                return

    # --- changes -----------------------------------------------------------
    def start_page_token(self) -> str:
        return self._retry(lambda: self._svc.changes().getStartPageToken().execute())[
            "startPageToken"
        ]

    def changes_since(self, page_token: str) -> tuple[list[dict], str]:
        """Return (changes, new_start_page_token)."""
        changes: list[dict] = []
        token = page_token
        while True:
            try:
                resp = self._retry(
                    lambda: self._svc.changes()
                    .list(
                        pageToken=token,
                        spaces="drive",
                        pageSize=1000,
                        includeRemoved=True,
                        fields=f"nextPageToken, newStartPageToken, "
                        f"changes(fileId, removed, time, file({FILE_FIELDS}))",
                    )
                    .execute()
                )
            except HttpError as err:
                if err.resp.status in INVALID_TOKEN_STATUSES:
                    raise InvalidPageToken(
                        f"Drive rejected change-feed position {token!r} (HTTP {err.resp.status})"
                    ) from err
                raise
            changes.extend(resp.get("changes", []))
            if "newStartPageToken" in resp:
                return changes, resp["newStartPageToken"]
            token = resp["nextPageToken"]

    # --- content -----------------------------------------------------------
    def download(self, file_id: str, dest: Path) -> None:
        """Download binary content to dest (caller handles atomic rename)."""
        request = self._svc.files().get_media(fileId=file_id)
        with open(dest, "wb") as fh:
            downloader = MediaIoBaseDownload(fh, request, chunksize=CHUNK_SIZE)
            done = False
            while not done:
                _, done = self._retry(downloader.next_chunk)

    # --- writes ------------------------------------------------------------
    def generate_id(self) -> str:
        """A fresh Drive file id to create a file with (makes creates idempotent)."""
        with self._ids_lock:
            if not self._ids:
                resp = self._retry(
                    lambda: self._svc.files()
                    .generateIds(count=20, space="drive", type="files")
                    .execute()
                )
                self._ids.extend(resp["ids"])
            return self._ids.pop()

    def _create_idempotent(self, file_id: str | None, do: Callable[[], dict]) -> dict:
        """Run a create. If it fails but a file with our pre-generated id exists,
        an earlier attempt (retry after a timeout, or before a crash) already
        succeeded — return that file instead of failing or duplicating."""
        try:
            return do()
        except HttpError:
            if file_id:
                existing = self.get_file(file_id)
                if existing is not None:
                    return existing
            raise

    def create_folder(self, name: str, parent_id: str, file_id: str | None = None) -> dict:
        body: dict[str, Any] = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]}
        if file_id:
            body["id"] = file_id
        return self._create_idempotent(
            file_id,
            lambda: self._retry(
                lambda: self._svc.files().create(body=body, fields=FILE_FIELDS).execute(),
                write=True,
            ),
        )

    def upload_new(
        self,
        path: Path,
        name: str,
        parent_id: str,
        mtime: float | None = None,
        file_id: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {"name": name, "parents": [parent_id]}
        if mtime is not None:
            body["modifiedTime"] = _rfc3339(mtime)
        if file_id:
            body["id"] = file_id
        return self._create_idempotent(
            file_id,
            lambda: self._upload(
                lambda media: self._svc.files().create(
                    body=body, media_body=media, fields=FILE_FIELDS
                ),
                path,
            ),
        )

    def update_content(self, file_id: str, path: Path, mtime: float | None = None) -> dict:
        body: dict[str, Any] = {}
        if mtime is not None:
            body["modifiedTime"] = _rfc3339(mtime)
        return self._upload(
            lambda media: self._svc.files().update(
                fileId=file_id, body=body, media_body=media, fields=FILE_FIELDS
            ),
            path,
        )

    def update_metadata(
        self,
        file_id: str,
        *,
        name: str | None = None,
        add_parent: str | None = None,
        remove_parent: str | None = None,
    ) -> dict:
        body = {"name": name} if name else {}
        kw = {}
        if add_parent:
            kw["addParents"] = add_parent
        if remove_parent:
            kw["removeParents"] = remove_parent
        return self._retry(
            lambda: self._svc.files()
            .update(fileId=file_id, body=body, fields=FILE_FIELDS, **kw)
            .execute(),
            write=True,
        )

    def trash(self, file_id: str) -> None:
        try:
            self._retry(
                lambda: self._svc.files()
                .update(fileId=file_id, body={"trashed": True}, fields="id")
                .execute(),
                write=True,
            )
        except HttpError as err:
            if err.resp.status != 404:
                raise

    def _upload(self, make_request: Callable[[MediaFileUpload], Any], path: Path) -> dict:
        size = path.stat().st_size
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        resumable = size > RESUMABLE_THRESHOLD
        media = MediaFileUpload(str(path), mimetype=mime, resumable=resumable, chunksize=CHUNK_SIZE)
        request = make_request(media)
        if not resumable:
            return self._retry(request.execute, write=True)
        resp = None
        while resp is None:
            _, resp = self._retry(request.next_chunk, write=True)
        return resp
