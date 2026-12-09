"""Tests for triage_generator.py — OpenRouterTriageGenerator. No real API calls."""

import json
import threading
from unittest.mock import MagicMock

import pytest

from research_papers.models import FOCUS_TAGS, PaperContent, PaperReference
from research_papers.rate_limiter import RateLimiter
from research_papers.triage_generator import OpenRouterTriageGenerator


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



@pytest.fixture
def limiter():
    return MagicMock(spec=RateLimiter)


@pytest.fixture
def gen(limiter):
    # One worker keeps side_effect sequences in call order; concurrency has its own tests.
    return OpenRouterTriageGenerator(llm_client=MagicMock(), rate_limiter=limiter, max_workers=1)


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


def test_creates_own_limiter_when_none_given():
    g = OpenRouterTriageGenerator(llm_client=MagicMock())
    assert isinstance(g._rate_limiter, RateLimiter)


class TestConcurrentCards:
    def test_calls_overlap_when_workers_allow(self, limiter):
        # A barrier only opens when both calls are in flight at once. Run
        # serially, the first call would time out and its card would be lost.
        gate = threading.Barrier(2, timeout=5)
        llm = MagicMock()

        def respond(prompt, system_prompt):
            gate.wait()
            return json.dumps(_card())

        llm.generate.side_effect = respond
        g = OpenRouterTriageGenerator(llm_client=llm, rate_limiter=limiter, max_workers=2)
        papers = [_paper(1), _paper(2)]

        cards = g.generate_cards(papers)

        assert set(cards) == {p.url for p in papers}

    def test_each_card_keeps_its_own_paper_url(self, limiter):
        llm = MagicMock()

        def respond(prompt, system_prompt):
            # Echo the paper's title back in the hook so pairing can be checked.
            title = prompt.split("\n", 1)[0].removeprefix("Title: ")
            return json.dumps(_card(hook=f"hook for {title}"))

        llm.generate.side_effect = respond
        g = OpenRouterTriageGenerator(llm_client=llm, rate_limiter=limiter, max_workers=4)
        papers = [_paper(i) for i in range(8)]

        cards = g.generate_cards(papers)

        for p in papers:
            assert cards[p.url]["hook"] == f"hook for {p.title}"
