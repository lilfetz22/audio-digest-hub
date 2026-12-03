"""Tests for pipeline.py — ResearchPaperPipeline orchestrator."""

import os
import pytest
from unittest.mock import MagicMock, patch, PropertyMock
from research_papers.pipeline import ResearchPaperPipeline
from research_papers.models import PaperReference, PaperContent, ScoredPaper


@pytest.fixture
def mock_deps():
    """Create mock dependencies for the pipeline."""
    return {
        "email_parser": MagicMock(),
        "paper_downloader": MagicMock(),
        "paper_scorer": MagicMock(),
        "transcript_generator": MagicMock(),
        "feedback_manager": MagicMock(),
        "feedback_client": MagicMock(),
        "gmail_service": MagicMock(),
        "api_url": "https://example.supabase.co/functions/v1",
        "api_key": "test-key",
        "output_dir": None,  # Will be set per test
        "top_n_deep_dive": 3,
    }


@pytest.fixture
def sample_papers():
    """Sample paper references with categories."""
    return [
        PaperReference(
            url="https://arxiv.org/abs/2603.12345",
            title="Agent Paper",
            abstract="Agent abstract",
            source="arxiv",
            category="cs",
        ),
        PaperReference(
            url="https://arxiv.org/abs/2603.12346",
            title="Image Paper",
            abstract="Image abstract",
            source="arxiv",
            category="cs",
        ),
        PaperReference(
            url="https://arxiv.org/abs/2603.12350",
            title="CS Low Paper",
            abstract="Low score CS paper",
            source="arxiv",
            category="cs",
        ),
        PaperReference(
            url="https://arxiv.org/abs/2603.12351",
            title="Stat Paper 1",
            abstract="Stat abstract 1",
            source="arxiv",
            category="stat",
        ),
        PaperReference(
            url="https://arxiv.org/abs/2603.12352",
            title="Stat Paper 2",
            abstract="Stat abstract 2",
            source="arxiv",
            category="stat",
        ),
        PaperReference(
            url="https://huggingface.co/papers/2603.11111",
            title="HF Paper",
            abstract="HF abstract",
            source="huggingface",
        ),
    ]


@pytest.fixture
def pipeline(mock_deps, tmp_path):
    mock_deps["output_dir"] = str(tmp_path)
    return ResearchPaperPipeline(**mock_deps)


class TestFullFlow:
    """Test the full pipeline orchestration."""

    def test_end_to_end_flow(self, pipeline, mock_deps, sample_papers, tmp_path):
        """Full flow: parse → score all → download top N → generate → save."""
        # Setup mocks
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers

        # Scorer returns scored papers for ALL papers (HF + Arxiv)
        scored = [
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="Good"),
            ScoredPaper(paper=sample_papers[1], score=7, tier="deep_dive", reasoning="OK"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="Low"),
            ScoredPaper(paper=sample_papers[3], score=8, tier="deep_dive", reasoning="Stat good"),
            ScoredPaper(paper=sample_papers[4], score=5, tier="summary", reasoning="Stat ok"),
            ScoredPaper(paper=sample_papers[5], score=6, tier="summary", reasoning="HF ok"),
        ]
        mock_deps["paper_scorer"].score.return_value = scored

        # Downloader returns content for deep-dive papers
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract,
            full_text="Full text", source=p.source,
        )

        # Transcript generator returns text
        mock_deps["transcript_generator"].generate.return_value = (
            "Welcome to today's digest..."
        )

        pipeline.run("2026-03-14")

        # Verify output file was created
        output_path = os.path.join(str(tmp_path), "research_digest_2026-03-14.txt")
        assert os.path.exists(output_path)

        with open(output_path) as f:
            content = f.read()
        assert "Welcome to today's digest" in content

    def test_all_papers_sent_to_scorer(self, pipeline, mock_deps, sample_papers, tmp_path):
        """All papers (HF + Arxiv) should be sent to the scorer together."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=p, score=5, tier="deep_dive", reasoning="ok")
            for p in sample_papers
        ]
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        pipeline.run("2026-03-14")

        # Scorer should receive ALL papers including HuggingFace
        scorer_call = mock_deps["paper_scorer"].score.call_args
        scored_papers = scorer_call[0][0]
        sources = {p.source for p in scored_papers}
        assert "huggingface" in sources
        assert "arxiv" in sources
        assert len(scored_papers) == len(sample_papers)


class TestTopNSelection:
    """Tests for global top-N deep-dive selection."""

    def test_selects_top_n_globally_for_deep_dive(self, pipeline, mock_deps, sample_papers, tmp_path):
        """Should select top top_n_deep_dive papers globally for deep dive."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers

        # 6 papers total, top_n_deep_dive=3 → top 3 by score get deep dive
        scored = [
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="CS top"),
            ScoredPaper(paper=sample_papers[1], score=7, tier="deep_dive", reasoning="CS 2nd"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="CS low"),
            ScoredPaper(paper=sample_papers[3], score=8, tier="deep_dive", reasoning="Stat top"),
            ScoredPaper(paper=sample_papers[4], score=5, tier="summary", reasoning="Stat 2nd"),
            ScoredPaper(paper=sample_papers[5], score=6, tier="summary", reasoning="HF"),
        ]
        mock_deps["paper_scorer"].score.return_value = scored

        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        pipeline.run("2026-03-14")

        # Verify what was passed to transcript_generator.generate()
        gen_call = mock_deps["transcript_generator"].generate.call_args
        deep_dive_content = gen_call[0][0]

        # top_n_deep_dive=3: top 3 scores are 9, 8, 7
        deep_dive_urls = {p.url for p in deep_dive_content}
        assert "https://arxiv.org/abs/2603.12345" in deep_dive_urls  # score 9
        assert "https://arxiv.org/abs/2603.12351" in deep_dive_urls  # score 8
        assert "https://arxiv.org/abs/2603.12346" in deep_dive_urls  # score 7

        # Papers that didn't make the top 3 are NOT passed to generate()
        assert "https://huggingface.co/papers/2603.11111" not in deep_dive_urls  # score 6
        assert "https://arxiv.org/abs/2603.12352" not in deep_dive_urls  # score 5
        assert "https://arxiv.org/abs/2603.12350" not in deep_dive_urls  # score 3

    def test_hf_papers_are_scored_in_same_call_as_arxiv(self, pipeline, mock_deps, sample_papers, tmp_path):
        """HuggingFace papers are ranked together with arXiv papers, not bypassed."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=p, score=5, tier="summary", reasoning="")
            for p in sample_papers
        ]
        mock_deps["transcript_generator"].generate.return_value = "Transcript"
        mock_deps["paper_downloader"].extract.return_value = None

        pipeline.run("2026-03-14")

        scored_input = mock_deps["paper_scorer"].score.call_args[0][0]
        assert {p.source for p in scored_input} == {"arxiv", "huggingface"}

    def test_discards_no_papers_all_become_deep_dive_or_summary(self, mock_deps, tmp_path):
        """All papers should be either deep-dive or summary — none discarded."""
        mock_deps["output_dir"] = str(tmp_path)
        mock_deps["top_n_deep_dive"] = 1
        pipeline = ResearchPaperPipeline(**mock_deps)

        papers = [
            PaperReference(url=f"https://arxiv.org/abs/2603.1000{i}",
                           title=f"Paper {i}", abstract=f"Abstract {i}",
                           source="arxiv", category="cs")
            for i in range(3)
        ]

        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=papers[0], score=9, tier="deep_dive", reasoning="top"),
            ScoredPaper(paper=papers[1], score=5, tier="summary", reasoning="mid"),
            ScoredPaper(paper=papers[2], score=2, tier="summary", reasoning="low"),
        ]
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        pipeline.run("2026-03-14")

        gen_call = mock_deps["transcript_generator"].generate.call_args
        deep_dive_content = gen_call[0][0]

        # top_n_deep_dive=1: top 1 paper only
        assert len(deep_dive_content) == 1
        assert deep_dive_content[0].url == "https://arxiv.org/abs/2603.10000"


class TestOutputFile:
    """Tests for output file handling."""

    def test_output_file_naming(self, pipeline, mock_deps, tmp_path):
        """Output file should be named research_digest_{date}.txt."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = []

        pipeline.run("2026-03-14")

        # No papers = no output file (early return)
        # Just verify the method completes without error

    def test_idempotency_skips_existing(self, pipeline, mock_deps, tmp_path):
        """Should skip if output file already exists."""
        output_path = os.path.join(str(tmp_path), "research_digest_2026-03-14.txt")
        with open(output_path, "w") as f:
            f.write("Already exists")

        pipeline.run("2026-03-14")

        # Parser should not be called since file exists
        mock_deps["email_parser"].fetch_papers.assert_not_called()


class TestErrorHandling:
    """Tests for error handling."""

    def test_handles_no_papers(self, pipeline, mock_deps, tmp_path):
        """Should handle gracefully when no papers are found."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = []

        # Should not raise
        pipeline.run("2026-03-14")

    def test_handles_scoring_failure(self, pipeline, mock_deps, sample_papers, tmp_path):
        """Pipeline should continue if scoring fails (all become summary)."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.side_effect = Exception("Scoring error")
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        # Should not raise — falls back gracefully
        pipeline.run("2026-03-14")

    def test_handles_generation_failure(self, pipeline, mock_deps, sample_papers, tmp_path):
        """Should handle transcript generation failure."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=sample_papers[0], score=5, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=4, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[3], score=2, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[4], score=1, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[5], score=1, tier="summary", reasoning="ok"),
        ]
        mock_deps["paper_downloader"].extract.return_value = PaperContent(
            url="test", title="test", abstract="", full_text="text", source="arxiv"
        )
        mock_deps["transcript_generator"].generate.side_effect = Exception(
            "Generation error"
        )

        # Should log error but not crash
        pipeline.run("2026-03-14")

    def test_download_returns_none_moves_to_summary(self, pipeline, mock_deps, sample_papers, tmp_path):
        """When download returns None, paper should be moved to summary."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=8, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[3], score=7, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[4], score=6, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[5], score=5, tier="summary", reasoning="ok"),
        ]
        # Download returns None for all papers — they should move to summary in DB
        # but transcript should NOT be generated (no deep-dive content)
        mock_deps["paper_downloader"].extract.return_value = None
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        pipeline.run("2026-03-14")

        # No transcript generated when all downloads fail (early exit)
        mock_deps["transcript_generator"].generate.assert_not_called()

    def test_download_exception_moves_to_summary(self, pipeline, mock_deps, sample_papers, tmp_path):
        """When download raises exception, paper should be moved to summary."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=8, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[3], score=7, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[4], score=6, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[5], score=5, tier="summary", reasoning="ok"),
        ]
        mock_deps["paper_downloader"].extract.side_effect = Exception("Download error")
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        pipeline.run("2026-03-14")

        # No transcript generated when all downloads fail (early exit)
        mock_deps["transcript_generator"].generate.assert_not_called()

    def test_no_papers_after_download_failure(self, pipeline, mock_deps, tmp_path):
        """Should return early when no papers are available after download failures."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        papers = [
            PaperReference(
                url="https://arxiv.org/abs/2603.12345", title="P1",
                abstract="A1", source="arxiv", category="cs"
            ),
        ]
        mock_deps["email_parser"].fetch_papers.return_value = papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=papers[0], score=9, tier="deep_dive", reasoning="ok"),
        ]
        mock_deps["paper_downloader"].extract.return_value = None
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        pipeline.run("2026-03-14")
        # Download failed → no deep-dive content → pipeline returns early (no transcript)

    @patch("research_papers.pipeline.requests")
    def test_push_metadata_success(self, mock_requests, pipeline, mock_deps, sample_papers, tmp_path):
        """Should push metadata to Supabase on successful pipeline run."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = "preference"
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=7, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[3], score=8, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[4], score=5, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[5], score=6, tier="summary", reasoning="ok"),
        ]
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_requests.post.return_value = mock_response

        pipeline.run("2026-03-14")

        # Should have pushed metadata
        mock_requests.post.assert_called_once()

    @patch("research_papers.pipeline.requests")
    def test_push_metadata_preserves_actual_scores(self, mock_requests, pipeline, mock_deps, sample_papers, tmp_path):
        """Actual Gemini scores should be preserved in pushed metadata, not hardcoded 10/0."""
        pipeline.output_dir = str(tmp_path)
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = "preference"
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=sample_papers[0], score=9.2, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=7.5, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[2], score=3.1, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[3], score=8.0, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[4], score=4.8, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[5], score=6.0, tier="summary", reasoning="ok"),
        ]
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_requests.post.return_value = mock_response

        pipeline.run("2026-03-14")

        mock_requests.post.assert_called_once()
        call_kwargs = mock_requests.post.call_args
        pushed_papers = call_kwargs[1]["json"]["papers"]
        score_by_url = {p["url"]: p["score"] for p in pushed_papers}

        # Deep-dive papers must carry their real scores, not hardcoded 10
        assert score_by_url[sample_papers[0].url] == 9.2
        assert score_by_url[sample_papers[1].url] == 7.5
        # Summary papers must carry their real scores, not hardcoded 0
        assert score_by_url[sample_papers[2].url] == 3.1
        assert score_by_url[sample_papers[4].url] == 4.8

    @patch("research_papers.pipeline.requests")
    def test_push_metadata_failure(self, mock_requests, pipeline, mock_deps, sample_papers, tmp_path):
        """Should handle metadata push failure gracefully."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=7, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[3], score=8, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[4], score=5, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[5], score=6, tier="summary", reasoning="ok"),
        ]
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript"
        mock_requests.post.side_effect = Exception("Network error")

        # Should not crash
        pipeline.run("2026-03-14")

    @patch("research_papers.pipeline.requests")
    def test_push_metadata_non_200(self, mock_requests, pipeline, mock_deps, sample_papers, tmp_path):
        """Should handle non-200 metadata push response."""
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=7, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=7, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[3], score=8, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[4], score=5, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[5], score=6, tier="summary", reasoning="ok"),
        ]
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_requests.post.return_value = mock_response

        # Should log warning but not crash
        pipeline.run("2026-03-14")

    def test_feedback_update_failure(self, pipeline, mock_deps, sample_papers, tmp_path):
        """Should handle feedback update failure gracefully."""
        mock_deps["feedback_client"].fetch_clicked_papers.side_effect = Exception("Feedback error")
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=sample_papers[0], score=9, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[1], score=7, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[2], score=3, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[3], score=8, tier="deep_dive", reasoning="ok"),
            ScoredPaper(paper=sample_papers[4], score=5, tier="summary", reasoning="ok"),
            ScoredPaper(paper=sample_papers[5], score=6, tier="summary", reasoning="ok"),
        ]
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript"

        # Should not crash — feedback failure is non-fatal
        pipeline.run("2026-03-14")


class TestTriageIntegration:
    """Triage cards/hooks: payload fields, preview append, non-fatal failures."""

    DEEP_URLS = [
        "https://arxiv.org/abs/2603.12345",
        "https://arxiv.org/abs/2603.12351",
        "https://arxiv.org/abs/2603.12346",
    ]

    def _setup(self, mock_deps, sample_papers, tmp_path):
        mock_deps["output_dir"] = str(tmp_path)
        mock_deps["triage_generator"] = MagicMock()
        mock_deps["feedback_client"].fetch_clicked_papers.return_value = []
        mock_deps["feedback_manager"].load_profile.return_value = ""
        mock_deps["email_parser"].fetch_papers.return_value = sample_papers
        scores = [9, 7, 3, 8, 5, 6]
        mock_deps["paper_scorer"].score.return_value = [
            ScoredPaper(paper=p, score=s, tier="summary", reasoning="")
            for p, s in zip(sample_papers, scores)
        ]
        mock_deps["paper_downloader"].extract.side_effect = lambda p: PaperContent(
            url=p.url, title=p.title, abstract=p.abstract, full_text="text", source=p.source
        )
        mock_deps["transcript_generator"].generate.return_value = "Transcript body"
        return ResearchPaperPipeline(**mock_deps)

    @staticmethod
    def _card(tags=("agentic_engineering",)):
        return {
            "hook": "Card hook.",
            "focus_tags": list(tags),
            "problem": "p",
            "mechanism": "m",
            "tradeoffs": {"latency_cost": "l", "failure_modes": "f", "data_requirements": "d"},
            "so_what": "s",
            "exec_takeaway": "e",
            "hype_check": "h",
        }

    @patch("research_papers.pipeline.requests")
    def test_payload_includes_hook_tags_and_card(
        self, mock_requests, mock_deps, sample_papers, tmp_path
    ):
        pipe = self._setup(mock_deps, sample_papers, tmp_path)
        tri = mock_deps["triage_generator"]
        tri.generate_cards.return_value = {u: self._card() for u in self.DEEP_URLS}
        hf_url = sample_papers[5].url
        tri.generate_hooks.return_value = {
            hf_url: {"hook": "HF hook.", "focus_tags": ["cv_vlm_ocr"]}
        }
        mock_requests.post.return_value = MagicMock(status_code=200)

        pipe.run("2026-03-14")

        papers = {p["url"]: p for p in mock_requests.post.call_args[1]["json"]["papers"]}
        for u in self.DEEP_URLS:
            assert papers[u]["card"]["so_what"] == "s"
            assert papers[u]["hook"] == "Card hook."
            assert papers[u]["focus_tags"] == ["agentic_engineering"]
        assert papers[hf_url]["hook"] == "HF hook."
        assert papers[hf_url]["focus_tags"] == ["cv_vlm_ocr"]
        assert "card" not in papers[hf_url]
        # Summary paper with no hook: fields are omitted, not null.
        low = papers[sample_papers[2].url]
        assert "hook" not in low and "focus_tags" not in low and "card" not in low

    @patch("research_papers.pipeline.requests")
    def test_no_triage_generator_payload_unchanged(
        self, mock_requests, mock_deps, sample_papers, tmp_path
    ):
        pipe = self._setup(mock_deps, sample_papers, tmp_path)
        pipe.triage_generator = None
        mock_requests.post.return_value = MagicMock(status_code=200)

        pipe.run("2026-03-14")

        for p in mock_requests.post.call_args[1]["json"]["papers"]:
            assert not {"hook", "focus_tags", "card"} & set(p)

    @patch("research_papers.pipeline.requests")
    def test_triage_failure_does_not_block_transcript_or_push(
        self, mock_requests, mock_deps, sample_papers, tmp_path
    ):
        pipe = self._setup(mock_deps, sample_papers, tmp_path)
        tri = mock_deps["triage_generator"]
        tri.generate_cards.side_effect = RuntimeError("cards down")
        tri.generate_hooks.side_effect = RuntimeError("hooks down")
        mock_requests.post.return_value = MagicMock(status_code=200)

        pipe.run("2026-03-14")

        out = tmp_path / "research_digest_2026-03-14.txt"
        assert out.read_text(encoding="utf-8") == "Transcript body"
        mock_requests.post.assert_called_once()

    @patch("research_papers.pipeline.requests")
    def test_preview_appended_to_transcript(
        self, mock_requests, mock_deps, sample_papers, tmp_path
    ):
        pipe = self._setup(mock_deps, sample_papers, tmp_path)
        tri = mock_deps["triage_generator"]
        tri.generate_cards.return_value = {u: self._card() for u in self.DEEP_URLS}
        tri.generate_hooks.return_value = {}
        mock_requests.post.return_value = MagicMock(status_code=200)

        pipe.run("2026-03-14")

        text = (tmp_path / "research_digest_2026-03-14.txt").read_text(encoding="utf-8")
        assert text.startswith("Transcript body")
        assert "=== TODAY'S TRIAGE ===" in text
        assert "Card hook." in text
        assert "three papers on agentic engineering" in text

    @patch("research_papers.pipeline.requests")
    def test_no_cards_means_no_preview(
        self, mock_requests, mock_deps, sample_papers, tmp_path
    ):
        pipe = self._setup(mock_deps, sample_papers, tmp_path)
        tri = mock_deps["triage_generator"]
        tri.generate_cards.return_value = {}
        tri.generate_hooks.return_value = {}
        mock_requests.post.return_value = MagicMock(status_code=200)

        pipe.run("2026-03-14")

        text = (tmp_path / "research_digest_2026-03-14.txt").read_text(encoding="utf-8")
        assert text == "Transcript body"

    @patch("research_papers.pipeline.requests")
    def test_hooks_requested_for_summary_papers_when_all_cards_exist(
        self, mock_requests, mock_deps, sample_papers, tmp_path
    ):
        pipe = self._setup(mock_deps, sample_papers, tmp_path)
        tri = mock_deps["triage_generator"]
        tri.generate_cards.return_value = {u: self._card() for u in self.DEEP_URLS}
        tri.generate_hooks.return_value = {}
        mock_requests.post.return_value = MagicMock(status_code=200)

        pipe.run("2026-03-14")

        hook_urls = {r.url for r in tri.generate_hooks.call_args[0][0]}
        assert hook_urls.isdisjoint(self.DEEP_URLS)
        assert len(hook_urls) == 3

    @patch("research_papers.pipeline.requests")
    def test_deep_dive_without_card_also_gets_a_hook(
        self, mock_requests, mock_deps, sample_papers, tmp_path
    ):
        pipe = self._setup(mock_deps, sample_papers, tmp_path)
        tri = mock_deps["triage_generator"]
        # Every card failed, so the narrated papers go through the hook pass too.
        tri.generate_cards.return_value = {}
        tri.generate_hooks.side_effect = lambda papers: {
            p.url: {"hook": f"Hook for {p.url}", "focus_tags": []} for p in papers
        }
        mock_requests.post.return_value = MagicMock(status_code=200)

        pipe.run("2026-03-14")

        hook_urls = {r.url for r in tri.generate_hooks.call_args[0][0]}
        assert set(self.DEEP_URLS) <= hook_urls
        assert len(hook_urls) == 6
        pushed = {
            p["url"]: p for p in mock_requests.post.call_args[1]["json"]["papers"]
        }
        for url in self.DEEP_URLS:
            assert pushed[url]["hook"] == f"Hook for {url}"
            assert "card" not in pushed[url]

    @patch("research_papers.pipeline.requests")
    def test_failed_transcript_never_reaches_triage(
        self, mock_requests, mock_deps, sample_papers, tmp_path
    ):
        pipe = self._setup(mock_deps, sample_papers, tmp_path)
        tri = mock_deps["triage_generator"]
        mock_deps["transcript_generator"].generate.side_effect = RuntimeError("quota")
        mock_requests.post.return_value = MagicMock(status_code=200)

        pipe.run("2026-03-14")

        # Triage runs after the transcript, so it cannot spend quota the
        # transcript needs, and a failed transcript skips it entirely.
        tri.generate_cards.assert_not_called()
        tri.generate_hooks.assert_not_called()
