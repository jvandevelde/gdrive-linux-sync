"""Shared request throttling and Drive's "slow down" answers."""

import threading
import time

import httplib2
from googleapiclient.errors import HttpError

from gdrivesync.drive import RateLimiter, with_retry


def http_error(status, retry_after=None, reason=None):
    headers = {"status": status}
    if retry_after is not None:
        headers["retry-after"] = str(retry_after)
    body = (b'{"error": {"message": "m", "errors": [{"reason": "%s"}]}}' % reason.encode()
            if reason else b"{}")
    return HttpError(httplib2.Response(headers), body)


def test_bucket_paces_requests_and_writes_separately():
    lim = RateLimiter(rate=100, burst=5, write_rate=20, write_burst=2)
    t0 = time.monotonic()
    for _ in range(15):  # 5 free, 10 more at 100/s ≈ 0.1 s
        lim.acquire()
    reads = time.monotonic() - t0
    assert 0.07 < reads < 0.5
    t0 = time.monotonic()
    for _ in range(6):  # 2 free, 4 more at 20/s ≈ 0.2 s
        lim.acquire(write=True)
    assert 0.15 < time.monotonic() - t0 < 0.8


def test_cool_down_pauses_every_thread():
    lim = RateLimiter(rate=1000, burst=1000)
    lim.cool_down(0.4)
    took = []

    def worker():
        t0 = time.monotonic()
        lim.acquire()
        took.append(time.monotonic() - t0)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(took) == 4 and min(took) > 0.3


def test_rate_limit_answer_honours_retry_after():
    lim = RateLimiter(rate=1000, burst=1000)
    calls = []

    def fn():
        calls.append(time.monotonic())
        if len(calls) == 1:
            raise http_error(429, retry_after=1)
        return "ok"

    assert with_retry(fn, limiter=lim) == "ok"
    assert calls[1] - calls[0] >= 1.0


def test_403_user_rate_limit_is_shared_and_retried():
    lim = RateLimiter(rate=1000, burst=1000)
    calls = []

    def fn():
        calls.append(1)
        if len(calls) == 1:
            raise http_error(403, reason="userRateLimitExceeded")
        return "ok"

    t0 = time.monotonic()
    assert with_retry(fn, limiter=lim) == "ok"
    assert time.monotonic() - t0 >= 1.0  # first backoff step, applied via the shared pause


def test_other_403_is_not_retried():
    def fn():
        raise http_error(403, reason="insufficientFilePermissions")

    try:
        with_retry(fn, limiter=RateLimiter())
    except HttpError as e:
        assert e.resp.status == 403
    else:
        raise AssertionError("should have raised")
