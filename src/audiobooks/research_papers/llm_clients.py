"""LLM client composition: OpenRouter first, Gemini as a one-shot fallback.

``build_llm_client`` returns the object every LLM caller shares. Calls go to
OpenRouter (which retries transient failures itself). If OpenRouter still fails
— retries exhausted, a rejected request such as a context-size error, an empty
reply — the same call is retried once on Gemini. Without a Gemini key the
wrapper simply re-raises, so the pipeline runs on OpenRouter alone.
"""

import logging
import time

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from .interfaces import LLMClient
from .openrouter_client import (
    BASE_DELAY,
    MAX_ATTEMPTS,
    MAX_DELAY,
    TRANSIENT_ERRORS,
    EmptyResponseError,
    OpenRouterClient,
    jittered,
)
from .rate_limiter import RateLimiter

logger = logging.getLogger(__name__)


# Alias Google moves to the newest Flash release (it can point at a preview
# build). Override with ``[Gemini] FALLBACK_MODEL`` to pin a stable model ID.
GEMINI_FALLBACK_MODEL = "gemini-flash-latest"

# Per-request ceiling in milliseconds (the unit ``HttpOptions.timeout`` takes).
# The SDK default is no timeout, which let a stalled connection hang a CI run.
GEMINI_REQUEST_TIMEOUT_MS = 120_000


class GeminiFallbackClient:
    """Calls Gemini directly; only ever used after OpenRouter has failed."""

    def __init__(
        self,
        api_key: str,
        model: str = GEMINI_FALLBACK_MODEL,
        client: genai.Client | None = None,
    ) -> None:
        if not api_key or not model:
            raise ValueError("Gemini API key and model are both required.")
        self.model = model
        self._client = client or genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=GEMINI_REQUEST_TIMEOUT_MS),
        )

    def generate(
        self,
        user_prompt: str,
        system_prompt: str | None = None,
        response_format: dict | None = None,
    ) -> str:
        """Return Gemini's text reply, retrying transient errors and 429 rate limits.

        ``response_format`` is an OpenAI-style structure that Gemini does not
        understand; it is ignored here, so callers must still validate the
        output (they already do).

        Raises:
            genai_errors.ClientError: a 4xx other than 429 (bad key, bad request), or
                a 429 still failing on the last attempt.
            genai_errors.ServerError, httpx.TransportError, EmptyResponseError:
                the last transient failure once attempts are exhausted.
        """
        config_kwargs: dict = {"temperature": 0.7}
        if system_prompt:
            config_kwargs["system_instruction"] = system_prompt

        for attempt in range(MAX_ATTEMPTS):
            try:
                response = self._client.models.generate_content(
                    model=self.model,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
                if not response.text:
                    raise EmptyResponseError(
                        f"Gemini {self.model} returned no text "
                        f"(finish_reason may be SAFETY/MAX_TOKENS)"
                    )
                logger.info(f"Gemini fallback model succeeded: {self.model}")
                return response.text
            except (genai_errors.ServerError, *TRANSIENT_ERRORS) as e:
                if attempt == MAX_ATTEMPTS - 1:
                    raise
                delay = jittered(min(BASE_DELAY * (2**attempt), MAX_DELAY))
                logger.warning(
                    f"Transient error from Gemini {self.model}: {e}. "
                    f"Retrying in {delay:.1f}s (attempt {attempt + 1}/{MAX_ATTEMPTS})..."
                )
                time.sleep(delay)
            except genai_errors.ClientError as e:
                # 429 is a per-minute quota window, so retry with a long back-off;
                # any other 4xx (bad key, bad request) will never succeed.
                if getattr(e, "code", None) != 429 or attempt == MAX_ATTEMPTS - 1:
                    raise
                delay = jittered(MAX_DELAY)
                logger.warning(
                    f"Gemini {self.model} rate-limited (429). "
                    f"Retrying in {delay:.0f}s (attempt {attempt + 1}/{MAX_ATTEMPTS})..."
                )
                time.sleep(delay)
        raise RuntimeError(f"Gemini model {self.model} failed after retries.")


# Failures that mean "this provider could not answer", as opposed to a bug in
# our own code. Only these are routed to the fallback; a TypeError or
# AttributeError propagates so a broken primary cannot hide behind Gemini.
# RuntimeError covers EmptyResponseError and the retry loops' exhaustion error.
PROVIDER_ERRORS = (
    httpx.HTTPError,  # HTTPStatusError (4xx/5xx) and TransportError
    EmptyResponseError,
    RuntimeError,
    OSError,
    genai_errors.APIError,
)


class FallbackLLMClient:
    """Tries ``primary``; on a provider failure retries the call once on ``fallback``."""

    def __init__(self, primary: LLMClient, fallback: LLMClient | None = None) -> None:
        self.primary = primary
        self.fallback = fallback

    def generate(
        self,
        user_prompt: str,
        system_prompt: str | None = None,
        response_format: dict | None = None,
    ) -> str:
        try:
            return self.primary.generate(user_prompt, system_prompt, response_format)
        except PROVIDER_ERRORS as primary_error:
            if self.fallback is None:
                raise
            logger.warning(
                f"Primary LLM failed ({type(primary_error).__name__}: {primary_error}). "
                f"Retrying on fallback..."
            )
            try:
                return self.fallback.generate(
                    user_prompt, system_prompt, response_format
                )
            except Exception as fallback_error:
                # Keep the OpenRouter failure visible in the traceback too.
                raise fallback_error from primary_error


def build_llm_client(
    openrouter_api_key: str,
    openrouter_model: str,
    gemini_api_key: str | None = None,
    gemini_model: str = GEMINI_FALLBACK_MODEL,
    rate_limiter: RateLimiter | None = None,
) -> FallbackLLMClient:
    """Build the shared client: OpenRouter, plus Gemini when a key is configured.

    When a ``rate_limiter`` is given, every OpenRouter retry is charged to it,
    so the requests really sent to OpenRouter count against the free-tier
    limit, not just the logical calls. Gemini has its own quota and is not
    charged.
    """
    before_retry = (lambda: rate_limiter.wait(0)) if rate_limiter else None
    primary = OpenRouterClient(
        api_key=openrouter_api_key,
        model=openrouter_model,
        before_retry=before_retry,
    )
    fallback = (
        GeminiFallbackClient(api_key=gemini_api_key, model=gemini_model)
        if gemini_api_key
        else None
    )
    if fallback is None:
        logger.info("No Gemini key configured; running on OpenRouter only.")
    else:
        logger.info(f"Gemini fallback enabled: {gemini_model}")
    return FallbackLLMClient(primary, fallback)
