"""Tests for rate_limiter.py — RateLimiter."""

import threading
import time
from unittest.mock import patch

from research_papers.rate_limiter import RateLimiter


class TestWait:
    def test_tracks_requests(self):
        limiter = RateLimiter()
        limiter.wait(100)
        assert len(limiter._request_timestamps) == 1

    def test_allows_requests_under_limit(self):
        limiter = RateLimiter()
        limiter._request_timestamps = [time.time()] * 10
        limiter.wait(100)  # 10 < 20, must not block
        assert len(limiter._request_timestamps) == 11

    def test_prunes_old_entries(self):
        limiter = RateLimiter()
        old = time.time() - 120
        limiter._request_timestamps = [old] * 5
        limiter._token_usage = [(old, 1000)] * 5
        limiter.wait(100)
        assert len(limiter._request_timestamps) == 1
        assert limiter._token_usage == []

    def test_blocks_when_request_limit_reached(self):
        limiter = RateLimiter(max_requests_per_minute=2)
        now = time.time()
        limiter._request_timestamps = [now - 10, now - 5]

        def fake_sleep(seconds):
            # Simulate the oldest request aging out of the window.
            limiter._request_timestamps = [now - 70, now - 5]

        with patch("research_papers.rate_limiter.time.sleep", side_effect=fake_sleep) as sleep:
            limiter.wait(10)

        sleep.assert_called_once()
        assert sleep.call_args[0][0] > 0

    def test_blocks_when_token_limit_reached(self):
        limiter = RateLimiter(max_tokens_per_minute=1000)
        now = time.time()
        limiter._token_usage = [(now - 10, 900)]

        def fake_sleep(seconds):
            limiter._token_usage = []

        with patch("research_papers.rate_limiter.time.sleep", side_effect=fake_sleep) as sleep:
            limiter.wait(500)

        sleep.assert_called_once()

    def test_oversized_single_request_does_not_raise(self):
        """A request larger than the whole budget must not spin or IndexError."""
        limiter = RateLimiter(max_tokens_per_minute=100)
        limiter.wait(10_000)
        assert len(limiter._request_timestamps) == 1


class TestRecord:
    def test_record_appends(self):
        limiter = RateLimiter()
        limiter.record(5000)
        assert len(limiter._token_usage) == 1
        assert limiter._token_usage[0][1] == 5000

    def test_shared_instance_sees_both_callers(self):
        limiter = RateLimiter()
        limiter.wait(10)
        limiter.record(10)
        limiter.wait(10)
        limiter.record(10)
        assert len(limiter._request_timestamps) == 2
        assert sum(c for _, c in limiter._token_usage) == 20


class TestConcurrentUse:
    def test_waiting_thread_does_not_hold_the_lock(self):
        """A thread sleeping for a free slot must not block other threads."""
        limiter = RateLimiter(max_requests_per_minute=1)
        now = time.time()
        limiter._request_timestamps = [now - 10]
        other_finished = threading.Event()

        def fake_sleep(seconds):
            # Still "waiting" for the slot: another thread must be able to
            # record usage right now, while this sleep is in progress.
            worker = threading.Thread(target=lambda: (limiter.record(5), other_finished.set()))
            worker.start()
            worker.join(timeout=2)
            # The slot frees up once the sleep ends, so the next pass proceeds.
            limiter._request_timestamps = []

        with patch("research_papers.rate_limiter.time.sleep", side_effect=fake_sleep):
            limiter.wait(10)

        assert other_finished.is_set()

    def test_concurrent_waiters_never_overshoot_request_limit(self):
        limiter = RateLimiter(max_requests_per_minute=3)
        peak = 0
        peak_lock = threading.Lock()

        def fake_sleep(_):
            # The window ages out while a thread waits for a slot.
            limiter._request_timestamps.clear()

        def worker():
            nonlocal peak
            limiter.wait(1)
            with peak_lock:
                peak = max(peak, len(limiter._request_timestamps))

        with patch("research_papers.rate_limiter.time.sleep", side_effect=fake_sleep):
            threads = [threading.Thread(target=worker) for _ in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)

        assert peak <= 3
