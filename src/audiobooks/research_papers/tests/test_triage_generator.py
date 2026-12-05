"""Tests for triage_generator.py — OpenRouterTriageGenerator. No real API calls."""

import json
from unittest.mock import MagicMock

import pytest

from research_papers.models import FOCUS_TAGS, PaperContent, PaperReference
from research_papers.rate_limiter import RateLimiter
from research_papers.triage_generator import HOOK_BATCH_SIZE, OpenRouterTriageGenerator


def _card(**overrides):
    card = {
        "hook": "Agents get a retry budget.",
        "focus_tags": ["agentic_engineering"],
        "problem": "Agents loop forever.",
        "mechanism": "A budgeted planner.",
        "tradeoffs": {
            "latency_cost": "2x tokens.",
            "failure_modes": "Fails on long tasks.",
            "data_requirements": "None.",
        },
        "so_what": "Add budgets to our agents.",
        "exec_takeaway": "Cheaper, safer agents.",
        "hype_check": "Useful, modest benchmarks.",
    }
    card.update(overrides)
    return card


def _paper(i=0):
    return PaperContent(
        url=f"https://arxiv.org/abs/2603.{i:05d}",
        title=f"Paper {i}",
        abstract=f"Abstract {i}",
        full_text="x" * 100,
        source="arxiv",
    )


def _ref(i):
    return PaperReference(
        url=f"https://arxiv.org/abs/2604.{i:05d}",
        title=f"Ref {i}",
        abstract=f"Ref abstract {i}",
        source="arxiv",
    )


@pytest.fixture
def limiter():
    return MagicMock(spec=RateLimiter)


@pytest.fixture
def gen(limiter):
    return OpenRouterTriageGenerator(llm_client=MagicMock(), rate_limiter=limiter)


class TestGenerateCards:
    def test_valid_json(self, gen):
        gen._llm_client.generate.return_value = json.dumps(_card())
        paper = _paper()

        cards = gen.generate_cards([paper])

        assert set(cards) == {paper.url}
        assert cards[paper.url]["tradeoffs"]["latency_cost"] == "2x tokens."
        assert cards[paper.url]["focus_tags"] == ["agentic_engineering"]

    def test_fenced_json(self, gen):
        gen._llm_client.generate.return_value = (
            "```json\n" + json.dumps(_card()) + "\n```"
        )
        paper = _paper()
        assert paper.url in gen.generate_cards([paper])

    def test_malformed_json_skips_paper_only(self, gen):
        good, bad = _paper(1), _paper(2)
        gen._llm_client.generate.side_effect = [
            "this is not json {",
            json.dumps(_card()),
        ]

        cards = gen.generate_cards([bad, good])

        assert set(cards) == {good.url}

    def test_unknown_tags_dropped(self, gen):
        gen._llm_client.generate.return_value = json.dumps(
            _card(focus_tags=["agentic_engineering", "made_up", "cv_vlm_ocr", "supply_chain_ai"])
        )
        paper = _paper()

        tags = gen.generate_cards([paper])[paper.url]["focus_tags"]

        assert "made_up" not in tags
        assert all(t in FOCUS_TAGS for t in tags)
        assert len(tags) <= 2

    def test_missing_required_key_skips_paper(self, gen):
        data = _card()
        del data["so_what"]
        gen._llm_client.generate.return_value = json.dumps(data)
        assert gen.generate_cards([_paper()]) == {}

    def test_missing_tradeoff_key_skips_paper(self, gen):
        data = _card()
        del data["tradeoffs"]["failure_modes"]
        gen._llm_client.generate.return_value = json.dumps(data)
        assert gen.generate_cards([_paper()]) == {}

    def test_llm_exception_is_swallowed(self, gen):
        gen._llm_client.generate.side_effect = RuntimeError("boom")
        assert gen.generate_cards([_paper()]) == {}

    def test_full_text_truncated(self, gen):
        gen._llm_client.generate.return_value = json.dumps(_card())
        paper = _paper()
        paper.full_text = "y" * 200_000

        gen.generate_cards([paper])

        prompt = gen._llm_client.generate.call_args[0][0]
        assert len(prompt) < 70_000

    def test_empty_input_makes_no_calls(self, gen):
        assert gen.generate_cards([]) == {}
        gen._llm_client.generate.assert_not_called()

    def test_shared_limiter_invoked_per_call(self, gen, limiter):
        gen._llm_client.generate.return_value = json.dumps(_card())

        gen.generate_cards([_paper(1), _paper(2)])

        assert limiter.wait.call_count == 2
        assert limiter.record.call_count == 2

    def test_failed_call_still_records_usage(self, gen, limiter):
        gen._llm_client.generate.side_effect = RuntimeError("boom")

        assert gen.generate_cards([_paper()]) == {}

        # The request was sent (possibly several times inside the fallback
        # chain), so its input tokens must still count against the limiter.
        limiter.wait.assert_called_once()
        limiter.record.assert_called_once()
        assert limiter.record.call_args[0][0] > 0


class TestGenerateHooks:
    def test_valid_json_maps_by_url(self, gen):
        refs = [_ref(0), _ref(1)]
        gen._llm_client.generate.return_value = json.dumps(
            [
                {"i": 0, "hook": "First.", "focus_tags": ["cv_vlm_ocr"]},
                {"i": 1, "hook": "Second.", "focus_tags": []},
            ]
        )

        hooks = gen.generate_hooks(refs)

        assert hooks[refs[0].url] == {"hook": "First.", "focus_tags": ["cv_vlm_ocr"]}
        assert hooks[refs[1].url] == {"hook": "Second.", "focus_tags": []}

    def test_fenced_json(self, gen):
        refs = [_ref(0)]
        gen._llm_client.generate.return_value = (
            "```\n" + json.dumps([{"i": 0, "hook": "H.", "focus_tags": []}]) + "\n```"
        )
        assert refs[0].url in gen.generate_hooks(refs)

    def test_unknown_tags_and_bad_entries_dropped(self, gen):
        refs = [_ref(0), _ref(1)]
        gen._llm_client.generate.return_value = json.dumps(
            [
                {"i": 0, "hook": "OK.", "focus_tags": ["nope", "supply_chain_ai"]},
                {"i": 99, "hook": "Out of range.", "focus_tags": []},
                {"i": 1, "focus_tags": []},  # no hook
                "garbage",
            ]
        )

        hooks = gen.generate_hooks(refs)

        assert hooks == {refs[0].url: {"hook": "OK.", "focus_tags": ["supply_chain_ai"]}}

    def test_malformed_json_is_non_fatal(self, gen):
        gen._llm_client.generate.return_value = "not json"
        assert gen.generate_hooks([_ref(0)]) == {}

    def test_batches_over_40(self, gen, limiter):
        refs = [_ref(i) for i in range(HOOK_BATCH_SIZE * 2 + 5)]

        def respond(prompt, system_prompt):
            n = prompt.count("] Title:")
            return json.dumps(
                [{"i": i, "hook": f"h{i}", "focus_tags": []} for i in range(n)]
            )

        gen._llm_client.generate.side_effect = respond

        hooks = gen.generate_hooks(refs)

        assert gen._llm_client.generate.call_count == 3
        assert len(hooks) == len(refs)
        assert limiter.wait.call_count == 3

    def test_failed_batch_does_not_lose_other_batches(self, gen):
        refs = [_ref(i) for i in range(HOOK_BATCH_SIZE + 2)]
        gen._llm_client.generate.side_effect = [
            RuntimeError("batch 1 down"),
            json.dumps([{"i": 0, "hook": "h", "focus_tags": []}]),
        ]

        hooks = gen.generate_hooks(refs)

        assert list(hooks) == [refs[HOOK_BATCH_SIZE].url]

    def test_empty_input_makes_no_calls(self, gen):
        assert gen.generate_hooks([]) == {}
        gen._llm_client.generate.assert_not_called()

    def test_hook_progress_is_logged(self, gen, caplog):
        gen._llm_client.generate.return_value = json.dumps(
            [{"i": 0, "hook": "hooked", "focus_tags": []}]
        )

        ref = _ref(0)
        with caplog.at_level("INFO"):
            hooks = gen.generate_hooks([ref])

        assert hooks == {ref.url: {"hook": "hooked", "focus_tags": []}}
        assert "Triage hooks 1-1 of 1: requesting" in caplog.text
        assert "Triage hooks 1-1 of 1: done (1 parsed)" in caplog.text


def test_creates_own_limiter_when_none_given():
    g = OpenRouterTriageGenerator(llm_client=MagicMock())
    assert isinstance(g._rate_limiter, RateLimiter)
