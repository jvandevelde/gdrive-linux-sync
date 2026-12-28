"""Background sync service: file watcher + Drive change polling around one
SyncEngine per folder pair.

All sync work happens on one thread (the loop in ``run``), so engines and their
SQLite DBs never see concurrent access. The watchdog thread only enqueues.

Drive's change feed is account-wide, so pairs at the same feed position share a
single ``changes.list`` call; each engine ignores changes outside its folder.
"""

from __future__ import annotations

import logging
import os
import posixpath
import queue
import signal
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from gdrivesync.config import TMP_DIRNAME
from gdrivesync.drive import AuthExpired, InvalidPageToken
from gdrivesync.engine import FULL_CHECK_KEY, UNREACHABLE, MassDeleteError, SyncEngine
from gdrivesync.state import is_corruption

log = logging.getLogger("gdrivesync.daemon")

DEBOUNCE_S = 2.0  # quiet time after the last local event before scanning
MAX_DELAY_S = 15.0  # ...but never wait longer than this while events keep coming
FULL_SCAN_S = 600.0  # periodic safety-net scan (inotify can drop events)
FULL_SCAN_NO_WATCH_S = 60.0  # when inotify isn't available
MAX_BACKOFF_S = 300.0
FULL_CHECK_RETRY_S = 600.0  # after a full check that failed
TRANSFER_BATCH = 200  # transfers a local pass starts before coming back to the loop
PROBE_MIN_S = 15.0  # while offline: first reconnection attempt…
PROBE_MAX_S = 60.0  # …backing off to this

ONLINE, OFFLINE, SIGNED_OUT = "online", "offline", "signed_out"


class _Handler(FileSystemEventHandler):
    def __init__(self, index: int, root: Path, q: queue.Queue):
        self.index = index
        self.root = str(root)
        self.q = q

    def _rel(self, path: str | bytes) -> str | None:
        path = os.fsdecode(path)
        if path == self.root or not path.startswith(self.root + os.sep):
            return None
        rel = path[len(self.root) + 1 :]
        return None if rel.split("/", 1)[0] == TMP_DIRNAME else rel

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.event_type in ("opened", "closed_no_write"):
            return
        src = self._rel(event.src_path)
        dest = self._rel(getattr(event, "dest_path", "") or "")
        if src is None and dest is None:
            return
        if event.event_type == "moved" and src and dest:
            self.q.put(("move", self.index, (src, dest)))
        # The folders to rescan: where it happened (and the folder itself).
        dirs = {posixpath.dirname(r) for r in (src, dest) if r is not None}
        if event.is_directory:
            dirs.update(r for r in (src, dest) if r)
        self.q.put(("dirty", self.index, dirs))


@dataclass
class _Slot:
    engine: SyncEngine
    first_dirty: float | None = None
    last_event: float | None = None
    moves: list[tuple[str, str]] = field(default_factory=list)
    disabled: bool = False  # state DB unusable and couldn't be rebuilt
    # What the next local pass looks at: everything, or just these folders.
    full: bool = False
    dirs: set[str] = field(default_factory=set)

    def mark(self, now: float, dirs=None) -> None:
        """Something changed: in ``dirs`` (folders), or anywhere if None."""
        self.last_event = now
        self.first_dirty = self.first_dirty or now
        if dirs is None:
            self.full = True
        else:
            self.dirs.update(dirs)

    def mark_now(self, now: float) -> None:
        """Scan everything, without waiting for the debounce."""
        self.full = True
        self.first_dirty, self.last_event = now, now - DEBOUNCE_S

    def take_scope(self) -> set[str] | None:
        scope = None if self.full else self.dirs
        self.full, self.dirs = False, set()
        return scope

    def due(self, now: float) -> bool:
        return self.first_dirty is not None and (
            now - self.last_event >= DEBOUNCE_S or now - self.first_dirty >= MAX_DELAY_S
        )

    def deadline(self) -> float | None:
        if self.first_dirty is None:
            return None
        return min(self.last_event + DEBOUNCE_S, self.first_dirty + MAX_DELAY_S)


class Daemon:
    def __init__(
        self,
        engines: list[SyncEngine] | SyncEngine,
        *,
        poll_interval_s: float = 45.0,
        full_check_s: float = 24 * 3600,
        watch: bool = True,
        rebuild=None,
        reload_auth=None,
    ):
        """``rebuild(engine) -> engine`` is called when a pair's state DB turns
        out to be corrupt while running; it should quarantine the DB and return
        a freshly rebuilt engine for the same pair.

        ``reload_auth() -> bool`` is called while signed out; it should switch the
        client to a newer stored sign-in and return True if there was one."""
        self.rebuild = rebuild
        self.reload_auth = reload_auth
        if isinstance(engines, SyncEngine):
            engines = [engines]
        if not engines:
            raise ValueError("no folder pairs to sync")
        self.slots = [_Slot(e) for e in engines]
        self.client = engines[0].client
        self.poll_interval_s = poll_interval_s
        self.full_check_s = full_check_s
        self.watch = watch
        self.q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._observer: Observer | None = None
        self.watching = False
        self.paused = False
        self._poll_now = False
        # ONLINE, OFFLINE (Drive unreachable) or SIGNED_OUT (sign-in refused).
        # While not online nothing is synced; changes wait until it's back.
        self.connection = ONLINE
        self.connection_error = ""
        self._next_probe = 0.0
        self._probe_delay = PROBE_MIN_S
        # Called with absolute paths whose sync status may have changed (D-Bus).
        self.status_listeners: list = []
        # Called with no arguments when paused/connection state changes (D-Bus).
        self.state_listeners: list = []
        for slot in self.slots:
            self._wire(slot.engine)

    def _wire(self, engine: SyncEngine) -> None:
        root = str(engine.root)
        # Big uploads go in batches so Drive polling, Pause etc. keep working.
        engine.batch_limit = TRANSFER_BATCH

        def changed(rels: list[str]) -> None:
            paths = [root if not r else f"{root}/{r}" for r in rels]
            for fn in list(self.status_listeners):
                try:
                    fn(paths)
                except Exception:  # noqa: BLE001
                    log.exception("status listener failed")

        engine.listeners.append(changed)

    # ---------------------------------------------------------------- control
    def stop(self) -> None:
        self._stop.set()
        self.q.put(("stop", None, None))

    def call_soon(self, fn) -> None:
        """Run fn on the sync thread (the only thread that may touch engines)."""
        self.q.put(("call", None, fn))

    def sync_now(self) -> None:
        """Scan every folder and poll Drive right away."""
        def go():
            now = time.monotonic()
            for slot in self._active():
                slot.mark_now(now)
            self._poll_now = True
            self._next_probe, self._probe_delay = now, PROBE_MIN_S  # if offline: retry now
        self.call_soon(go)

    def slot_for(self, pair_name: str) -> "_Slot | None":
        return next((s for s in self.slots if s.engine.name == pair_name), None)

    def install_signal_handlers(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: self.stop())

    # ---------------------------------------------------------------- pieces
    def _start_watcher(self) -> bool:
        if not self.watch:
            return False
        try:
            self._observer = Observer()
            for i, slot in enumerate(self.slots):
                root = slot.engine.root
                self._observer.schedule(_Handler(i, root, self.q), str(root), recursive=True)
            self._observer.start()
            return True
        except OSError as e:
            log.warning(
                "File watching unavailable (%s); falling back to scanning every %ds. "
                "Raise fs.inotify.max_user_watches if this is a large tree.",
                e, FULL_SCAN_NO_WATCH_S,
            )
            self._observer = None
            return False

    # ---------------------------------------------------------------- connection
    def _notify_state(self) -> None:
        for fn in list(self.state_listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.exception("state listener failed")

    def _unreachable(self, e: Exception) -> None:
        """Drive can't be reached or refused our sign-in: stop syncing until it's back."""
        state = SIGNED_OUT if isinstance(e, AuthExpired) else OFFLINE
        self.connection_error = str(e)
        if self.connection == state:
            return
        was_online = self.connection == ONLINE
        self.connection = state
        if state == SIGNED_OUT:
            log.error("%s. Sign in again: gdrivesync login (syncing resumes by itself)", e)
        else:
            log.warning("Offline (%s); changes will sync when the connection is back", e)
        if was_online:
            self._probe_delay = PROBE_MIN_S
            self._next_probe = time.monotonic() + self._probe_delay
        self._notify_state()

    def _probe(self, now: float) -> None:
        """While offline / signed out: try Drive again, backing off."""
        self._next_probe = now + self._probe_delay
        self._probe_delay = min(PROBE_MAX_S, self._probe_delay * 2)
        if self.connection == SIGNED_OUT:
            try:
                if self.reload_auth is None or not self.reload_auth():
                    return  # same refused sign-in; wait for `gdrivesync login`
            except Exception as e:  # noqa: BLE001
                log.warning("couldn't load the new sign-in: %s", e)
                return
        try:
            self.client.start_page_token()
        except UNREACHABLE as e:
            self._unreachable(e)
            return
        except Exception:  # noqa: BLE001 — Drive answered: we're connected
            pass
        log.info("Connected to Google Drive again; catching up")
        self.connection, self.connection_error = ONLINE, ""
        self._probe_delay = PROBE_MIN_S
        for slot in self._active():
            slot.mark_now(now)
        self._poll_now = True
        self._notify_state()

    def _watcher_alive(self) -> bool:
        obs = self._observer
        return obs is not None and obs.is_alive() and all(e.is_alive() for e in obs.emitters)

    def _safe(self, what: str, fn, *args, slot: "_Slot | None" = None):
        try:
            return fn(*args)
        except UNREACHABLE as e:
            self._unreachable(e)
            return None
        except Exception as e:  # noqa: BLE001 — keep the service alive
            if slot is not None and is_corruption(e):
                self._handle_corruption(slot, e)
            elif isinstance(e, MassDeleteError):
                log.error("%s stopped: %s", what, e)  # expected; no traceback
            else:
                log.exception("%s failed", what)
            return None

    def _handle_corruption(self, slot: "_Slot", e: Exception) -> None:
        eng = slot.engine
        log.error("[%s] sync state is corrupted (%s); rebuilding it", self._label(eng), e)
        if self.rebuild is None:
            slot.disabled = True
            log.error("[%s] paused: restart the service to rebuild", self._label(eng))
            return
        try:
            slot.engine = self.rebuild(eng)
            self._wire(slot.engine)
        except Exception:  # noqa: BLE001
            slot.disabled = True
            log.exception("[%s] rebuild failed; this folder is paused until restart",
                          self._label(eng))
            return
        log.warning("[%s] rebuilt sync state; continuing", self._label(slot.engine))
        slot.mark(time.monotonic())

    def _active(self) -> list["_Slot"]:
        return [s for s in self.slots if not s.disabled]

    def _label(self, eng: SyncEngine) -> str:
        return eng.name or str(eng.root)

    def _local(self, slot: _Slot, now: float) -> None:
        eng = slot.engine
        slot.first_dirty = slot.last_event = None
        scope = slot.take_scope()
        while slot.moves and self.connection == ONLINE:
            src, dest = slot.moves[0]
            self._safe(f"[{self._label(eng)}] move", eng.local_move_event, src, dest, slot=slot)
            if self.connection == ONLINE:
                slot.moves.pop(0)
        if self.connection != ONLINE:
            return  # everything stays pending; reconnecting rescans
        stats = self._safe(f"[{self._label(eng)}] local sync", eng.local_pass, scope, slot=slot)
        if stats and stats.changed:
            log.info("[%s] local: %s", self._label(eng), _summary(stats))
        if (stats and stats.deferred) or eng.dirty:
            # Look again once files still being written have settled (and
            # everywhere if the pass created files of its own, e.g. conflicts).
            slot.full = slot.full or eng.dirty
            slot.dirs.update(eng.deferred_dirs)
            eng.dirty = False
            slot.first_dirty = slot.last_event = now + eng.settle_s - DEBOUNCE_S

    def poll_remote(self) -> bool:
        """One Drive change-feed poll for every pair. Returns False on any failure."""
        groups: dict[str | None, list[_Slot]] = defaultdict(list)
        for slot in self._active():
            groups[self._safe("read state", lambda e=slot.engine: e.db.page_token, slot=slot)
                   ].append(slot)
        ok = True
        for token, slots in groups.items():
            if token is None:
                continue
            try:
                changes, new_token = self.client.changes_since(token)
            except UNREACHABLE as e:
                self._unreachable(e)
                return False
            except InvalidPageToken as e:
                # Detected a rejected feed position: recover each affected pair.
                for slot in slots:
                    eng = slot.engine
                    stats = self._safe(f"[{self._label(eng)}] recovery", eng.recover_feed, e,
                                       slot=slot)
                    if stats is None:
                        ok = False
                    else:
                        log.warning("[%s] recovered by full comparison with Drive: %s",
                                    self._label(eng), _summary(stats))
                    if eng.dirty:
                        eng.dirty = False
                        slot.mark(time.monotonic())
                continue
            except Exception:  # noqa: BLE001
                log.exception("polling Drive failed")
                ok = False
                continue
            for slot in slots:
                eng = slot.engine
                stats = self._safe(f"[{self._label(eng)}] remote sync", eng.apply_changes,
                                   changes, new_token, slot=slot)
                if self.connection != ONLINE:
                    return False
                if stats is None:
                    ok = False
                elif stats.changed:
                    log.info("[%s] Drive: %s", self._label(eng), _summary(stats))
                if eng.dirty:
                    eng.dirty = False
                    slot.mark(time.monotonic())
        return ok

    def full_checks_due(self) -> None:
        """Periodic safety net on the Drive side (like the local full scan):
        compare each pair with Drive and report anything the change feed missed."""
        if self.full_check_s <= 0:
            return
        now = time.time()
        for slot in self._active():
            eng = slot.engine
            raw = self._safe("read state", eng.db.get, FULL_CHECK_KEY, slot=slot)
            if slot.engine is not eng or slot.disabled:
                continue  # was just rebuilt / paused
            last = float(raw or 0)
            if now - last < self.full_check_s:
                continue
            if last == 0:
                # Never checked (e.g. fresh pull): start the clock instead of
                # re-listing Drive right after a full download.
                eng.db.set(FULL_CHECK_KEY, str(now))
                continue
            stats = self._safe(f"[{self._label(eng)}] full check", eng.full_check, slot=slot)
            if stats is None:
                # Try again before the next one is due, but don't re-list Drive every poll.
                if self.connection == ONLINE and slot.engine is eng and not slot.disabled:
                    retry = min(FULL_CHECK_RETRY_S, self.full_check_s)
                    self._safe("save state", eng.db.set, FULL_CHECK_KEY,
                               str(now - self.full_check_s + retry), slot=slot)
                continue
            if stats.changed or stats.errors:
                log.warning("[%s] full check found differences the change feed missed: %s",
                            self._label(eng), _summary(stats))
            else:
                log.info("[%s] full check: everything matches Drive", self._label(eng))
            if eng.dirty:
                eng.dirty = False
                slot.mark(time.monotonic())

    # ---------------------------------------------------------------- loop
    def run(self) -> None:
        watching = self._start_watcher()
        self.watching = watching
        full_scan_every = FULL_SCAN_S if watching else FULL_SCAN_NO_WATCH_S
        for s in self.slots:
            log.info("Syncing %s ⇄ Drive %s", s.engine.root, self._label(s.engine))
        log.info("watching=%s, polling Drive every %ss", watching, self.poll_interval_s)

        now = time.monotonic()
        next_remote = now
        next_full = now + full_scan_every
        for s in self.slots:  # scan once at startup to catch offline changes
            s.mark_now(now)
        remote_failures = 0

        try:
            while not self._stop.is_set():
                now = time.monotonic()
                deadlines = [next_remote, next_full] + [
                    d for d in (s.deadline() for s in self.slots) if d is not None
                ]
                if self.connection != ONLINE:
                    deadlines = [self._next_probe]
                timeout = max(0.0, min(min(deadlines) - now, 1.0))
                try:
                    item = self.q.get(timeout=timeout)
                    while True:
                        kind, idx, payload = item
                        if kind == "stop":
                            return
                        if kind == "call":
                            self._safe("command", payload)
                            item = self.q.get_nowait()
                            continue
                        slot = self.slots[idx]
                        if kind == "move":
                            slot.moves.append(payload)
                        slot.mark(time.monotonic(), payload if kind == "dirty" else ())
                        item = self.q.get_nowait()
                except queue.Empty:
                    pass

                if self.paused:
                    continue
                now = time.monotonic()
                if self.connection != ONLINE:
                    if now >= self._next_probe:
                        self._probe(now)
                    continue

                for slot in self._active():
                    if slot.due(now):
                        self._local(slot, now)

                if self._poll_now:
                    self._poll_now = False
                    next_remote = now
                if now >= next_remote:
                    if self.poll_remote():
                        remote_failures = 0
                        delay = self.poll_interval_s
                    elif self.connection != ONLINE:
                        delay = 0.0  # polled again right after reconnecting
                    else:
                        remote_failures += 1
                        delay = min(MAX_BACKOFF_S, 15.0 * 2 ** (remote_failures - 1))
                    next_remote = time.monotonic() + delay
                    if remote_failures == 0:
                        self.full_checks_due()

                if watching and not self._watcher_alive():
                    # e.g. inotify ran out of watches for new folders mid-run
                    log.warning(
                        "File watching stopped working; scanning every %ds instead. "
                        "Raise fs.inotify.max_user_watches for a tree this large, then "
                        "restart the service.", FULL_SCAN_NO_WATCH_S,
                    )
                    watching = self.watching = False
                    full_scan_every = FULL_SCAN_NO_WATCH_S
                    next_full = min(next_full, now + full_scan_every)
                    for slot in self._active():
                        slot.mark_now(now)
                if now >= next_full:
                    next_full = now + full_scan_every
                    for slot in self._active():
                        if slot.first_dirty is None:
                            slot.mark_now(now)
                        else:
                            slot.full = True  # a scoped pass is due anyway: widen it
        finally:
            if self._observer:
                self._observer.stop()
                self._observer.join(timeout=5)
            log.info("Stopped.")


def _summary(s) -> str:
    parts = [
        f"{n} {label}"
        for n, label in (
            (s.downloaded, "downloaded"),
            (s.uploaded, "uploaded"),
            (s.folders_created, "folders created"),
            (s.moved, "moved"),
            (s.trashed_local, "removed locally"),
            (s.trashed_remote, "trashed on Drive"),
            (len(s.conflicts), "conflicts"),
            (len(s.errors), "errors"),
        )
        if n
    ]
    return ", ".join(parts) or "no changes"
