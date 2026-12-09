"""Tests for concurrency.py — run_concurrently."""

import threading

import pytest

from research_papers.concurrency import run_concurrently


def test_results_keep_input_order_even_when_completion_order_differs():
    gate = threading.Event()

    def slow_first(x):
        if x == 0:
            gate.wait(timeout=5)  # finishes last
        else:
            gate.set()
        return x * 10

    assert run_concurrently(slow_first, [0, 1, 2], max_workers=3) == [0, 10, 20]


def test_empty_input_returns_empty_list():
    assert run_concurrently(lambda x: x, [], max_workers=4) == []


def test_single_worker_runs_in_calling_thread_in_order():
    seen = []

    def record(x):
        seen.append((x, threading.current_thread() is threading.main_thread()))
        return x

    assert run_concurrently(record, [1, 2, 3], max_workers=1) == [1, 2, 3]
    assert seen == [(1, True), (2, True), (3, True)]


def test_never_exceeds_max_workers():
    lock = threading.Lock()
    active = 0
    peak = 0

    def work(_):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        threading.Event().wait(0.02)
        with lock:
            active -= 1

    run_concurrently(work, range(12), max_workers=3)

    assert 1 < peak <= 3


def test_exception_escapes_after_all_calls_finish():
    done = []

    def boom(x):
        if x == 1:
            raise ValueError("bad item")
        done.append(x)
        return x

    with pytest.raises(ValueError, match="bad item"):
        run_concurrently(boom, [0, 1, 2], max_workers=2)
    assert sorted(done) == [0, 2]
