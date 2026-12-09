"""OpenRouter client: the primary LLM entry point for the research pipeline.

This is the primary LLM client. ``llm_clients.FallbackLLMClient`` wraps it and
retries the same call on Gemini when OpenRouter ultimately fails.

The model is whatever ``OPENROUTER_MODEL`` names, e.g. ``openrouter/free``, which
routes each request to a random free model.

Retries use exponential back-off for 429/5xx, network errors, timeouts and
empty responses (free models fail that way often). A server-supplied
``Retry-After`` header is honoured on 429/5xx, clamped to ``MAX_DELAY``.
"""

import logging
import random
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

import httpx

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# Per-request ceiling. Long transcripts take about a minute; a stalled
# connection would otherwise block the run until the CI job limit.
REQUEST_TIMEOUT_SECONDS = 120

MAX_ATTEMPTS = 4
BASE_DELAY = 5  # seconds; doubles per attempt
MAX_DELAY = 60  # 1 minute cap
RETRYABLE_STATUS = (429, 500, 502, 503, 504)
ERROR_BODY_LOG_CHARS = 300  # cap on how much of an HTTP error body is logged


class EmptyResponseError(RuntimeError):
    """The provider answered 200 but with no usable text."""


# Network-level failures worth retrying. httpx.TransportError already covers
# timeouts, connect/read/write errors, proxy and protocol errors.
TRANSIENT_ERRORS = (httpx.TransportError, OSError, EmptyResponseError)


def jittered(delay: float) -> float:
    """Apply full jitter so concurrent workers do not retry in lockstep."""
    return random.uniform(delay / 2, delay)


def _parse_retry_after(value: str) -> float | None:
    """Parse a Retry-After header value into seconds to wait.

    Supports both delta-seconds (e.g. "12") and HTTP-date
    (e.g. "Wed, 21 Oct 2015 07:28:00 GMT") forms. Returns None if
    ``value`` is absent, empty, or unparseable.
    """
    if not value or not value.strip():
        return None
    value = value.strip()
    # Strict delta-seconds syntax — int() would also accept PEP 515
    # underscores.  Negative values are clamped; servers do emit them.
    if re.fullmatch(r"[+-]?\d+", value):
        return max(float(value), 0.0)
    try:
        retry_date = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if retry_date.tzinfo is None:
        retry_date = retry_date.replace(tzinfo=timezone.utc)
    return max((retry_date - datetime.now(timezone.utc)).total_seconds(), 0.0)


def _retry_delay(response: httpx.Response, attempt: int) -> tuple[float, str]:
    """Seconds to wait before retrying ``response``, and where that came from."""
    retry_after = _parse_retry_after(response.headers.get("Retry-After", ""))
    if retry_after is None:
        delay = jittered(min(BASE_DELAY * (2**attempt), MAX_DELAY))
        return delay, "exponential backoff"
    delay = retry_after
    if delay > MAX_DELAY:
        logger.warning(
            f"Server-supplied Retry-After of {delay:.0f}s exceeds cap; "
            f"clamping to {MAX_DELAY}s."
        )
        delay = MAX_DELAY
    # Spread concurrent workers without ever shortening a server-mandated wait.
    return delay + random.uniform(0, 1), "server Retry-After"


def post_with_retries(
    http_client: httpx.Client,
    url: str,
    *,
    headers: dict,
    payload: dict,
    label: str,
    extract_text: Callable[[dict], str],
    before_retry: Callable[[], None] | None = None,
) -> str:
    """POST ``payload`` and return ``extract_text(response_json)``, retrying.

    Retries (up to ``MAX_ATTEMPTS``) on 429/5xx, network errors, timeouts and
    ``EmptyResponseError``. Any other HTTP error raises immediately.

    ``before_retry`` runs ahead of every attempt after the first, once the
    back-off sleep is over. Callers use it to charge a shared rate limiter for
    the extra request, which they have already charged for the first attempt.

    Raises:
        httpx.HTTPStatusError: a non-retryable HTTP error, or a retryable one
            still failing on the last attempt.
        EmptyResponseError, httpx.TransportError, OSError: the last transient
            failure once attempts are exhausted.
    """
    for attempt in range(MAX_ATTEMPTS):
        is_last = attempt == MAX_ATTEMPTS - 1
        if attempt > 0 and before_retry is not None:
            before_retry()
        try:
            response = http_client.post(url, headers=headers, json=payload)
            if response.status_code in RETRYABLE_STATUS and not is_last:
                delay, source = _retry_delay(response, attempt)
                logger.warning(
                    f"{label} returned {response.status_code}. Retrying in "
                    f"{delay:.0f}s via {source} (attempt {attempt + 1}/{MAX_ATTEMPTS})..."
                )
                time.sleep(delay)
                continue
            if response.status_code >= 400:
                # The body holds the real reason (context length, bad
                # response_format, credits). It never contains request headers,
                # so a short excerpt is safe to log.
                logger.warning(
                    f"{label} returned {response.status_code}: "
                    f"{response.text[:ERROR_BODY_LOG_CHARS]}"
                )
            response.raise_for_status()
            try:
                data = response.json()
            except ValueError as e:
                raise EmptyResponseError(f"{label} returned a non-JSON body") from e
            return extract_text(data)
        except TRANSIENT_ERRORS as e:
            if is_last:
                raise
            delay = jittered(min(BASE_DELAY * (2**attempt), MAX_DELAY))
            logger.warning(
                f"Transient error from {label}: {e}. "
                f"Retrying in {delay:.1f}s (attempt {attempt + 1}/{MAX_ATTEMPTS})..."
            )
            time.sleep(delay)
    raise RuntimeError(f"{label} failed after retries.")


class OpenRouterClient:
    """Calls OpenRouter's OpenAI-compatible chat endpoint with retries."""

    def __init__(
        self,
        api_key: str,
        model: str,
        http_client: httpx.Client | None = None,
        before_retry: Callable[[], None] | None = None,
    ) -> None:
        if not api_key or not model:
            raise ValueError("OpenRouter API key and model are both required.")
        self.api_key = api_key
        self.model = model
        # Called before each retry attempt (not the first), so a shared rate
        # limiter can count the HTTP requests that retries really send.
        self._before_retry = before_retry
        # One connection pool for all calls; httpx.Client is thread-safe.
        self._http_client = http_client or httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)

    def generate(
        self,
        user_prompt: str,
        system_prompt: str | None = None,
        response_format: dict | None = None,
    ) -> str:
        """Return the model's text reply.

        Args:
            user_prompt: The user/content part of the prompt.
            system_prompt: Optional system instruction.
            response_format: Optional OpenAI-style ``response_format`` (e.g. a
                ``json_schema`` structured-output spec), forwarded verbatim.
        """
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})

        payload: dict = {"model": self.model, "messages": messages, "temperature": 0.7}
        if response_format:
            payload["response_format"] = response_format

        return post_with_retries(
            self._http_client,
            OPENROUTER_URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
            payload=payload,
            label=f"OpenRouter {self.model}",
            extract_text=self._extract_text,
            before_retry=self._before_retry,
        )

    def _extract_text(self, data: dict) -> str:
        # OpenRouter can return HTTP 200 with an error payload or an empty
        # choices list (common on free/rate-limited models).
        choices = data.get("choices")
        if not choices:
            err = data.get("error")
            raise EmptyResponseError(
                f"OpenRouter returned no choices for {self.model}"
                + (f": {err}" if err else "")
            )
        choice = choices[0] or {}
        finish_reason = choice.get("finish_reason")
        if finish_reason == "error" or choice.get("error"):
            # A provider failure mid-generation; any partial text is unusable.
            raise EmptyResponseError(
                f"OpenRouter {self.model} errored mid-generation: "
                f"{choice.get('error') or finish_reason}"
            )
        # "message" can be present but null; whitespace-only counts as empty.
        content = ((choice.get("message") or {}).get("content") or "").strip()
        if not content:
            raise EmptyResponseError(f"OpenRouter returned empty content for {self.model}")
        if finish_reason == "length":
            logger.warning(f"OpenRouter {self.model} hit max tokens; reply truncated")
        logger.info(f"OpenRouter model succeeded: {self.model}")
        return content
