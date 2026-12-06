"""Transcript generator using OpenRouter (sequential calls with rate limiting)."""

import logging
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
            Complete transcript text. Papers whose LLM call failed are skipped.

        Raises:
            RuntimeError: if there were papers and every one of them failed.
        """
        system_prompt = self._load_system_prompt()

        # Keep each paper with its own transcript so a skipped paper can never
        # shift the WIKI_SOURCE_URL markers onto the wrong section.
        pairs: List[tuple[PaperContent, str]] = []
        skipped: List[PaperContent] = []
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
            transcript = ""
            try:
                transcript = self._llm_client.generate(prompt, system_prompt)
            except Exception as e:
                # One bad paper must not discard the rest of the day's digest.
                logger.error(
                    f"Paper {i + 1}/{len(deep_dive_papers)} failed, skipping "
                    f"({paper.url}): {e}"
                )
                skipped.append(paper)
                continue
            finally:
                # Record usage even for failed calls: they may have sent requests.
                estimated_output_tokens = len(transcript) // CHARS_PER_TOKEN
                self._record_usage(estimated_input_tokens + estimated_output_tokens)

            pairs.append((paper, transcript))
            logger.info(
                f"Paper {i + 1}/{len(deep_dive_papers)} done "
                f"(~{estimated_input_tokens + estimated_output_tokens:,} "
                f"tokens estimated)"
            )

        if deep_dive_papers and not pairs:
            raise RuntimeError(
                f"Every deep-dive transcript call failed ({len(skipped)} papers)"
            )
        if skipped:
            logger.warning(
                f"Skipped {len(skipped)}/{len(deep_dive_papers)} papers: "
                + ", ".join(p.url for p in skipped)
            )

        # Prepend a machine-readable URL marker to each section so the wiki
        # ingestion engine can associate the original paper URL with the
        # concepts it extracts — without relying on the LLM to re-find URLs.
        return "\n\n".join(
            f"<!-- WIKI_SOURCE_URL: {paper.url} -->\n{transcript.strip()}"
            for paper, transcript in pairs
        )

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
