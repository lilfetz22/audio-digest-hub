"""Transcript generator using OpenRouter (sequential calls with rate limiting)."""

import logging
from itertools import zip_longest
from pathlib import Path
from typing import List

from .interfaces import LLMClient, TranscriptGenerator
from .models import PaperContent
from .rate_limiter import CHARS_PER_TOKEN, RateLimiter

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"


class OpenRouterTranscriptGenerator(TranscriptGenerator):
    """Generates podcast transcripts through OpenRouter.

    Each deep-dive paper is sent individually via sequential API calls with
    rate limiting to stay within OpenRouter's free-model limits.
    """

    def __init__(
        self,
        llm_client: LLMClient,
        rate_limiter: RateLimiter | None = None,
    ):
        self._llm_client = llm_client
        # Share one limiter with other LLM callers (e.g. the triage generator)
        # so their combined traffic respects the free-model limits.
        self._rate_limiter = rate_limiter or RateLimiter()

    @property
    def _request_timestamps(self) -> List[float]:
        return self._rate_limiter._request_timestamps

    @_request_timestamps.setter
    def _request_timestamps(self, value: List[float]) -> None:
        self._rate_limiter._request_timestamps = value

    @property
    def _token_usage(self) -> List[tuple]:
        return self._rate_limiter._token_usage

    @_token_usage.setter
    def _token_usage(self, value: List[tuple]) -> None:
        self._rate_limiter._token_usage = value

    def generate(
        self,
        deep_dive_papers: List[PaperContent],
        date_str: str,
    ) -> str:
        """Generate a podcast transcript from deep-dive paper content.

        Each deep-dive paper gets its own sequential LLM call with rate
        limiting to stay within the free tier.

        Args:
            deep_dive_papers: Papers with full text for detailed narration.
            date_str: Date string for the digest.

        Returns:
            Complete transcript text.
        """
        system_prompt = self._load_system_prompt()

        deep_dive_transcripts: List[str] = []
        if deep_dive_papers:
            for i, paper in enumerate(deep_dive_papers):
                prompt = self._build_single_paper_prompt(paper, date_str)
                estimated_input_tokens = (
                    len(system_prompt) + len(prompt)
                ) // CHARS_PER_TOKEN

                self._wait_for_rate_limit(estimated_input_tokens)

                logger.info(
                    f"Generating transcript for paper {i + 1}/{len(deep_dive_papers)}: "
                    f"{paper.title}"
                )
                transcript = self._llm_client.generate(prompt, system_prompt)
                deep_dive_transcripts.append(transcript)

                # Log estimated token usage for the response as well
                estimated_output_tokens = len(transcript) // CHARS_PER_TOKEN
                total_tokens = estimated_input_tokens + estimated_output_tokens
                self._record_usage(total_tokens)

                logger.info(
                    f"Paper {i + 1}/{len(deep_dive_papers)} done "
                    f"(~{total_tokens:,} tokens estimated)"
                )

        # Prepend a machine-readable URL marker to each section so the wiki
        # ingestion engine can associate the original paper URL with the
        # concepts it extracts — without relying on the LLM to re-find URLs.
        annotated_parts = []
        for paper, transcript in zip_longest(
            deep_dive_papers, deep_dive_transcripts, fillvalue=None
        ):
            if paper is None or transcript is None:
                raise ValueError(
                    "Expected equal counts of deep dive papers and transcripts"
                )
            marker = f"<!-- WIKI_SOURCE_URL: {paper.url} -->"
            annotated_parts.append(f"{marker}\n{transcript.strip()}")
        return "\n\n".join(annotated_parts)

    def _load_system_prompt(self) -> str:
        """Load the narrator system prompt."""
        prompt_path = PROMPTS_DIR / "narrator_system.txt"
        return prompt_path.read_text(encoding="utf-8")

    def _build_single_paper_prompt(self, paper: PaperContent, date_str: str) -> str:
        """Build a user prompt for a deep dive into a single paper."""
        sections = [
            f"Generate a deep-dive research digest segment for {date_str}.\n",
            f"--- Paper: {paper.title} ---",
            f"Source: {paper.source}",
            f"URL: {paper.url}",
            f"Abstract: {paper.abstract}",
            f"Full Text:\n{paper.full_text}\n",
        ]
        return "\n".join(sections)

    def _wait_for_rate_limit(self, estimated_tokens: int) -> None:
        """Block until sending another request would stay within the rate limits."""
        self._rate_limiter.wait(estimated_tokens)

    def _record_usage(self, token_count: int) -> None:
        """Record token usage for rate limiting."""
        self._rate_limiter.record(token_count)
