"""Tests for openrouter_client: Retry-After parsing, retries and payload."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

from unittest.mock import MagicMock

import httpx
import pytest

from research_papers import openrouter_client
from research_papers.openrouter_client import (
    MAX_ATTEMPTS,
    EmptyResponseError,
    OpenRouterClient,
    _parse_retry_after,
)


def test_delta_seconds():
    assert _parse_retry_after("12") == 12.0


def test_delta_seconds_zero():
    assert _parse_retry_after("0") == 0.0


def test_negative_delta_seconds_clamped_to_zero():
    assert _parse_retry_after("-1") == 0.0
    assert _parse_retry_after("-30") == 0.0


def test_http_date_in_future():
    future = datetime.now(timezone.utc) + timedelta(seconds=30)
    seconds = _parse_retry_after(format_datetime(future, usegmt=True))
    assert 25 <= seconds <= 30


def test_http_date_in_past_clamped_to_zero():
    past = datetime.now(timezone.utc) - timedelta(seconds=30)
    assert _parse_retry_after(format_datetime(past, usegmt=True)) == 0.0


def test_empty_value_returns_none():
    assert _parse_retry_after("") is None


def test_whitespace_value_returns_none():
    assert _parse_retry_after("   ") is None


def test_unparseable_value_returns_none():
    assert _parse_retry_after("not-a-valid-value") is None


class _FakeResponse:
    def __init__(self, status_code, headers=None, text=None, body=None, error_text=""):
        self.status_code = status_code
        self.headers = headers or {}
        self._text = text
        self._body = body
        self.text = error_text  # raw HTTP body, as httpx.Response.text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=None, response=self
            )

    def json(self):
        if self._body is not None:
            return self._body
        return {"choices": [{"message": {"content": self._text}}]}


def _empty():
    return _FakeResponse(200, body={"choices": []})


@pytest.fixture
def slept(monkeypatch):
    calls = []
    monkeypatch.setattr(openrouter_client.time, "sleep", calls.append)
    # Pin jitter to its lower bound so delays are deterministic.
    monkeypatch.setattr(openrouter_client.random, "uniform", lambda a, b: a)
    return calls


def _client_with(monkeypatch, outcomes):
    """Client whose post() yields each outcome in turn (raising exceptions)."""
    client = OpenRouterClient(api_key="k", model="m")
    queue = list(outcomes)
    calls = []

    def fake_post(*args, **kwargs):
        calls.append((args, kwargs))
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(client._http_client, "post", fake_post)
    client.post_calls = calls
    return client


@pytest.mark.parametrize(
    "header,expected",
    [("30", 30.0), ("999", 60.0), ("-1", 0.0), ("junk", 2.5)],
)
def test_openrouter_retry_after_drives_sleep(monkeypatch, slept, header, expected):
    """The header must reach time.sleep() clamped into [0, max_delay]."""
    client = _client_with(
        monkeypatch,
        [_FakeResponse(429, {"Retry-After": header}), _FakeResponse(200, {}, text="ok")],
    )
    assert client.generate("hi") == "ok"
    assert slept == [expected]


def test_503_then_success_sleeps_once(monkeypatch, slept):
    client = _client_with(
        monkeypatch, [_FakeResponse(503), _FakeResponse(200, text="fine")]
    )
    assert client.generate("hi") == "fine"
    assert len(slept) == 1


def test_read_timeout_is_retried(monkeypatch, slept):
    client = _client_with(
        monkeypatch,
        [httpx.ReadTimeout("slow"), _FakeResponse(200, text="fine")],
    )
    assert client.generate("hi") == "fine"
    assert len(slept) == 1


@pytest.mark.parametrize(
    "error",
    [httpx.WriteError("w"), httpx.ProxyError("p"), httpx.LocalProtocolError("l")],
)
def test_other_transport_errors_are_retried(monkeypatch, slept, error):
    client = _client_with(monkeypatch, [error, _FakeResponse(200, text="fine")])
    assert client.generate("hi") == "fine"
    assert len(slept) == 1


def test_empty_choices_then_success_is_retried(monkeypatch, slept):
    client = _client_with(monkeypatch, [_empty(), _FakeResponse(200, text="fine")])
    assert client.generate("hi") == "fine"
    assert len(slept) == 1


def test_empty_content_is_retried(monkeypatch, slept):
    empty_content = _FakeResponse(
        200, body={"choices": [{"message": {"content": ""}}]}
    )
    client = _client_with(monkeypatch, [empty_content, _FakeResponse(200, text="x")])
    assert client.generate("hi") == "x"


@pytest.mark.parametrize(
    "bad_choice",
    [
        {"message": None},
        {"message": {"content": None}},
        {"message": {"content": "   "}},
        {"finish_reason": "error", "message": {"content": "partial text"}},
        {"error": {"message": "provider died"}, "message": {"content": "x"}},
    ],
)
def test_unusable_choice_is_retried_then_succeeds(monkeypatch, slept, bad_choice):
    bad = _FakeResponse(200, body={"choices": [bad_choice]})
    client = _client_with(monkeypatch, [bad, _FakeResponse(200, text="fine")])
    assert client.generate("hi") == "fine"
    assert len(slept) == 1


def test_message_null_every_attempt_raises_empty_response_error(monkeypatch, slept):
    bad = _FakeResponse(200, body={"choices": [{"message": None}]})
    client = _client_with(monkeypatch, [bad for _ in range(MAX_ATTEMPTS)])
    with pytest.raises(EmptyResponseError):
        client.generate("hi")


def test_finish_reason_length_returns_stripped_text_and_warns(
    monkeypatch, slept, caplog
):
    body = {
        "choices": [
            {"finish_reason": "length", "message": {"content": "  cut off  "}}
        ]
    }
    client = _client_with(monkeypatch, [_FakeResponse(200, body=body)])
    with caplog.at_level("WARNING"):
        assert client.generate("hi") == "cut off"
    assert "truncated" in caplog.text


def test_empty_every_attempt_raises_empty_response_error(monkeypatch, slept):
    client = _client_with(monkeypatch, [_empty() for _ in range(MAX_ATTEMPTS)])
    with pytest.raises(EmptyResponseError):
        client.generate("hi")
    assert len(client.post_calls) == MAX_ATTEMPTS
    assert len(slept) == MAX_ATTEMPTS - 1


def test_400_raises_immediately_without_sleep(monkeypatch, slept):
    client = _client_with(monkeypatch, [_FakeResponse(400)])
    with pytest.raises(httpx.HTTPStatusError):
        client.generate("hi")
    assert slept == []
    assert len(client.post_calls) == 1


def test_non_retryable_4xx_body_is_logged_truncated(monkeypatch, slept, caplog):
    long_body = "context length exceeded " + "x" * 1000
    client = _client_with(monkeypatch, [_FakeResponse(400, error_text=long_body)])
    with caplog.at_level("WARNING"):
        with pytest.raises(httpx.HTTPStatusError):
            client.generate("hi")
    assert "returned 400: context length exceeded" in caplog.text
    assert long_body[:300] in caplog.text
    assert long_body[:301] not in caplog.text
    assert "Bearer" not in caplog.text


def test_429_every_attempt_raises_after_max_attempts(monkeypatch, slept):
    client = _client_with(monkeypatch, [_FakeResponse(429) for _ in range(MAX_ATTEMPTS)])
    with pytest.raises(httpx.HTTPStatusError):
        client.generate("hi")
    assert len(client.post_calls) == MAX_ATTEMPTS
    assert len(slept) == MAX_ATTEMPTS - 1


@pytest.mark.parametrize("kwargs", [
    {"api_key": "", "model": "m"},
    {"api_key": "k", "model": ""},
])
def test_constructor_requires_key_and_model(kwargs):
    with pytest.raises(ValueError):
        OpenRouterClient(**kwargs)


def test_payload_and_headers(monkeypatch, slept):
    client = _client_with(monkeypatch, [_FakeResponse(200, text="ok")])
    client.generate("user text", system_prompt="sys text")
    _, kwargs = client.post_calls[0]
    payload = kwargs["json"]
    assert payload["model"] == "m"
    assert "temperature" in payload
    assert payload["messages"] == [
        {"role": "system", "content": "sys text"},
        {"role": "user", "content": "user text"},
    ]
    assert "response_format" not in payload
    assert kwargs["headers"]["Authorization"] == "Bearer k"


def test_payload_without_system_and_with_response_format(monkeypatch, slept):
    client = _client_with(monkeypatch, [_FakeResponse(200, text="ok")])
    fmt = {"type": "json_object"}
    client.generate("user text", response_format=fmt)
    payload = client.post_calls[0][1]["json"]
    assert payload["messages"] == [{"role": "user", "content": "user text"}]
    assert payload["response_format"] == fmt


# --- before_retry: shared-limiter accounting ---------------------------------


def _client_with_hook(monkeypatch, outcomes, before_retry):
    client = OpenRouterClient(api_key="k", model="m", before_retry=before_retry)
    queue = list(outcomes)

    def fake_post(*args, **kwargs):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(client._http_client, "post", fake_post)
    return client


def test_before_retry_not_called_when_first_attempt_succeeds(monkeypatch, slept):
    hook = MagicMock()
    client = _client_with_hook(
        monkeypatch, [_FakeResponse(200, {}, text="ok")], hook
    )
    assert client.generate("hi") == "ok"
    hook.assert_not_called()


def test_before_retry_called_once_per_retry_not_for_first_attempt(monkeypatch, slept):
    hook = MagicMock()
    client = _client_with_hook(
        monkeypatch,
        [_FakeResponse(503), _FakeResponse(429), _FakeResponse(200, {}, text="ok")],
        hook,
    )
    assert client.generate("hi") == "ok"
    assert hook.call_count == 2


def test_before_retry_runs_before_the_retried_request(monkeypatch, slept):
    order = []
    client = _client_with_hook(
        monkeypatch,
        [_FakeResponse(503), _FakeResponse(200, {}, text="ok")],
        lambda: order.append("hook"),
    )
    original = client._http_client.post

    def recording_post(*args, **kwargs):
        order.append("request")
        return original(*args, **kwargs)

    monkeypatch.setattr(client._http_client, "post", recording_post)
    client.generate("hi")
    assert order == ["request", "hook", "request"]


def test_before_retry_counts_every_attempt_when_all_fail(monkeypatch, slept):
    hook = MagicMock()
    client = _client_with_hook(
        monkeypatch, [_FakeResponse(429)] * MAX_ATTEMPTS, hook
    )
    with pytest.raises(httpx.HTTPStatusError):
        client.generate("hi")
    assert hook.call_count == MAX_ATTEMPTS - 1


def test_before_retry_is_optional(monkeypatch, slept):
    client = _client_with_hook(
        monkeypatch, [_FakeResponse(503), _FakeResponse(200, {}, text="ok")], None
    )
    assert client.generate("hi") == "ok"
