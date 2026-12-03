"""Data models for the research papers pipeline."""

from dataclasses import dataclass, field
from typing import Optional, Literal

# Fixed vocabulary of focus areas used to tag papers during triage.
FOCUS_TAGS = (
    "agentic_engineering",
    "llm_vlm_evaluation",
    "supply_chain_ai",
    "cv_vlm_ocr",
)


@dataclass
class PaperReference:
    """A paper reference extracted from an email — URL, title, abstract, source."""

    url: str
    title: str
    abstract: str
    source: Literal["arxiv", "huggingface"]
    category: str = ""  # e.g. "cs", "stat", "math"; empty for HuggingFace


@dataclass
class PaperContent:
    """A paper with full text content downloaded from its source."""

    url: str
    title: str
    abstract: str
    full_text: str
    source: Literal["arxiv", "huggingface"]


@dataclass
class ScoredPaper:
    """A paper that has been scored and assigned a tier."""

    paper: PaperReference
    score: float
    tier: Literal["deep_dive", "summary"]
    reasoning: str = ""
