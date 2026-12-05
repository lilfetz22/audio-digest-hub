"""Shared sliding-window rate limiter for OpenRouter free-model limits."""

import logging
import threading
import time
from typing import List

logger = logging.getLogger(__name__)

# OpenRouter allows 20 requests/minute on free models. It documents no
# per-minute token limit, so the token budget below is only a coarse guard.
MAX_REQUESTS_PER_MINUTE = 20
MAX_TOKENS_PER_MINUTE = 1_000_000
# Rough chars-to-tokens ratio (1 token ≈ 4 chars is a conservative estimate)
CHARS_PER_TOKEN = 4


class RateLimiter:
    """Sliding 60-second window limiter over requests and estimated tokens.

    A single instance is shared by every component that calls the LLM (the
    transcript and triage generators) so their combined traffic stays under
    the free-model limits.

    Thread-safe, but built for sequential callers: ``wait`` holds the lock
    while it sleeps, so a concurrent ``record`` blocks until the wait ends and
    its usage is stamped late. If the generators are ever made concurrent,
    compute the delay under the lock, release it to sleep, then re-check
    (for example with a ``threading.Condition``).
    """

    def __init__(
        self,
        max_requests_per_minute: int = MAX_REQUESTS_PER_MINUTE,
        max_tokens_per_minute: int = MAX_TOKENS_PER_MINUTE,
    ):
        self.max_requests_per_minute = max_requests_per_minute
        self.max_tokens_per_minute = max_tokens_per_minute
        self._request_timestamps: List[float] = []
        self._token_usage: List[tuple] = []  # (timestamp, token_count)
        self._lock = threading.RLock()

    def _prune(self, window_start: float) -> None:
        self._request_timestamps = [
            t for t in self._request_timestamps if t > window_start
        ]
        self._token_usage = [(t, c) for t, c in self._token_usage if t > window_start]

    def wait(self, estimated_tokens: int) -> None:
        """Block until sending another request would stay within the limits."""
        with self._lock:
            now = time.time()
            window_start = now - 60
            self._prune(window_start)

            # Check request count limit
            while len(self._request_timestamps) >= self.max_requests_per_minute:
                oldest = self._request_timestamps[0]
                wait_time = oldest - window_start
                logger.info(
                    f"Rate limit: {len(self._request_timestamps)} requests in last "
                    f"60s, waiting {wait_time:.1f}s..."
                )
                time.sleep(wait_time + 0.1)
                window_start = time.time() - 60
                self._prune(window_start)

            # Check token count limit
            tokens_in_window = sum(c for _, c in self._token_usage)
            while (
                self._token_usage
                and tokens_in_window + estimated_tokens > self.max_tokens_per_minute
            ):
                oldest_ts = self._token_usage[0][0]
                wait_time = oldest_ts - window_start
                logger.info(
                    f"Rate limit: ~{tokens_in_window:,} tokens in last 60s, "
                    f"waiting {wait_time:.1f}s..."
                )
                time.sleep(wait_time + 0.1)
                window_start = time.time() - 60
                self._prune(window_start)
                tokens_in_window = sum(c for _, c in self._token_usage)

            # Record this request's timestamp
            self._request_timestamps.append(time.time())

    def record(self, tokens: int) -> None:
        """Record token usage for rate limiting."""
        with self._lock:
            self._token_usage.append((time.time(), tokens))
