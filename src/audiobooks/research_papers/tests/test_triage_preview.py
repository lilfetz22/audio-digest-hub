"""Tests for triage_preview.py — build_triage_preview (pure function)."""

from research_papers.models import PaperContent, PaperReference
from research_papers.triage_preview import build_triage_preview


def _dd(i):
    return PaperContent(
        url=f"https://arxiv.org/abs/dd{i}",
        title=f"Deep Paper {i}",
        abstract="a",
        full_text="t",
        source="arxiv",
    )


def _ref(i):
    return PaperReference(
        url=f"https://arxiv.org/abs/ref{i}",
        title=f"Other Paper {i}",
        abstract="a",
        source="arxiv",
    )


def _card(tags, hook="A hook."):
    return {"hook": hook, "focus_tags": tags}


class TestEmpty:
    def test_no_cards_returns_empty_string(self):
        assert build_triage_preview([_dd(0)], {}, [_ref(0)], {}, {}) == ""

    def test_no_deep_dive_returns_empty_string(self):
        assert build_triage_preview([], {}, [], {}, {}) == ""

    def test_only_cards_for_other_papers_returns_empty_string(self):
        cards = {"https://arxiv.org/abs/unrelated": _card([])}
        assert build_triage_preview([_dd(0)], cards, [], {}, {}) == ""


class TestStructure:
    def test_heading_list_and_closing(self):
        deep = [_dd(0), _dd(1)]
        cards = {
            deep[0].url: _card(["agentic_engineering"], "Hook zero."),
            deep[1].url: _card([], "Hook one."),
        }

        out = build_triage_preview(deep, cards, [], {}, {})

        assert out.startswith("=== TODAY'S TRIAGE ===")
        assert "Number one. Deep Paper 0. Hook zero." in out
        assert "Number two. Deep Paper 1. Hook one." in out
        assert out.rstrip().endswith("Open Research Triage, pick one to learn, skip the rest.")
        assert "Also worth a glance" not in out

    def test_papers_without_cards_are_not_listed(self):
        deep = [_dd(0), _dd(1)]
        cards = {deep[1].url: _card([], "Only one.")}

        out = build_triage_preview(deep, cards, [], {}, {})

        assert "Deep Paper 0" not in out
        assert "Number one. Deep Paper 1." in out

    def test_no_wiki_markers(self):
        deep = [_dd(0)]
        out = build_triage_preview(deep, {deep[0].url: _card([])}, [], {}, {})
        assert "WIKI_SOURCE_URL" not in out


class TestTagTally:
    def test_counts_and_wording(self):
        deep = [_dd(i) for i in range(6)]
        tags = [
            ["agentic_engineering"],
            ["agentic_engineering"],
            ["agentic_engineering"],
            ["agentic_engineering"],
            ["llm_vlm_evaluation"],
            ["llm_vlm_evaluation"],
        ]
        cards = {p.url: _card(t) for p, t in zip(deep, tags)}

        out = build_triage_preview(deep, cards, [], {}, {})

        assert "four papers on agentic engineering" in out
        assert "two papers on model evaluation" in out
        assert out.index("four papers") < out.index("two papers")

    def test_singular(self):
        deep = [_dd(0)]
        out = build_triage_preview(deep, {deep[0].url: _card(["cv_vlm_ocr"])}, [], {}, {})
        assert "one paper on vision and OCR" in out

    def test_no_tags_no_tally(self):
        deep = [_dd(0)]
        out = build_triage_preview(deep, {deep[0].url: _card([])}, [], {}, {})
        assert "Across the top papers" not in out


class TestOtherPapers:
    def test_top_three_tagged_by_score(self):
        deep = [_dd(0)]
        cards = {deep[0].url: _card([])}
        refs = [_ref(i) for i in range(6)]
        hooks = {
            refs[0].url: {"hook": "H0.", "focus_tags": ["agentic_engineering"]},
            refs[1].url: {"hook": "H1.", "focus_tags": ["cv_vlm_ocr"]},
            refs[2].url: {"hook": "H2.", "focus_tags": ["supply_chain_ai"]},
            refs[3].url: {"hook": "H3.", "focus_tags": ["llm_vlm_evaluation"]},
            refs[4].url: {"hook": "Untagged high score.", "focus_tags": []},
            # refs[5] has no hook at all
        }
        scores = {
            refs[0].url: 0.1,
            refs[1].url: 0.9,
            refs[2].url: 0.5,
            refs[3].url: 0.7,
            refs[4].url: 5.0,
            refs[5].url: 9.0,
        }

        out = build_triage_preview(deep, cards, refs, hooks, scores)

        assert "Also worth a glance, not narrated today." in out
        assert "Other Paper 1. H1." in out
        assert "Other Paper 3. H3." in out
        assert "Other Paper 2. H2." in out
        # Lowest-scoring tagged paper is cut; untagged / hookless are never picked.
        assert "Other Paper 0" not in out
        assert "Other Paper 4" not in out
        assert "Other Paper 5" not in out
        # Ordered by score descending.
        assert out.index("Other Paper 1") < out.index("Other Paper 3") < out.index("Other Paper 2")
