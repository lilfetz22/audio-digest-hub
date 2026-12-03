"""Triage card and hook generator using Gemini (non-fatal, JSON output)."""

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

from .gemini_client import GeminiClientWithFallback
from .interfaces import TriageGenerator
from .models import FOCUS_TAGS, PaperContent, PaperReference
from .rate_limiter import CHARS_PER_TOKEN, GeminiRateLimiter

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"

# Max characters of paper full text sent to the card prompt.
MAX_FULL_TEXT_CHARS = 60_000
# Number of abstracts sent per hook call.
HOOK_BATCH_SIZE = 40
# Max characters of each abstract in a hook batch (keeps batches small).
MAX_HOOK_ABSTRACT_CHARS = 1_500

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


class GeminiTriageGenerator(TriageGenerator):
    """Generates triage cards (deep-dive) and one-line hooks (other papers).

    Every failure is logged and swallowed: a paper that cannot be processed is
    simply left out of the returned dict and never raises into the pipeline.
    """

    def __init__(
        self,
        api_key: str,
        model_name: str = "gemini-3.1-flash-lite-preview",
        backup_api_key: str | None = None,
        openrouter_api_key: str | None = None,
        openrouter_model: str | None = None,
        rate_limiter: GeminiRateLimiter | None = None,
    ):
        self.model_name = model_name
        self._fallback_client = GeminiClientWithFallback(
            api_key=api_key,
            model_name=model_name,
            backup_api_key=backup_api_key,
            openrouter_api_key=openrouter_api_key,
            openrouter_model=openrouter_model,
        )
        # Shared with the transcript generator so combined traffic stays under
        # the free-tier limits.
        self._rate_limiter = rate_limiter or GeminiRateLimiter()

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

        for i, paper in enumerate(deep_dive):
            try:
                prompt = self._build_card_prompt(paper)
                raw = self._call(prompt, system_prompt)
                card = self._parse_card(raw)
                if card is None:
                    logger.warning(f"Triage card invalid for {paper.url}; skipping")
                    continue
                cards[paper.url] = card
                logger.info(
                    f"Triage card {i + 1}/{len(deep_dive)} done: {paper.title}"
                )
            except Exception as e:
                logger.warning(f"Triage card failed for {paper.url}: {e}")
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

    # ------------------------------------------------------------------ hooks

    def generate_hooks(self, papers: List[PaperReference]) -> Dict[str, dict]:
        """Generate a hook and focus tags per paper, batched, keyed by URL."""
        hooks: Dict[str, dict] = {}
        if not papers:
            return hooks

        try:
            system_prompt = self._load_prompt("triage_hook_system.txt")
        except Exception as e:
            logger.warning(f"Could not load triage hook prompt: {e}")
            return hooks

        for start in range(0, len(papers), HOOK_BATCH_SIZE):
            batch = papers[start : start + HOOK_BATCH_SIZE]
            try:
                prompt = self._build_hook_prompt(batch)
                raw = self._call(prompt, system_prompt)
                hooks.update(self._parse_hooks(raw, batch))
            except Exception as e:
                logger.warning(f"Triage hook batch starting at {start} failed: {e}")
        logger.info(f"Generated hooks for {len(hooks)}/{len(papers)} papers")
        return hooks

    def _build_hook_prompt(self, batch: List[PaperReference]) -> str:
        parts = []
        for i, paper in enumerate(batch):
            abstract = (paper.abstract or "")[:MAX_HOOK_ABSTRACT_CHARS]
            parts.append(f"[{i}] Title: {paper.title}\nAbstract: {abstract}\n")
        return "\n".join(parts)

    def _parse_hooks(self, raw: str, batch: List[PaperReference]) -> Dict[str, dict]:
        try:
            data = json.loads(_strip_fences(raw))
        except (ValueError, TypeError) as e:
            logger.warning(f"Triage hooks are not valid JSON: {e}")
            return {}
        if not isinstance(data, list):
            logger.warning("Triage hooks response is not a JSON array")
            return {}

        result: Dict[str, dict] = {}
        for entry in data:
            if not isinstance(entry, dict):
                continue
            idx = entry.get("i")
            hook = entry.get("hook")
            if (
                isinstance(idx, bool)
                or not isinstance(idx, int)
                or not 0 <= idx < len(batch)
                or not isinstance(hook, str)
                or not hook.strip()
            ):
                continue
            result[batch[idx].url] = {
                "hook": hook.strip(),
                "focus_tags": _clean_tags(entry.get("focus_tags")),
            }
        return result

    # ----------------------------------------------------------------- shared

    def _load_prompt(self, filename: str) -> str:
        return (PROMPTS_DIR / filename).read_text(encoding="utf-8")

    def _call(self, prompt: str, system_prompt: str) -> str:
        """Rate-limited LLM call; records estimated token usage."""
        estimated_input = (len(system_prompt) + len(prompt)) // CHARS_PER_TOKEN
        self._rate_limiter.wait(estimated_input)
        result = ""
        try:
            result = self._fallback_client.generate(prompt, system_prompt) or ""
            return result
        finally:
            # Record usage even when the call fails: the fallback chain may have
            # sent several requests before giving up.
            self._rate_limiter.record(estimated_input + len(result) // CHARS_PER_TOKEN)
