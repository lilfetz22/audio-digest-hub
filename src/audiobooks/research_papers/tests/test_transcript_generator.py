"""Tests for transcript_generator.py — OpenRouterTranscriptGenerator."""

import threading

import pytest
import time
from unittest.mock import patch, MagicMock
from research_papers.transcript_generator import OpenRouterTranscriptGenerator
from research_papers.models import PaperContent


@pytest.fixture
def generator():
    # One worker keeps side_effect sequences in call order; see TestConcurrentTranscripts.
    return OpenRouterTranscriptGenerator(llm_client=MagicMock(), max_workers=1)


@pytest.fixture
def deep_dive_papers():
    return [
        PaperContent(
            url="https://arxiv.org/abs/2603.12345",
            title="Agent-Based Optimization",
            abstract="Novel agent-based approach.",
            full_text="Full paper text about agent-based optimization...",
            source="arxiv",
        ),
        PaperContent(
            url="https://huggingface.co/papers/2603.11111",
            title="Foundation Model for Code",
            abstract="A large language model for code.",
            full_text="Full paper text about code generation models...",
            source="huggingface",
        ),
    ]


class TestPromptConstruction:
    """Tests for prompt construction."""

    def test_single_paper_prompt_includes_full_text(self, generator, deep_dive_papers):
        """Each single-paper prompt should include the full text."""
        prompt = generator._build_single_paper_prompt(
            deep_dive_papers[0], "2026-03-14"
        )
        assert "Full paper text about agent-based optimization" in prompt
        assert "Agent-Based Optimization" in prompt
        assert "2026-03-14" in prompt

    def test_single_paper_prompt_includes_metadata(self, generator, deep_dive_papers):
        """Single-paper prompt should include source, URL, abstract."""
        prompt = generator._build_single_paper_prompt(
            deep_dive_papers[0], "2026-03-14"
        )
        assert "arxiv" in prompt
        assert "https://arxiv.org/abs/2603.12345" in prompt
        assert "Novel agent-based approach" in prompt


class TestPerPaperGeneration:
    """Tests for per-paper deep dive generation."""

    def test_each_paper_gets_own_llm_call(
        self, generator, deep_dive_papers
    ):
        """Each deep-dive paper should trigger its own sequential LLM call."""
        generator._llm_client.generate.return_value = "Deep dive transcript for this paper."

        result = generator.generate(deep_dive_papers, "2026-03-14")

        # Exactly one call per deep-dive paper (no Interrogator episode any more)
        assert generator._llm_client.generate.call_count == len(deep_dive_papers)
        assert "INTERROGATOR" not in result

    def test_empty_deep_dive_returns_empty_string(
        self, generator
    ):
        """With no deep-dive papers, should return an empty string without LLM calls."""
        result = generator.generate([], "2026-03-14")

        generator._llm_client.generate.assert_not_called()
        assert result == ""

    def test_output_concatenates_deep_dives(
        self, generator, deep_dive_papers
    ):
        """Final output should concatenate all deep-dive transcripts."""
        # Return a different transcript for each paper
        generator._llm_client.generate.side_effect = [
            "Deep dive on Agent-Based Optimization.",
            "Deep dive on Foundation Model for Code.",
        ]

        result = generator.generate(deep_dive_papers, "2026-03-14")

        # Both deep dive transcripts should appear
        assert "Deep dive on Agent-Based Optimization" in result
        assert "Deep dive on Foundation Model for Code" in result

    def test_one_failing_paper_is_skipped_and_markers_stay_aligned(
        self, generator, deep_dive_papers
    ):
        """A failed paper is dropped; the survivor keeps its own URL marker."""
        generator._llm_client.generate.side_effect = [
            Exception("API error"),
            "Deep dive on Foundation Model for Code.",
        ]

        result = generator.generate(deep_dive_papers, "2026-03-14")

        assert "Deep dive on Foundation Model for Code." in result
        assert deep_dive_papers[1].url in result
        assert deep_dive_papers[0].url not in result
        marker = f"<!-- WIKI_SOURCE_URL: {deep_dive_papers[1].url} -->\n"
        assert result.startswith(marker + "Deep dive on Foundation")

    def test_failed_first_paper_does_not_shift_later_markers(
        self, generator, deep_dive_papers
    ):
        """Skipping the first paper must not attach its URL to the second text."""
        generator._llm_client.generate.side_effect = [
            "Deep dive on Agent-Based Optimization.",
            Exception("boom"),
        ]
        result = generator.generate(deep_dive_papers, "2026-03-14")
        assert result == (
            f"<!-- WIKI_SOURCE_URL: {deep_dive_papers[0].url} -->\n"
            "Deep dive on Agent-Based Optimization."
        )

    def test_raises_when_every_paper_fails(self, generator, deep_dive_papers):
        """If no paper produced a transcript the caller must hear about it."""
        generator._llm_client.generate.side_effect = Exception("API error")

        with pytest.raises(RuntimeError, match="Every deep-dive"):
            generator.generate(deep_dive_papers, "2026-03-14")

    def test_failed_calls_are_recorded_by_rate_limiter(
        self, generator, deep_dive_papers
    ):
        """Usage is recorded even when the call fails."""
        generator._llm_client.generate.side_effect = [Exception("x"), "ok"]
        generator._token_usage = []
        generator.generate(deep_dive_papers, "2026-03-14")
        assert len(generator._token_usage) == 2


class TestRateLimiting:
    """Tests for rate limiting logic."""

    def test_rate_limiter_tracks_requests(self, generator):
        """Rate limiter should track request timestamps."""
        generator._request_timestamps = []
        generator._wait_for_rate_limit(estimated_tokens=100)
        assert len(generator._request_timestamps) == 1

    def test_rate_limiter_allows_requests_under_limit(self, generator):
        """Should allow requests when under the RPM limit."""
        generator._request_timestamps = [time.time()] * 10  # 10 recent requests
        generator._token_usage = []
        # Should not block — 10 < 15
        generator._wait_for_rate_limit(estimated_tokens=100)
        assert len(generator._request_timestamps) == 11

    def test_rate_limiter_prunes_old_timestamps(self, generator):
        """Should prune timestamps older than 60 seconds."""
        old_time = time.time() - 120  # 2 minutes ago
        generator._request_timestamps = [old_time] * 5
        generator._token_usage = [(old_time, 1000)] * 5
        generator._wait_for_rate_limit(estimated_tokens=100)
        # Old entries should be pruned, only the new request remains
        assert len(generator._request_timestamps) == 1
        assert len(generator._token_usage) == 0

    def test_record_usage_appends(self, generator):
        """_record_usage should append to token_usage list."""
        generator._token_usage = []
        generator._record_usage(5000)
        assert len(generator._token_usage) == 1
        assert generator._token_usage[0][1] == 5000


class TestSharedRateLimiter:
    """The generator delegates to an injectable, shareable limiter."""

    def test_uses_injected_limiter(self):
        from research_papers.rate_limiter import RateLimiter

        limiter = MagicMock(spec=RateLimiter)
        gen = OpenRouterTranscriptGenerator(llm_client=MagicMock(), rate_limiter=limiter)

        gen._wait_for_rate_limit(123)
        gen._record_usage(456)

        limiter.wait.assert_called_once_with(123)
        limiter.record.assert_called_once_with(456)


class TestOutputFormatting:
    """Tests for output formatting."""

    def test_output_is_clean_text(
        self, generator, deep_dive_papers
    ):
        """Output should be clean transcript text without JSON or code blocks."""
        generator._llm_client.generate.return_value = "A clean transcript about this paper."

        result = generator.generate(deep_dive_papers, "2026-03-14")

        assert not result.startswith("{")
        assert not result.startswith("[")
        assert "```" not in result


class TestConcurrentTranscripts:
    def test_calls_overlap_when_workers_allow(self, deep_dive_papers):
        # Both calls must be in flight together, or the barrier times out and
        # that paper is skipped.
        gate = threading.Barrier(2, timeout=5)
        llm = MagicMock()

        def respond(prompt, system_prompt):
            gate.wait()
            return "Transcript for " + prompt.split("\n", 1)[0]

        llm.generate.side_effect = respond
        g = OpenRouterTranscriptGenerator(llm_client=llm, max_workers=2)

        result = g.generate(deep_dive_papers, "2026-03-14")

        for paper in deep_dive_papers:
            assert f"<!-- WIKI_SOURCE_URL: {paper.url} -->" in result

    def test_output_keeps_input_order_and_markers_aligned(self, deep_dive_papers):
        llm = MagicMock()

        def respond(prompt, system_prompt):
            # Finish the second paper first, so completion order differs.
            if "Foundation Model for Code" in prompt:
                time.sleep(0.2)
            return "Text for " + ("A" if "Agent-Based" in prompt else "B") + "."

        llm.generate.side_effect = respond
        g = OpenRouterTranscriptGenerator(llm_client=llm, max_workers=2)

        result = g.generate(deep_dive_papers, "2026-03-14")

        first = f"<!-- WIKI_SOURCE_URL: {deep_dive_papers[0].url} -->\nText for A."
        second = f"<!-- WIKI_SOURCE_URL: {deep_dive_papers[1].url} -->\nText for B."
        assert result == first + "\n\n" + second

    def test_failure_under_concurrency_skips_only_that_paper(self, deep_dive_papers):
        llm = MagicMock()

        def respond(prompt, system_prompt):
            if "Foundation Model for Code" in prompt:
                raise Exception("API error")
            return "Survivor."

        llm.generate.side_effect = respond
        g = OpenRouterTranscriptGenerator(llm_client=llm, max_workers=2)

        result = g.generate(deep_dive_papers, "2026-03-14")

        assert result == (
            f"<!-- WIKI_SOURCE_URL: {deep_dive_papers[0].url} -->\nSurvivor."
        )
