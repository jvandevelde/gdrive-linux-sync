"""Run the engine's per-item work with its slow parts in parallel.

An item handler is a generator. It runs on the sync thread — so all decisions,
DB writes and local file moves stay single-threaded — and ``yield``s a callable
for anything slow (a transfer, a Drive lookup, hashing a big file). The callable
runs on a worker thread; its result (or exception) is sent back into the
generator on the sync thread, which then carries on::

    def handler():
        md5 = yield lambda: md5_file(path)          # worker
        f = yield lambda: client.upload_new(...)    # worker
        db.upsert(...)                              # sync thread
"""

from __future__ import annotations

import types
from collections.abc import Callable, Generator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Any

Step = Callable[[], Any]


class Tasks:
    def __init__(self, workers: int = 1, stop_on: tuple[type[BaseException], ...] = ()):
        """With workers <= 1 everything runs inline, in order (dry runs, tests).
        Exceptions of a ``stop_on`` type aren't the item's fault (e.g. offline):
        they're re-raised from start() / wait_all() instead of reported per item."""
        self.workers = workers
        self.stop_on = stop_on
        self._pool: ThreadPoolExecutor | None = None
        self._inflight: dict[Future, tuple[Generator, Callable | None, Callable]] = {}
        self._stop: BaseException | None = None
        self.started = 0

    @property
    def busy(self) -> bool:
        return bool(self._inflight)

    def start(self, gen, ok: Callable[[], None] | None, err: Callable[[Exception], None]) -> None:
        """Run a handler (a generator, or an already-finished plain result)."""
        if self._stop is not None:
            raise self._stop
        self.started += 1
        if isinstance(gen, types.GeneratorType):
            self._advance(gen, ok, err, None, None)
        elif ok:
            ok()
        if self._stop is not None and not self._inflight:
            stop, self._stop = self._stop, None
            raise stop

    def run(self, gen) -> Any:
        """Run a handler to completion right here (steps inline) and return its
        result; exceptions propagate. For the few places that need the answer."""
        if not isinstance(gen, types.GeneratorType):
            return gen
        value: Any = None
        exc: BaseException | None = None
        while True:
            try:
                step = gen.throw(exc) if exc is not None else gen.send(value)
            except StopIteration as done:
                return done.value
            try:
                value, exc = step(), None
            except Exception as e:  # noqa: BLE001 — handed back to the generator
                value, exc = None, e

    def wait_all(self) -> None:
        """Let everything in flight finish (their follow-up steps run here).
        Then re-raise a stop_on error if one happened."""
        while self._inflight:
            done, _ = wait(list(self._inflight), return_when=FIRST_COMPLETED)
            for fut in done:
                entry = self._inflight.pop(fut, None)
                if entry is None:
                    continue  # finished by a nested wait_all()
                gen, ok, err = entry
                exc = fut.exception()
                self._advance(gen, ok, err, None if exc else fut.result(), exc)
        if self._stop is not None:
            stop, self._stop = self._stop, None
            raise stop

    def drain(self) -> None:
        """wait_all() without raising: for a pass that's already failing."""
        try:
            self.wait_all()
        except BaseException:  # noqa: BLE001
            pass

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=True)
            self._pool = None

    # ------------------------------------------------------------------ internals
    def _advance(self, gen, ok, err, value, exc) -> None:
        while True:
            try:
                step = gen.throw(exc) if exc is not None else gen.send(value)
            except StopIteration:
                if ok:
                    ok()
                return
            except self.stop_on as e:
                self._stop = self._stop or e
                return
            except Exception as e:  # noqa: BLE001 — this item failed; others go on
                err(e)
                return
            if self.workers > 1:
                if self._pool is None:
                    self._pool = ThreadPoolExecutor(self.workers, thread_name_prefix="transfer")
                self._inflight[self._pool.submit(step)] = (gen, ok, err)
                return
            try:
                value, exc = step(), None
            except Exception as e:  # noqa: BLE001 — handed back to the generator
                value, exc = None, e
