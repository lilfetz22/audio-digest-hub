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

    Safe to share across threads. ``wait`` works out the delay under the lock,
    sleeps with the lock released, then re-checks, so a thread that is waiting
    never stalls another thread's ``record``. The request slot is claimed in
    the same locked step that confirms there is room, so concurrent callers
    cannot overshoot the limit together. Token usage is only known once a call
    finishes, so calls still in flight are not yet counted against the (coarse)
    token budget.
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

    def _delay_needed(self, window_start: float, estimated_tokens: int) -> float:
        """Seconds until a request fits in the window; ``0`` if it fits now.

        Caller must hold the lock and have pruned to ``window_start``.
        """
        delay = 0.0

        if len(self._request_timestamps) >= self.max_requests_per_minute:
            delay = max(delay, self._request_timestamps[0] - window_start)
            logger.info(
                f"Rate limit: {len(self._request_timestamps)} requests in last "
                f"60s, waiting {delay:.1f}s..."
            )

        # An empty window never blocks, so a single request larger than the
        # whole budget still goes through rather than waiting forever.
        tokens_in_window = sum(c for _, c in self._token_usage)
        if (
            self._token_usage
            and tokens_in_window + estimated_tokens > self.max_tokens_per_minute
        ):
            token_delay = self._token_usage[0][0] - window_start
            delay = max(delay, token_delay)
            logger.info(
                f"Rate limit: ~{tokens_in_window:,} tokens in last 60s, "
                f"waiting {token_delay:.1f}s..."
            )

        return delay

    def wait(self, estimated_tokens: int) -> None:
        """Block until sending another request would stay within the limits."""
        while True:
            with self._lock:
                now = time.time()
                window_start = now - 60
                self._prune(window_start)
                delay = self._delay_needed(window_start, estimated_tokens)
                if delay <= 0:
                    # Claim the slot in the same locked step that found room.
                    self._request_timestamps.append(now)
                    return
            # Sleep outside the lock; another thread may take the slot first,
            # in which case the next pass simply waits again.
            time.sleep(delay + 0.1)

    def record(self, tokens: int) -> None:
        """Record token usage for rate limiting."""
        with self._lock:
            self._token_usage.append((time.time(), tokens))
