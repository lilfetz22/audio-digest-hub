"""Tests for llm_clients.py — OpenRouter-first client with a Gemini fallback."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from google.genai import errors as genai_errors

from research_papers import llm_clients, openrouter_client
from research_papers.llm_clients import (
    GEMINI_FALLBACK_MODEL,
    FallbackLLMClient,
    GeminiFallbackClient,
    build_llm_client,
)
from research_papers.openrouter_client import MAX_ATTEMPTS, EmptyResponseError, OpenRouterClient


def _server_error(code=503):
    return genai_errors.ServerError(code, {"error": {"message": "down", "status": "X"}})


def _client_error(code=400):
    return genai_errors.ClientError(code, {"error": {"message": "bad", "status": "X"}})


def _gemini(model_responses):
    """GeminiFallbackClient whose SDK client plays back ``model_responses`` in order.

    Each item is either a string (the reply text) or an exception to raise.
    """
    sdk = MagicMock()
    outcomes = list(model_responses)

    def generate_content(model, contents, config):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)

    sdk.models.generate_content.side_effect = generate_content
    return GeminiFallbackClient(api_key="g-key", client=sdk), sdk


# --- FallbackLLMClient ---------------------------------------------------------


def test_primary_success_never_touches_fallback():
    primary, fallback = MagicMock(), MagicMock()
    primary.generate.return_value = "from primary"

    client = FallbackLLMClient(primary, fallback)

    assert client.generate("u", "s", {"type": "json_object"}) == "from primary"
    primary.generate.assert_called_once_with("u", "s", {"type": "json_object"})
    fallback.generate.assert_not_called()


def test_primary_failure_retries_same_call_on_fallback(caplog):
    primary, fallback = MagicMock(), MagicMock()
    primary.generate.side_effect = httpx.HTTPStatusError(
        "context length exceeded", request=MagicMock(), response=MagicMock()
    )
    fallback.generate.return_value = "from fallback"

    with caplog.at_level("WARNING"):
        result = FallbackLLMClient(primary, fallback).generate("u", "s")

    assert result == "from fallback"
    fallback.generate.assert_called_once_with("u", "s", None)
    assert "Primary LLM failed (HTTPStatusError" in caplog.text


def test_without_fallback_the_primary_error_propagates():
    primary = MagicMock()
    primary.generate.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        FallbackLLMClient(primary).generate("u")


def test_fallback_failure_propagates():
    primary, fallback = MagicMock(), MagicMock()
    primary.generate.side_effect = RuntimeError("primary down")
    fallback.generate.side_effect = ValueError("fallback down")

    with pytest.raises(ValueError, match="fallback down"):
        FallbackLLMClient(primary, fallback).generate("u")


def test_both_fail_keeps_primary_as_cause():
    primary, fallback = MagicMock(), MagicMock()
    primary.generate.side_effect = httpx.ConnectError("or down")
    fallback.generate.side_effect = RuntimeError("gemini down")

    with pytest.raises(RuntimeError, match="gemini down") as excinfo:
        FallbackLLMClient(primary, fallback).generate("u")
    assert isinstance(excinfo.value.__cause__, httpx.ConnectError)


def test_keyboard_interrupt_is_not_routed_to_fallback():
    primary, fallback = MagicMock(), MagicMock()
    primary.generate.side_effect = KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        FallbackLLMClient(primary, fallback).generate("u")
    fallback.generate.assert_not_called()


@pytest.mark.parametrize("bug", [TypeError("bad signature"), AttributeError("nope")])
def test_programming_errors_are_not_routed_to_fallback(bug):
    primary, fallback = MagicMock(), MagicMock()
    primary.generate.side_effect = bug

    with pytest.raises(type(bug)):
        FallbackLLMClient(primary, fallback).generate("u")
    fallback.generate.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        EmptyResponseError("empty"),
        httpx.ReadTimeout("slow"),
        OSError("socket"),
        RuntimeError("exhausted"),
        _server_error(503),
        _client_error(400),
    ],
)
def test_provider_errors_fall_back(failure):
    primary, fallback = MagicMock(), MagicMock()
    primary.generate.side_effect = failure
    fallback.generate.return_value = "from fallback"

    assert FallbackLLMClient(primary, fallback).generate("u") == "from fallback"


@pytest.mark.parametrize("status", [400, 404, 429])
def test_http_status_rejections_fall_back(status):
    """4xx rejections (context size, unknown model, quota) must still fall back."""
    primary, fallback = MagicMock(), MagicMock()
    response = httpx.Response(status, request=httpx.Request("POST", "http://x"))
    primary.generate.side_effect = httpx.HTTPStatusError(
        "rejected", request=response.request, response=response
    )
    fallback.generate.return_value = "from fallback"

    assert FallbackLLMClient(primary, fallback).generate("u") == "from fallback"


# --- GeminiFallbackClient -----------------------------------------------------


def test_gemini_requires_key_and_model():
    with pytest.raises(ValueError):
        GeminiFallbackClient(api_key="")
    with pytest.raises(ValueError):
        GeminiFallbackClient(api_key="k", model="")


def test_gemini_default_model_is_the_latest_flash_alias():
    assert GEMINI_FALLBACK_MODEL == "gemini-flash-latest"
    client, _ = _gemini(["ok"])
    assert client.model == "gemini-flash-latest"


def test_gemini_sdk_client_is_built_with_request_timeout(monkeypatch):
    seen = {}

    class _Recording:
        def __init__(self, api_key, http_options=None):
            seen["api_key"] = api_key
            seen["http_options"] = http_options

    monkeypatch.setattr(llm_clients.genai, "Client", _Recording)
    GeminiFallbackClient(api_key="g-key")

    assert seen["api_key"] == "g-key"
    assert seen["http_options"].timeout == llm_clients.GEMINI_REQUEST_TIMEOUT_MS == 120_000


def test_gemini_sends_model_prompt_and_system_instruction():
    client, sdk = _gemini(["hello"])

    assert client.generate("the prompt", "the system", {"type": "json_schema"}) == "hello"

    kwargs = sdk.models.generate_content.call_args.kwargs
    assert kwargs["model"] == "gemini-flash-latest"
    assert kwargs["contents"] == "the prompt"
    assert kwargs["config"].system_instruction == "the system"
    assert kwargs["config"].temperature == 0.7


def test_gemini_retries_server_errors_then_succeeds(monkeypatch):
    slept = []
    monkeypatch.setattr(llm_clients.time, "sleep", slept.append)
    client, sdk = _gemini([_server_error(503), _server_error(500), "finally"])

    assert client.generate("u") == "finally"
    assert sdk.models.generate_content.call_count == 3
    assert len(slept) == 2


def test_gemini_retries_other_transport_errors(monkeypatch):
    slept = []
    monkeypatch.setattr(llm_clients.time, "sleep", slept.append)
    client, _ = _gemini([httpx.WriteError("w"), httpx.ProxyError("p"), "ok"])

    assert client.generate("u") == "ok"
    assert len(slept) == 2


def test_gemini_retries_timeouts_and_empty_replies(monkeypatch):
    slept = []
    monkeypatch.setattr(llm_clients.time, "sleep", slept.append)
    client, _ = _gemini([httpx.ReadTimeout("stalled"), "", "ok"])

    assert client.generate("u") == "ok"
    assert len(slept) == 2


@pytest.mark.parametrize("code", [400, 401, 403])
def test_gemini_client_errors_are_not_retried(monkeypatch, code):
    slept = []
    monkeypatch.setattr(llm_clients.time, "sleep", slept.append)
    client, sdk = _gemini([_client_error(code)])

    with pytest.raises(genai_errors.ClientError):
        client.generate("u")
    assert sdk.models.generate_content.call_count == 1
    assert slept == []


def test_gemini_429_is_retried_with_long_backoff(monkeypatch):
    slept = []
    monkeypatch.setattr(llm_clients.time, "sleep", slept.append)
    monkeypatch.setattr(llm_clients, "jittered", lambda d: d)
    client, sdk = _gemini([_client_error(429), _client_error(429), "ok"])

    assert client.generate("u") == "ok"
    assert sdk.models.generate_content.call_count == 3
    assert len(slept) == 2
    assert slept == [llm_clients.MAX_DELAY] * 2


def test_gemini_429_every_attempt_raises_after_max_attempts(monkeypatch):
    slept = []
    monkeypatch.setattr(llm_clients.time, "sleep", slept.append)
    client, sdk = _gemini([_client_error(429)] * MAX_ATTEMPTS)

    with pytest.raises(genai_errors.ClientError):
        client.generate("u")
    assert sdk.models.generate_content.call_count == MAX_ATTEMPTS
    assert len(slept) == MAX_ATTEMPTS - 1


def test_gemini_gives_up_after_max_attempts(monkeypatch):
    slept = []
    monkeypatch.setattr(llm_clients.time, "sleep", slept.append)
    client, sdk = _gemini([_server_error(503)] * MAX_ATTEMPTS)

    with pytest.raises(genai_errors.ServerError):
        client.generate("u")
    assert sdk.models.generate_content.call_count == MAX_ATTEMPTS
    assert len(slept) == MAX_ATTEMPTS - 1


def test_gemini_empty_every_time_raises_empty_response_error(monkeypatch):
    monkeypatch.setattr(llm_clients.time, "sleep", lambda s: None)
    client, _ = _gemini([""] * MAX_ATTEMPTS)

    with pytest.raises(EmptyResponseError):
        client.generate("u")


# --- build_llm_client ---------------------------------------------------------


def test_build_without_gemini_key_is_openrouter_only():
    client = build_llm_client("or-key", "openrouter/free")

    assert isinstance(client, FallbackLLMClient)
    assert isinstance(client.primary, OpenRouterClient)
    assert client.primary.model == "openrouter/free"
    assert client.fallback is None


def test_build_with_gemini_key_adds_the_fallback(monkeypatch):
    monkeypatch.setattr(llm_clients.genai, "Client", MagicMock())

    client = build_llm_client(
        "or-key", "openrouter/free", gemini_api_key="g-key", gemini_model="gemini-3.8-flash"
    )

    assert isinstance(client.fallback, GeminiFallbackClient)
    assert client.fallback.model == "gemini-3.8-flash"


def test_openrouter_failure_reaches_gemini_end_to_end(monkeypatch):
    """A rejected OpenRouter request (e.g. context too long) is answered by Gemini."""
    monkeypatch.setattr(llm_clients.genai, "Client", MagicMock())
    client = build_llm_client("or-key", "openrouter/free", gemini_api_key="g-key")

    rejected = httpx.Response(
        400, json={"error": "context too long"}, request=httpx.Request("POST", "http://x")
    )
    monkeypatch.setattr(client.primary._http_client, "post", lambda *a, **k: rejected)
    client.fallback._client.models.generate_content.return_value = SimpleNamespace(
        text="gemini answer"
    )

    assert client.generate("a very long prompt") == "gemini answer"


def test_build_with_rate_limiter_charges_openrouter_retries(monkeypatch):
    """Every OpenRouter retry must go through the shared limiter (wait(0))."""
    limiter = MagicMock()
    client = build_llm_client("or-key", "openrouter/free", rate_limiter=limiter)

    retry = httpx.Response(503, request=httpx.Request("POST", "http://x"))
    ok = httpx.Response(
        200,
        json={"choices": [{"message": {"content": "answer"}}]},
        request=httpx.Request("POST", "http://x"),
    )
    responses = [retry, ok]
    monkeypatch.setattr(client.primary._http_client, "post", lambda *a, **k: responses.pop(0))
    monkeypatch.setattr(openrouter_client.time, "sleep", lambda s: None)

    assert client.generate("hi") == "answer"
    limiter.wait.assert_called_once_with(0)


def test_build_without_rate_limiter_has_no_retry_hook():
    client = build_llm_client("or-key", "openrouter/free")
    assert client.primary._before_retry is None
