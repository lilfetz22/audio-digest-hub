"""Pipeline orchestrator — wires all components together."""

import json
import logging
import os
from typing import Dict, List, Optional

import requests

from .dedup import deduplicate
from .interfaces import (
    PaperSource,
    ContentExtractor,
    PaperScorer,
    TranscriptGenerator,
    FeedbackStore,
    TriageGenerator,
)
from .models import PaperReference, PaperContent, ScoredPaper
from .feedback import FeedbackClient
from .triage_preview import build_triage_preview

logger = logging.getLogger(__name__)


class ResearchPaperPipeline:
    """Orchestrates the full research paper digest pipeline."""

    def __init__(
        self,
        email_parser: PaperSource,
        paper_downloader: ContentExtractor,
        paper_scorer: PaperScorer,
        transcript_generator: TranscriptGenerator,
        feedback_manager: FeedbackStore,
        feedback_client: FeedbackClient,
        gmail_service,
        api_url: str,
        api_key: str,
        output_dir: str = "raw_content",
        top_n_deep_dive: int = 10,
        triage_generator: Optional[TriageGenerator] = None,
    ):
        self.email_parser = email_parser
        self.paper_downloader = paper_downloader
        self.paper_scorer = paper_scorer
        self.transcript_generator = transcript_generator
        self.feedback_manager = feedback_manager
        self.feedback_client = feedback_client
        self.gmail_service = gmail_service
        self.api_url = api_url
        self.api_key = api_key
        self.output_dir = output_dir
        self.top_n_deep_dive = top_n_deep_dive
        self.triage_generator = triage_generator

    def run(self, date_str: str) -> None:
        """Run the full pipeline for a given date.

        Steps:
            1. Check idempotency (skip if output exists)
            2. Load preference profile from feedback
            3. Parse emails for paper references
            4. Score all papers (HuggingFace + Arxiv) together
            5. Select top N papers for deep_dive, rest become summary
            6. Download full content for deep_dive papers
            7. Generate transcript (must succeed for the run to continue)
            7a. Generate triage cards + hooks (optional, non-fatal)
            7b. Append triage preview when cards exist (optional, non-fatal)
            8. Save transcript to output_dir
            9. Push paper metadata to Supabase
        """
        output_filename = f"research_digest_{date_str}.txt"
        output_path = os.path.join(self.output_dir, output_filename)

        # Step 1: Idempotency check
        if os.path.exists(output_path):
            logger.info(f"Output already exists: {output_path}. Skipping.")
            return

        logger.info(f"=== Starting research paper pipeline for {date_str} ===")

        # Step 2: Load preference profile
        self._update_feedback()
        preference_profile = self.feedback_manager.load_profile()
        if preference_profile:
            logger.info("Loaded preference profile for scoring")

        # Step 3: Parse emails
        papers = self.email_parser.fetch_papers(
            date_str, gmail_service=self.gmail_service
        )
        if not papers:
            logger.info(f"No papers found for {date_str}. Skipping.")
            return

        logger.info(f"Found {len(papers)} papers total")

        # Step 3b: Remove papers already seen in the past 14 days
        papers = deduplicate(papers, date_str)
        if not papers:
            logger.info(f"All papers for {date_str} were duplicates. Skipping.")
            return

        # Step 4: Score all papers together
        deep_dive_refs: List[PaperReference] = []
        summary_refs: List[PaperReference] = []
        url_to_score: Dict[str, float] = {}

        try:
            scored = self.paper_scorer.score(papers, preference_profile)
            for sp in scored:
                url_to_score[sp.paper.url] = sp.score

            # Step 5: Top N become deep_dive, rest become summary
            scored.sort(key=lambda s: s.score, reverse=True)
            for i, sp in enumerate(scored):
                if i < self.top_n_deep_dive:
                    deep_dive_refs.append(sp.paper)
                else:
                    summary_refs.append(sp.paper)

            logger.info(
                f"Scored {len(scored)} papers: "
                f"{len(deep_dive_refs)} deep-dive, {len(summary_refs)} summary"
            )
        except Exception as e:
            logger.error(f"Scoring failed, all papers become summary: {e}")
            summary_refs.extend(papers)

        # Step 6: Download full content for deep-dive papers
        deep_dive_content: List[PaperContent] = []
        for paper in deep_dive_refs:
            try:
                content = self.paper_downloader.extract(paper)
                if content:
                    deep_dive_content.append(content)
                else:
                    logger.warning(
                        f"Failed to download {paper.url}, moving to summary"
                    )
                    summary_refs.append(paper)
            except Exception as e:
                logger.error(f"Download error for {paper.url}: {e}")
                summary_refs.append(paper)

        logger.info(
            f"Downloaded {len(deep_dive_content)} deep-dive papers, "
            f"{len(summary_refs)} summary papers"
        )

        if not deep_dive_content:
            logger.warning("No deep-dive papers available for transcript generation")
            return

        # Step 7: Generate transcript. This runs before triage so that triage
        # calls cannot use up the Gemini quota the transcript needs.
        try:
            transcript = self.transcript_generator.generate(
                deep_dive_content, date_str
            )
        except Exception as e:
            logger.error(f"Transcript generation failed: {e}", exc_info=True)
            return

        # Step 7a: Triage cards (deep-dive) and hooks (everything else).
        # Failures here must never block the transcript or the metadata push.
        # Deep-dive papers whose card failed also get a hook, so the UI is not blank.
        cards: Dict[str, dict] = {}
        hooks: Dict[str, dict] = {}
        if self.triage_generator is not None:
            try:
                cards = self.triage_generator.generate_cards(deep_dive_content) or {}
            except Exception as e:
                logger.warning(f"Triage card generation failed: {e}")
            missing_cards = [p for p in deep_dive_content if p.url not in cards]
            try:
                hooks = (
                    self.triage_generator.generate_hooks(summary_refs + missing_cards)
                    or {}
                )
            except Exception as e:
                logger.warning(f"Triage hook generation failed: {e}")
            logger.info(f"Triage: {len(cards)} cards, {len(hooks)} hooks")

        # Step 7b: Append the deterministic triage preview (no LLM call)
        try:
            preview = build_triage_preview(
                deep_dive_content, cards, summary_refs, hooks, url_to_score
            )
            if preview:
                transcript += "\n\n" + preview
        except Exception as e:
            logger.warning(f"Triage preview failed: {e}")

        # Step 8: Save transcript
        os.makedirs(self.output_dir, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(transcript)
        logger.info(f"Saved transcript to {output_path}")

        # Step 9: Push metadata to Supabase
        self._push_metadata(
            date_str, deep_dive_content, summary_refs, url_to_score, cards, hooks
        )

        logger.info(f"=== Pipeline completed for {date_str} ===")

    def _update_feedback(self) -> None:
        """Fetch recent click feedback and update preference profile."""
        try:
            clicked = self.feedback_client.fetch_clicked_papers(days=30)
            if clicked:
                self.feedback_manager.update_profile(clicked)
                logger.info(f"Updated profile with {len(clicked)} clicked papers")
        except Exception as e:
            logger.warning(f"Failed to update feedback: {e}")

    @staticmethod
    def _add_hook_fields(entry: dict, source: Optional[dict]) -> None:
        """Copy ``hook``/``focus_tags`` from a card or hook entry, if present."""
        if not source:
            return
        if source.get("hook"):
            entry["hook"] = source["hook"]
        if "focus_tags" in source:
            entry["focus_tags"] = source["focus_tags"]

    def _push_metadata(
        self,
        date_str: str,
        deep_dive: List[PaperContent],
        summary: List[PaperReference],
        url_to_score: Optional[Dict[str, float]] = None,
        cards: Optional[Dict[str, dict]] = None,
        hooks: Optional[Dict[str, dict]] = None,
    ) -> None:
        """Push paper metadata to Supabase edge function.

        ``hook`` and ``focus_tags`` are added to every paper that has them;
        ``card`` only to deep-dive papers. Missing values are omitted.
        """
        score_map = url_to_score or {}
        card_map = cards or {}
        hook_map = hooks or {}
        papers_data = []

        for paper in deep_dive:
            entry = {
                "url": paper.url,
                "title": paper.title,
                "abstract": paper.abstract,
                "score": score_map.get(paper.url, 10.0),
                "tier": "deep_dive",
                "source": paper.source,
                "clicked": False,
            }
            card = card_map.get(paper.url)
            if card:
                entry["card"] = card
                self._add_hook_fields(entry, card)
            else:
                self._add_hook_fields(entry, hook_map.get(paper.url))
            papers_data.append(entry)

        for paper in summary:
            entry = {
                "url": paper.url,
                "title": paper.title,
                "abstract": paper.abstract,
                "score": score_map.get(paper.url, 0.0),
                "tier": "summary",
                "source": paper.source,
                "clicked": False,
            }
            self._add_hook_fields(entry, hook_map.get(paper.url))
            papers_data.append(entry)

        payload = {"date": date_str, "papers": papers_data}

        try:
            url = f"{self.api_url}/research-papers"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            response = requests.post(
                url, json=payload, headers=headers, timeout=30
            )
            if response.status_code in (200, 201):
                logger.info(
                    f"Pushed {len(papers_data)} paper metadata to Supabase"
                )
            else:
                logger.warning(
                    f"Failed to push metadata: HTTP {response.status_code}"
                )
        except Exception as e:
            logger.warning(f"Failed to push metadata to Supabase: {e}")
