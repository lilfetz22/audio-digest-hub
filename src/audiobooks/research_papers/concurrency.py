"""Bounded concurrency for the research pipeline's LLM calls.

OpenRouter documents no concurrent-request cap for free models, only request
rates (20/minute) and daily totals. The shared ``RateLimiter`` enforces the
per-minute rate across every thread, so the worker count only has to be small
enough to stay polite to the upstream free providers, which answer 429 or empty
bodies more often under load (``openrouter_client`` retries both).
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable, List, TypeVar

T = TypeVar("T")
R = TypeVar("R")

# Requests in flight at once. Free-model calls take 30s-8min each, so four
# workers stay far below 20 requests/minute while still cutting a serial run
# to about a quarter of its wall-clock time.
DEFAULT_LLM_CONCURRENCY = 4


def run_concurrently(
    fn: Callable[[T], R], items: Iterable[T], max_workers: int
) -> List[R]:
    """Apply ``fn`` to every item, at most ``max_workers`` at a time.

    Results come back in input order, regardless of completion order. ``fn``
    must handle its own failures and return a sentinel (e.g. ``None``): an
    exception it lets escape is re-raised here once every call has finished.

    ``max_workers <= 1`` runs everything in the calling thread, in order.
    """
    work = list(items)
    workers = max(1, min(max_workers, len(work)))
    if workers == 1:
        return [fn(item) for item in work]
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="llm") as pool:
        return list(pool.map(fn, work))
