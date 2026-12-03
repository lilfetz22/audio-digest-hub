"""Deterministic, TTS-friendly triage preview appended to the transcript.

Pure function, no LLM calls. Replaces the old LLM-generated "Interrogator" quiz
with a short recap that points the listener at the Research Triage page.
"""

from typing import Dict, List, Optional

from .models import PaperContent, PaperReference

PREVIEW_HEADING = "=== TODAY'S TRIAGE ==="
MAX_OTHER_PAPERS = 3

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
    summary_refs: List[PaperReference],
    hooks: Dict[str, dict],
    scores: Optional[Dict[str, float]] = None,
) -> str:
    """Build the spoken triage recap.

    Args:
        deep_dive: Narrated papers, in ranked order.
        cards: Triage cards keyed by URL (see ``TriageGenerator``).
        summary_refs: Papers that were not narrated.
        hooks: Hook entries keyed by URL, each ``{"hook", "focus_tags"}``.
        scores: Optional URL -> score map used to rank the "also worth a
            glance" papers.

    Returns:
        The preview text, or ``""`` when no deep-dive paper has a card.
    """
    cards = cards or {}
    hooks = hooks or {}
    scores = scores or {}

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

    # Highest-scoring non-narrated papers that carry at least one focus tag.
    others = [
        ref
        for ref in summary_refs
        if hooks.get(ref.url, {}).get("hook") and hooks[ref.url].get("focus_tags")
    ]
    others.sort(key=lambda ref: scores.get(ref.url, 0.0), reverse=True)
    others = others[:MAX_OTHER_PAPERS]
    if others:
        lines.append("")
        lines.append("Also worth a glance, not narrated today.")
        for ref in others:
            lines.append(
                f"{ref.title.strip().rstrip('.')}. {hooks[ref.url]['hook'].strip()}"
            )

    lines.append("")
    lines.append("Open Research Triage, pick one to learn, skip the rest.")
    return "\n".join(lines)
