"""Triage card generator using OpenRouter (non-fatal, JSON output)."""

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

from .concurrency import DEFAULT_LLM_CONCURRENCY, run_concurrently
from .interfaces import LLMClient, TriageGenerator
from .models import FOCUS_TAGS, PaperContent
from .rate_limiter import CHARS_PER_TOKEN, RateLimiter

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"

# Max characters of paper full text sent to the card prompt.
MAX_FULL_TEXT_CHARS = 60_000

CARD_STRING_KEYS = (
    "hook",
    "problem",
    "mechanism",
    "so_what",
    "exec_takeaway",
    "hype_check",
)
TRADEOFF_KEYS = ("latency_cost", "failure_modes", "data_requirements")


def _strip_fences(text: str) -> str:
    """Strip a surrounding markdown code fence (``` or ```json) if present."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.strip()
        if text.endswith("```"):
            text = text[:-3]
    return text.strip()


def _clean_tags(raw) -> List[str]:
    """Keep only known focus tags (deduplicated, order preserved, max 2)."""
    if not isinstance(raw, list):
        return []
    tags: List[str] = []
    for tag in raw:
        if isinstance(tag, str) and tag in FOCUS_TAGS and tag not in tags:
            tags.append(tag)
    return tags[:2]


class OpenRouterTriageGenerator(TriageGenerator):
    """Generates a triage card (with hook and focus tags) per deep-dive paper.

    Every failure is logged and swallowed: a paper that cannot be processed is
    simply left out of the returned dict and never raises into the pipeline.
    """

    def __init__(
        self,
        llm_client: LLMClient,
        rate_limiter: RateLimiter | None = None,
        max_workers: int = DEFAULT_LLM_CONCURRENCY,
    ):
        self._llm_client = llm_client
        # Shared with the transcript generator so combined traffic stays under
        # the free-model limits.
        self._rate_limiter = rate_limiter or RateLimiter()
        self._max_workers = max_workers

    # ------------------------------------------------------------------ cards

    def generate_cards(self, deep_dive: List[PaperContent]) -> Dict[str, dict]:
        """Generate one triage card per deep-dive paper, keyed by URL."""
        cards: Dict[str, dict] = {}
        if not deep_dive:
            return cards

        try:
            system_prompt = self._load_prompt("triage_card_system.txt")
        except Exception as e:
            logger.warning(f"Could not load triage card prompt: {e}")
            return cards

        total = len(deep_dive)

        def build(item: tuple[int, PaperContent]) -> tuple[str, dict] | None:
            i, paper = item
            try:
                prompt = self._build_card_prompt(paper)
                raw = self._call(prompt, system_prompt)
                card = self._parse_card(raw)
                if card is None:
                    logger.warning(f"Triage card invalid for {paper.url}; skipping")
                    return None
                logger.info(f"Triage card {i + 1}/{total} done: {paper.title}")
                return paper.url, card
            except Exception as e:
                logger.warning(f"Triage card failed for {paper.url}: {e}")
                return None

        for result in run_concurrently(
            build, list(enumerate(deep_dive)), self._max_workers
        ):
            if result is not None:
                url, card = result
                cards[url] = card
        return cards

    def _build_card_prompt(self, paper: PaperContent) -> str:
        full_text = (paper.full_text or "")[:MAX_FULL_TEXT_CHARS]
        return "\n".join(
            [
                f"Title: {paper.title}",
                f"Source: {paper.source}",
                f"Abstract: {paper.abstract}",
                f"Full Text:\n{full_text}\n",
            ]
        )

    def _parse_card(self, raw: str) -> Optional[dict]:
        """Parse and validate a card; return None if it is unusable."""
        try:
            data = json.loads(_strip_fences(raw))
        except (ValueError, TypeError) as e:
            logger.warning(f"Triage card is not valid JSON: {e}")
            return None
        if not isinstance(data, dict):
            logger.warning("Triage card is not a JSON object")
            return None

        card: dict = {}
        for key in CARD_STRING_KEYS:
            value = data.get(key)
            if not isinstance(value, str) or not value.strip():
                logger.warning(f"Triage card missing or empty '{key}'")
                return None
            card[key] = value.strip()

        tradeoffs = data.get("tradeoffs")
        if not isinstance(tradeoffs, dict):
            logger.warning("Triage card missing 'tradeoffs'")
            return None
        card["tradeoffs"] = {}
        for key in TRADEOFF_KEYS:
            value = tradeoffs.get(key)
            if not isinstance(value, str) or not value.strip():
                logger.warning(f"Triage card missing tradeoffs.{key}")
                return None
            card["tradeoffs"][key] = value.strip()

        card["focus_tags"] = _clean_tags(data.get("focus_tags"))
        return card

    # ----------------------------------------------------------------- shared

    def _load_prompt(self, filename: str) -> str:
        return (PROMPTS_DIR / filename).read_text(encoding="utf-8")

    def _call(self, prompt: str, system_prompt: str) -> str:
        """Rate-limited LLM call; records estimated token usage."""
        estimated_input = (len(system_prompt) + len(prompt)) // CHARS_PER_TOKEN
        self._rate_limiter.wait(estimated_input)
        result = ""
        try:
            result = self._llm_client.generate(prompt, system_prompt) or ""
            return result
        finally:
            # Record usage even when the call fails: the fallback chain may have
            # sent several requests before giving up.
            self._rate_limiter.record(estimated_input + len(result) // CHARS_PER_TOKEN)
