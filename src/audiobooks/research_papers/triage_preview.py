"""Deterministic, TTS-friendly triage preview appended to the transcript.

Pure function, no LLM calls. Replaces the old LLM-generated "Interrogator" quiz
with a short recap that points the listener at the Research Triage page.
"""

from typing import Dict, List

from .models import PaperContent

PREVIEW_HEADING = "=== TODAY'S TRIAGE ==="

# Spoken labels for each focus tag, used in the tag tally.
TAG_SPOKEN_LABELS = {
    "agentic_engineering": "agentic engineering",
    "llm_vlm_evaluation": "model evaluation",
    "supply_chain_ai": "supply chain AI",
    "cv_vlm_ocr": "vision and OCR",
}

_NUMBER_WORDS = {
    0: "zero",
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
}


def _spoken_number(n: int) -> str:
    return _NUMBER_WORDS.get(n, str(n))


def _tag_tally(tag_lists: List[List[str]]) -> str:
    """Build a sentence like 'four on agentic engineering, two on evaluation'."""
    counts: Dict[str, int] = {}
    for tags in tag_lists:
        for tag in tags:
            counts[tag] = counts.get(tag, 0) + 1
    if not counts:
        return ""

    # Most common first; ties broken by FOCUS_TAGS order via label order.
    order = list(TAG_SPOKEN_LABELS)
    ranked = sorted(
        counts.items(),
        key=lambda kv: (-kv[1], order.index(kv[0]) if kv[0] in order else len(order)),
    )
    pieces = []
    for tag, n in ranked:
        label = TAG_SPOKEN_LABELS.get(tag, tag.replace("_", " "))
        noun = "paper" if n == 1 else "papers"
        pieces.append(f"{_spoken_number(n)} {noun} on {label}")
    return "Across the top papers: " + ", ".join(pieces) + "."


def build_triage_preview(
    deep_dive: List[PaperContent],
    cards: Dict[str, dict],
) -> str:
    """Build the spoken triage recap.

    Args:
        deep_dive: Narrated papers, in ranked order.
        cards: Triage cards keyed by URL (see ``TriageGenerator``).

    Returns:
        The preview text, or ``""`` when no deep-dive paper has a card.
    """
    cards = cards or {}

    carded = [p for p in deep_dive if p.url in cards]
    if not carded:
        return ""

    lines: List[str] = [PREVIEW_HEADING, ""]

    lines.append(
        "Here is your sixty second recap. "
        f"Today's digest covered {_spoken_number(len(carded))} "
        f"{'paper' if len(carded) == 1 else 'papers'} in depth."
    )
    tally = _tag_tally([cards[p.url].get("focus_tags", []) for p in carded])
    if tally:
        lines.append(tally)
    lines.append("")

    for i, paper in enumerate(carded, start=1):
        hook = (cards[paper.url].get("hook") or "").strip()
        entry = f"Number {_spoken_number(i)}. {paper.title.strip().rstrip('.')}."
        if hook:
            entry += f" {hook}"
        lines.append(entry)

    lines.append("")
    lines.append("Open Research Triage, pick one to learn, skip the rest.")
    return "\n".join(lines)
