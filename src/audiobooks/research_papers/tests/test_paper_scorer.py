"""Tests for paper_scorer.py - EmbeddingPaperScorer."""

import pytest
from unittest.mock import patch, MagicMock, mock_open
from research_papers.paper_scorer import EmbeddingPaperScorer
from research_papers.models import PaperReference, ScoredPaper


@pytest.fixture
def sample_arxiv_papers():
    return [
        PaperReference(
            url="https://arxiv.org/abs/2603.12345",
            title="Agent-Based Optimization for Time Series",
            abstract="We propose a novel agent-based approach to time series forecasting.",
            source="arxiv",
        ),
        PaperReference(
            url="https://arxiv.org/abs/2603.12346",
            title="Diffusion Models for Image Synthesis",
            abstract="New architectures for diffusion-based image generation.",
            source="arxiv",
        ),
        PaperReference(
            url="https://arxiv.org/abs/2603.12347",
            title="Constrained Optimization via RL",
            abstract="A reinforcement learning framework for constrained optimization.",
            source="arxiv",
        ),
    ]


@pytest.fixture
def sample_hf_papers():
    return [
        PaperReference(
            url="https://huggingface.co/papers/2603.11111",
            title="Foundation Model for Code",
            abstract="A large language model for code generation.",
            source="huggingface",
        ),
    ]


# ---------------------------------------------------------------------------
# EmbeddingPaperScorer tests
# ---------------------------------------------------------------------------

class TestEmbeddingPaperScorer:
    """Tests for EmbeddingPaperScorer — no API calls, local embeddings."""

    @pytest.fixture
    def scorer(self, tmp_path):
        profile_file = tmp_path / "interest_profile.txt"
        profile_file.write_text(
            "AI agents, time series, optimization", encoding="utf-8"
        )
        return EmbeddingPaperScorer(
            model_name="all-MiniLM-L6-v2",
            top_n=2,
            interest_profile_path=str(profile_file),
        )

    @staticmethod
    def _mock_embeddings(n_papers: int):
        """Return a list of zero vectors usable as mock encode() output.

        Uses plain Python lists so torch is not required in the test environment.
        The production code only indexes/slices this value; actual vector math is
        handled by the mocked cos_sim, so content doesn't matter.
        A MagicMock supports any attribute/method call, so if the production code
        ever calls tensor methods the test will fail at the assertion rather than
        silently passing with wrong data.
        """
        stub_embedding = MagicMock(name="embedding_vector")
        return [stub_embedding] * (n_papers + 1)

    # --- Basic correctness ---

    @patch("sentence_transformers.util.cos_sim")
    def test_returns_list_of_scored_papers(self, mock_cos_sim, scorer, sample_arxiv_papers):
        """Should return one ScoredPaper per input paper."""
        scorer._model = MagicMock()
        scorer._model.encode.return_value = self._mock_embeddings(len(sample_arxiv_papers))
        mock_cos_sim.return_value = 0.8

        result = scorer.score(sample_arxiv_papers)

        assert len(result) == len(sample_arxiv_papers)
        assert all(isinstance(r, ScoredPaper) for r in result)

    @patch("sentence_transformers.util.cos_sim")
    def test_scores_are_in_range_1_to_10(self, mock_cos_sim, scorer, sample_arxiv_papers):
        """Scores must be in [1, 10] for all similarity values."""
        scorer._model = MagicMock()
        scorer._model.encode.return_value = self._mock_embeddings(len(sample_arxiv_papers))
        mock_cos_sim.return_value = 0.5

        result = scorer.score(sample_arxiv_papers)

        for r in result:
            assert 1.0 <= r.score <= 10.0

    @patch("sentence_transformers.util.cos_sim")
    def test_similarity_zero_maps_to_score_1(self, mock_cos_sim, scorer, sample_arxiv_papers):
        """Cosine similarity of 0.0 should map to score 1.0."""
        scorer._model = MagicMock()
        scorer._model.encode.return_value = self._mock_embeddings(len(sample_arxiv_papers))
        mock_cos_sim.return_value = 0.0

        result = scorer.score(sample_arxiv_papers)

        assert all(r.score == 1.0 for r in result)

    @patch("sentence_transformers.util.cos_sim")
    def test_similarity_one_maps_to_score_10(self, mock_cos_sim, scorer, sample_arxiv_papers):
        """Cosine similarity of 1.0 should map to score 10.0."""
        scorer._model = MagicMock()
        scorer._model.encode.return_value = self._mock_embeddings(len(sample_arxiv_papers))
        mock_cos_sim.return_value = 1.0

        result = scorer.score(sample_arxiv_papers)

        assert all(r.score == 10.0 for r in result)

    # --- Tiering ---

    @patch("sentence_transformers.util.cos_sim")
    def test_top_n_papers_get_deep_dive_tier(self, mock_cos_sim, scorer, sample_arxiv_papers):
        """Top top_n papers (by score) should be deep_dive, rest summary."""
        scorer._model = MagicMock()
        scorer._model.encode.return_value = self._mock_embeddings(len(sample_arxiv_papers))
        # Return distinct similarities per call so papers sort deterministically.
        # side_effect iterates the list: first call → 0.9, second → 0.5, third → 0.2
        mock_cos_sim.side_effect = [0.9, 0.5, 0.2]

        result = scorer.score(sample_arxiv_papers)

        deep_dives = [r for r in result if r.tier == "deep_dive"]
        summaries = [r for r in result if r.tier == "summary"]
        assert len(deep_dives) == 2  # top_n=2
        assert len(summaries) == 1

    @patch("sentence_transformers.util.cos_sim")
    def test_result_is_sorted_by_score_descending(self, mock_cos_sim, scorer, sample_arxiv_papers):
        """Result list should be sorted highest score first."""
        scorer._model = MagicMock()
        scorer._model.encode.return_value = self._mock_embeddings(len(sample_arxiv_papers))
        # side_effect iterates the list: first call → 0.3, second → 0.9, third → 0.6
        mock_cos_sim.side_effect = [0.3, 0.9, 0.6]

        result = scorer.score(sample_arxiv_papers)

        scores = [r.score for r in result]
        assert scores == sorted(scores, reverse=True)

    # --- Preference profile ---

    def test_preference_profile_appended_to_base_query(self, scorer):
        """Preference profile text should be appended to the interest profile query."""
        profile = "user really likes retrieval-augmented generation"
        query = scorer._build_query(profile)
        assert "retrieval-augmented generation" in query
        assert "AI agents" in query  # base content from temp profile file

    def test_empty_preference_profile_uses_base_query_only(self, scorer):
        """Empty preference profile should return only the base interest query."""
        query = scorer._build_query("")
        assert query == "AI agents, time series, optimization"

    # --- Edge cases ---

    def test_empty_papers_returns_empty(self, scorer):
        """Should return empty list when no papers are provided."""
        result = scorer.score([])
        assert result == []

    # --- Reasoning field ---

    @patch("sentence_transformers.util.cos_sim")
    def test_reasoning_contains_similarity_value(self, mock_cos_sim, scorer, sample_arxiv_papers):
        """Reasoning field should document the embedding similarity score."""
        scorer._model = MagicMock()
        scorer._model.encode.return_value = self._mock_embeddings(len(sample_arxiv_papers))
        mock_cos_sim.return_value = 0.75

        result = scorer.score(sample_arxiv_papers)

        for r in result:
            assert "similarity" in r.reasoning.lower()

    # --- Error handling ---

    def test_model_encode_error_returns_fallback_scores(self, scorer, sample_arxiv_papers):
        """RuntimeError during encode should return fallback score=5.0 for all papers."""
        scorer._model = MagicMock()
        scorer._model.encode.side_effect = RuntimeError("CUDA error")

        result = scorer.score(sample_arxiv_papers)

        assert len(result) == len(sample_arxiv_papers)
        assert all(r.score == 5.0 for r in result)

    def test_model_load_error_returns_fallback_scores(self, scorer, sample_arxiv_papers):
        """ImportError when loading model should return fallback score=5.0 for all papers."""
        with patch.object(scorer, "_get_model", side_effect=ImportError("sentence-transformers not installed")):
            result = scorer.score(sample_arxiv_papers)

        assert len(result) == len(sample_arxiv_papers)
        assert all(r.score == 5.0 for r in result)
