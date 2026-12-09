# Research Papers Pipeline

An automated pipeline that fetches daily research papers from **Arxiv** and **HuggingFace** email digests, scores them by relevance using AI, downloads top papers, and generates a single-narrator podcast transcript — all feeding into the existing TTS audiobook generation system.

---

## Table of Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Data Flow](#data-flow)
- [Components](#components)
  - [Email Parser](#email-parser)
  - [Paper Downloader](#paper-downloader)
  - [Paper Scorer](#paper-scorer)
  - [Transcript Generator](#transcript-generator)
  - [Feedback System](#feedback-system)
  - [Pipeline Orchestrator](#pipeline-orchestrator)
- [Data Models](#data-models)
- [Prompts](#prompts)
- [Configuration](#configuration)
- [Usage](#usage)
  - [Single Date](#single-date)
  - [Date Range](#date-range)
  - [Default (Backfill Since Last Upload)](#default-backfill-since-last-upload)
- [Output](#output)
- [Feedback Loop](#feedback-loop)
- [Design Principles](#design-principles)
- [Testing](#testing)
- [Dependencies](#dependencies)
- [Project Structure](#project-structure)

---

## Overview

This pipeline solves the problem of staying current with AI research at scale. It processes papers from two sources and ranks them on one list:

| Source | Volume | Handling |
|--------|--------|----------|
| **HuggingFace** | ~10 papers/day | Scored and ranked together with arXiv papers |
| **Arxiv** | 50+ papers/day | Scored and ranked together with HuggingFace papers |

The top `TOP_N_DEEP_DIVE` papers (default 10) across both sources get a full deep-dive narration. The rest are stored as summary metadata and are not narrated.

The final output is a text transcript deposited into `raw_content/` where the existing TTS pipeline (`generate_audiobook.py`) picks it up automatically for audio conversion.

---

## Architecture

The system follows SOLID principles with dependency injection throughout:

- **Abstract interfaces** ([interfaces.py](interfaces.py)) define contracts for every component
- **Concrete implementations** are injected via constructor, making components testable and swappable
- **Single Responsibility**: each module handles exactly one concern
- **All external API calls are mockable** — the test suite never hits real APIs

```
┌─────────────────────────────────────────────────────────────────────┐
│                      run_research_pipeline.py                       │
│                     (CLI entry point + wiring)                      │
└──────────────────────────────┬──────────────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    ResearchPaperPipeline                            │
│                   (pipeline.py — orchestrator)                      │
│                                                                     │
│  ┌──────────────┐  ┌────────────────┐  ┌──────────────────────┐     │
│  │ EmailParser  │  │ PaperDownloader│  │ PaperScorer          │     │
│  │ (Gmail→refs) │  │ (PDF/HTML→text)│  │ (embedding score)    │     │
│  └──────────────┘  └────────────────┘  └──────────────────────┘     │
│                                                                     │
│  ┌──────────────────────┐  ┌──────────────────────────────────┐     │
│  │ TranscriptGenerator  │  │ FeedbackManager + FeedbackClient │     │
│  │ OpenRouter narration │  │ (preference learning loop)       │     │
│  └──────────────────────┘  └──────────────────────────────────┘     │
└─────────────────────────────────────────────────────────────────────┘
```

---

## Data Flow

```
Gmail Inbox
    │
    ├── HuggingFace daily digest email
    │       │
    │       ▼
    │   EmailParser extracts paper URLs + titles + abstracts
    │
    ├── Arxiv daily digest emails (one per category: cs, stat, math, ...)
    │       │
    │       ▼
    │   EmailParser extracts URLs + titles + abstracts from email body
    │
    ▼
All papers from both sources → dedup against the last 14 days
    │
    ▼
EmbeddingPaperScorer scores every paper 1-10 in one ranking
    │
    ├── Top TOP_N_DEEP_DIVE (default 10) by score → "deep_dive"
    │       │
    │       ▼
    │   PaperDownloader fetches PDF/HTML → text extraction
    │
    └── Remaining papers → "summary" (metadata only; no download, not narrated)
    │
    ▼
TranscriptGenerator
    │
    ├── Deep-dive papers → individual OpenRouter LLM calls
    │   Each paper gets a thorough, standalone narration segment
    │
    └── Summary papers → plain text assembly (no LLM call)
        Grouped by category with TTS-friendly headings
    │
    ▼
raw_content/research_digest_{date}.txt  →  existing TTS pipeline  →  audio
    │
    ▼
Supabase edge function (paper metadata JSON for Research Review frontend)
    │
    ▼
User clicks on papers → implicit feedback → preference profile evolves
    │
    ▼
Future paper scoring improves based on learned preferences
```

---

## Components

### Email Parser

**File:** [email_parser.py](email_parser.py)
**Class:** `ArxivHFEmailParser` (implements `PaperSource`)

Connects to Gmail via the Google API and fetches daily digest emails from configured senders.

**Arxiv parsing** handles two email formats:
1. **HTML format** — looks for `<h3>` tags containing arxiv IDs, then extracts `Title:` and `Abstract:` from siblings
2. **Plain-text format** — line-by-line state machine parser that tracks `arXiv:XXXX.XXXXX` headers, `Title:` fields (with multi-line continuation), and abstract blocks delimited by `\\` markers

Both strategies extract structured `PaperReference` objects with title, abstract, URL, and category (parsed from the email subject line, e.g., `[cs]`, `[stat]`).

**HuggingFace parsing** extracts `huggingface.co/papers/XXXX.XXXXX` links from the email HTML, using the link text as the title and adjacent `<p>` elements for abstracts.

**Deduplication** is handled via a `seen_urls` set across all emails for the day.

### Paper Downloader

**File:** [paper_downloader.py](paper_downloader.py)
**Class:** `PaperContentDownloader` (implements `ContentExtractor`)

Downloads full paper content for deep-dive papers only:

| Source | Method |
|--------|--------|
| **Arxiv** | Converts `/abs/` URL to `/pdf/` URL, downloads PDF, extracts text with `pymupdf` |
| **HuggingFace** | Fetches the paper page HTML, strips `<script>`, `<style>`, `<nav>`, etc., extracts clean text |

**Safety features:**
- **Rate limiting**: configurable delay between Arxiv requests (default 3 seconds) to respect their API policies
- **Size limit**: skips PDFs larger than 34 MB (both via `Content-Length` header and actual content size)
- **Text cleaning**: strips `References` / `Bibliography` sections, normalizes excessive whitespace
- **Graceful failure**: returns `None` on download/parse errors; the pipeline demotes failed papers to summary tier

### Paper Scorer

**File:** [paper_scorer.py](paper_scorer.py)
**Class:** `EmbeddingPaperScorer` (implements `PaperScorer`), constructed by `run_research_pipeline.py`.

Scores **every paper from both sources together** (arXiv and HuggingFace) by cosine similarity between a local sentence-transformers embedding of each paper's title + abstract and an embedding of the interest query. No API calls are made. The model (`all-MiniLM-L6-v2` by default, ~80 MB) is downloaded on first use and cached.

**Interest query** (from [prompts/interest_profile.txt](prompts/interest_profile.txt)): AI agents and agentic systems, optimization, and computer vision / video AI (object detection, OCR, video understanding, retail shelf monitoring). Learned preferences from the feedback loop are appended to this query at runtime.

**Score mapping**: cosine similarity is clamped to [0, 1] and mapped to the 1–10 scale (`similarity * 9 + 1`), which keeps the Supabase schema unchanged. If embedding fails, every paper gets a neutral 5.0 and tiering still runs.

**Tiering**: the pipeline sorts all scored papers by score descending and takes the top `TOP_N_DEEP_DIVE` (default 10) as `"deep_dive"`. Everything else is `"summary"`. There is no per-source or per-category quota. The scorer's own `top_n` (from `TOP_N_THRESHOLD`) only sets the tier labels it returns, and the pipeline ignores them.

### Transcript Generator

**File:** [transcript_generator.py](transcript_generator.py)
**Class:** `OpenRouterTranscriptGenerator` (implements `TranscriptGenerator`)

Generates the final podcast transcript using OpenRouter calls (through the shared `OpenRouterClient`), up to `DEFAULT_LLM_CONCURRENCY` (4) at a time via [concurrency.py](concurrency.py), all under the shared rate limiter. Results are reassembled in input order, so each section keeps its own URL marker:

**Deep-dive papers** — each paper gets its **own individual LLM call** with the full paper text, producing a thorough standalone narration segment. Each section is prefixed with a machine-readable HTML comment:

```
<!-- WIKI_SOURCE_URL: https://arxiv.org/abs/2501.12345 -->
```

This marker lets the wiki ingestion engine reliably associate the original paper URL with the concepts it extracts, without asking the LLM to re-discover URLs from prose text.

**Summary papers** — not passed to the transcript generator, so they are never narrated. They are sent only as `tier: "summary"` metadata to Supabase for the Research Review frontend.

**No Interrogator quiz:** the old LLM-generated "Interrogator" Q&A episode was removed. Instead, `pipeline.py` appends a deterministic `=== TODAY'S TRIAGE ===` recap built by [triage_preview.py](triage_preview.py) (`build_triage_preview`, no LLM call) that lists each deep-dive title and hook and points the listener at the Research Triage page. It is omitted when no triage cards were produced.

**Shared rate limiter:** [rate_limiter.py](rate_limiter.py) holds `RateLimiter` (sliding 60 s window, 20 requests/minute to match OpenRouter's free-model limit, plus a coarse 1M tokens/minute guard; OpenRouter documents no token limit). `run_research_pipeline.py` builds one instance and hands it to both `OpenRouterTranscriptGenerator` and `OpenRouterTriageGenerator` so their combined calls stay under the limit.

### Triage Generator

**File:** [triage_generator.py](triage_generator.py)
**Class:** `OpenRouterTriageGenerator` (implements `TriageGenerator`)

Produces the data behind the Research Triage page, always through the shared `OpenRouterClient`. Every failure is logged and non-fatal: a paper that fails simply has no card/hook, and triage errors never block the transcript or the Supabase push.

- `generate_cards(deep_dive)` — one call per deep-dive paper ([prompts/triage_card_system.txt](prompts/triage_card_system.txt)). Returns `{url: card}` where a card is `{"hook", "focus_tags", "problem", "mechanism", "tradeoffs": {"latency_cost", "failure_modes", "data_requirements"}, "so_what", "exec_takeaway", "hype_check"}`.
- `focus_tags` are restricted to `models.FOCUS_TAGS` (`agentic_engineering`, `llm_vlm_evaluation`, `supply_chain_ai`, `cv_vlm_ocr`); unknown tags are dropped. Responses are parsed defensively (code fences stripped, required keys validated).

### LLM Clients (OpenRouter first, Gemini fallback)

**Files:** [openrouter_client.py](openrouter_client.py) (primary), [llm_clients.py](llm_clients.py) (Gemini fallback + wrapper)
**Interface:** anything with `generate(user_prompt, system_prompt=None, response_format=None)` (`interfaces.LLMClient`)

Every LLM call in the pipeline (transcripts, triage cards, preference-profile interest extraction, and wiki ingestion when `--llm-wiki` is used) goes through one shared object built by `llm_clients.build_llm_client`. `run_research_pipeline.py` builds **one** client and **one** `RateLimiter` and injects the client into `OpenRouterTranscriptGenerator`, `OpenRouterTriageGenerator` and `PreferenceProfileManager(llm_client=...)`, and the limiter into the two generators only (preference extraction is one call per run and is not rate-limited). The primary model is `OPENROUTER_MODEL` from config.

**Retries:** up to 4 attempts with jittered exponential back-off (5 s base, capped at 60 s) for 429/5xx responses, network errors, 120 s request timeouts, and empty 200 responses (no choices or empty content). A server-supplied `Retry-After` header (delta-seconds or HTTP-date) is honoured, clamped to the same 60 s cap. Non-retryable HTTP errors (e.g. 400/401/404) raise immediately.

**Gemini fallback:** `FallbackLLMClient` wraps the OpenRouter client. If a call still fails after OpenRouter's retries, or OpenRouter rejects it outright (for example a context-size error from a small random model), the same call is retried once on Gemini via `GeminiFallbackClient` (model `gemini-flash-latest` by default, a Google alias that moves to the newest Flash release and may point at a preview build; set `[Gemini] FALLBACK_MODEL` to pin a stable ID). The Gemini call has its own 120 s timeout and up to 4 attempts on 5xx/network/timeout/empty replies; 4xx errors (bad key, quota) are not retried. `response_format` is ignored on Gemini, so callers still validate output. Gemini is optional: with no `[Gemini] API_KEY` the client is OpenRouter-only. If both providers fail the exception propagates; triage swallows it per paper (that paper simply has no card/hook), the transcript step does not.

**Rate limits:** OpenRouter's free models allow 20 requests/minute, enforced by `RateLimiter`. Free accounts also have a daily cap of 50 requests/day, or 1,000/day once the account has purchased about 10 credits. A full daily run can approach the lower cap, so check your account tier.

**`openrouter/free` is a random model:** the free router resolves each request to a random model from the free models that support the features the request needs, so output quality and context size vary run to run. Pin a specific model ID in `OPENROUTER_MODEL` for consistency.

**Wiki ingestion:** the opt-in `--llm-wiki` / `ingest_transcript` path uses the same injected client (`WikiIngestionEngine` takes an `llm_client`). The default `archive_raw_summary` path makes no LLM calls at all.

**Structured JSON outputs (wiki engine):** the section analyzer, classifier, concept extractor, and linter request OpenRouter [structured outputs](https://openrouter.ai/docs/features/structured-outputs) via `response_format` with a `json_schema` derived from Pydantic models (the single source of truth for both the schema and response validation). Responses are validated against those models; fields that fail validation are skipped or fall back rather than corrupting a page. If a response is empty or unparseable, the call is retried once through the shared client (which may land on a different free model, then on the Gemini fallback) (code fences and surrounding prose are also tolerated) before the call gives up and logs the raw snippet — so a malformed reply is retried instead of silently dropped.

### Feedback System

**File:** [feedback.py](feedback.py)
**Classes:** `PreferenceProfileManager` (implements `FeedbackStore`), `FeedbackClient`

Implements a **cumulative learning loop** that improves paper scoring over time based on implicit user behavior:

**`FeedbackClient`** — queries the Supabase edge function for papers the user clicked on in the Research Review frontend over the last 30 days. Clicking a paper signals "I was interested enough to investigate" — low friction, no explicit rating needed.

**`PreferenceProfileManager`** — manages a local JSON file (`preference_profile.json`) that evolves over time:
- Stores up to **50 example papers** (most recent kept when cap exceeded)
- Uses the shared **OpenRouter client** to extract 1-3 broad interest patterns from newly clicked papers
- Deduplicates learned interests
- Formats the profile as a natural language string that is appended to the scorer's interest query

**Profile format example:**
> The user has previously shown interest in papers like: "Paper A", "Paper B", "Paper C". Patterns noticed: multi-agent coordination, temporal graph networks. Prioritize papers similar to these.

### Pipeline Orchestrator

**File:** [pipeline.py](pipeline.py)
**Class:** `ResearchPaperPipeline`

Wires all components together and executes the 10-step pipeline:

1. **Idempotency check** — skips if output file already exists for the date
2. **Load preference profile** — fetches recent click feedback, updates profile
3. **Parse emails** — extracts paper references from Gmail (both sources)
4. **Deduplicate** — removes papers seen in the past 14 days
5. **Score all papers together** — one ranking across HuggingFace and Arxiv
6. **Select top N** — the top `TOP_N_DEEP_DIVE` become deep-dives; the rest become summary
7. **Download content** — fetches PDFs/HTML for deep-dive papers; demotes failures to summary
8. **Generate transcript** — narrates the deep-dive papers only
9. **Save transcript** — writes to `raw_content/research_digest_{date}.txt`
10. **Push metadata** — sends paper metadata JSON (deep-dive and summary) to Supabase for the frontend

**Global ranking**: papers from both sources compete on the same score. There is no per-source or per-category quota, so one source or category can fill every deep-dive slot if its papers score highest.

---

## Data Models

**File:** [models.py](models.py)

| Model | Purpose | Key Fields |
|-------|---------|------------|
| `PaperReference` | Extracted from email — lightweight metadata | `url`, `title`, `abstract`, `source` ("arxiv" \| "huggingface"), `category` |
| `PaperContent` | After downloading — includes full text | `url`, `title`, `abstract`, `full_text`, `source` |
| `ScoredPaper` | After scoring — includes tier assignment | `paper` (PaperReference), `score`, `tier` ("deep_dive" \| "summary"), `reasoning` |

All models are Python `dataclass` objects for clean, immutable data passing between pipeline stages.

---

## Prompts

Located in the [prompts/](prompts/) directory:

### `narrator_system.txt`
System prompt for the narration model when generating deep-dive segments. Instructs the model to act as a knowledgeable AI researcher narrating for a data scientist audience. Defines a 5-part structure: introduction → methodology → results → implications → transition.

### `interest_profile.txt`
Interest query used by the active `EmbeddingPaperScorer`. Lists the topics that raise a paper's rank: AI agents and agentic systems, optimization, and computer vision / video AI (object detection, OCR, video understanding, retail shelf monitoring). Learned preferences are appended at runtime.

---

## Configuration

All configuration lives in `config.ini` (one directory up, in `src/audiobooks/`):

```ini
[WebApp]
API_URL = https://your-project.supabase.co/functions/v1
API_KEY = your-supabase-key

[Gmail]
CREDENTIALS_FILE = credentials.json   # OAuth client from Google Cloud Console
TOKEN_FILE = token.json                # Auto-created after first auth

[OpenRouter]                              # Required: the primary LLM provider (missing section -> error and exit)
OPENROUTER_API_KEY = your-openrouter-key
OPENROUTER_MODEL = openrouter/free        # Random free model per request; pin a model ID for consistency

[Gemini]                                  # Optional: fallback used only when OpenRouter fails
API_KEY = your-gemini-api-key
FALLBACK_MODEL = gemini-flash-latest      # Optional; this is the default

[Scoring]
MODEL_NAME = all-MiniLM-L6-v2             # Sentence-transformers model used for paper scoring

[ResearchPapers]
ARXIV_SENDERS = no-reply@arxiv.org
HUGGINGFACE_SENDERS = daily_papers_digest@notifications.huggingface.co
TOP_N_THRESHOLD = 10                      # Sets the scorer's own tier labels only; pipeline ignores them
TOP_N_DEEP_DIVE = 10                      # Papers narrated per day, ranked across all sources
ARXIV_DELAY_SECONDS = 3
```

In CI, this file is rebuilt from the `CONFIG_INI` secret, so change values there as well.

### Gmail Setup

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/)
2. Enable the Gmail API
3. Create OAuth 2.0 credentials (Desktop application type)
4. Download the credentials file as `credentials.json` and place it in `src/audiobooks/`
5. On first run, a browser window will open for authentication. The resulting `token.json` is saved automatically

**Required scope:** `https://www.googleapis.com/auth/gmail.modify`

---

## Usage

Run from the `src/audiobooks/` directory with the Python virtual environment activated:

### Single Date

```bash
python -m research_papers.run_research_pipeline --date 2026-03-19
```

### Date Range

```bash
python -m research_papers.run_research_pipeline --start-date 2026-03-15 --end-date 2026-03-19
```

### Default (Backfill Since Last Upload)

```bash
python -m research_papers.run_research_pipeline
```

Designed for daily cron job / scheduled task usage.

**Normally this branch never runs.** `pipeline.py` resolves the date window once per run and passes it to every stage as `--start-date`/`--end-date`, so the stages cannot disagree about which days to process. This is the fallback for running the script by hand, or for when the orchestrator could not reach the API.

With no date flags, `date_range.resolve_default_dates` queries `{API_URL}/audiobooks` for the most recent date embedded in an audiobook title and processes every day from the day after that through yesterday — the same window `generate_audiobook.py` uses. It returns nothing when that watermark is already current, and falls back to yesterday only if the API is unreachable or has no dated audiobooks.

This matters because the two stages must agree on the date set. `generate_audiobook.py` has always backfilled; when this script only ever ran for yesterday, a missed day (server down, failed run, CI outage) left a permanent hole: the audiobook for that day still got built, just without its research digest folded in.

Re-processing an already-done day is cheap — `pipeline.run()` short-circuits on an existing `raw_content/research_digest_{date}.txt`.

The lookback is capped by `--max-backfill-days` (default 14, matching `dedup.py`'s rolling window — past that, `seen_papers.csv` no longer holds the state that keeps a backfill from re-processing old papers as new). Pass `0` to disable the cap, or use `--start-date` to reach further back explicitly.

The implementation lives in [`date_range.py`](../date_range.py) — one level up, in `src/audiobooks/`, because it is shared with `generate_audiobook.py`.

### Wiki Archiving (separate step)

`run_research_pipeline.py` no longer triggers wiki ingestion itself — that's a standalone step, `run_wiki_ingestion.py`, run afterwards (in `pipeline.py`, non-fatally, after the audiobook is already generated and uploaded):

```bash
python research_papers/run_wiki_ingestion.py --date 2026-03-19
python research_papers/run_wiki_ingestion.py --start-date 2026-03-15 --end-date 2026-03-19
python research_papers/run_wiki_ingestion.py                          # every recent digest on disk
```

As with `run_research_pipeline.py`, `pipeline.py` normally passes an explicit `--start-date`/`--end-date`. Run by hand with no date flags, it archives **every `raw_content/research_digest_*.txt` within `--max-backfill-days` of yesterday** (`date_range.resolve_transcript_dates`), so days backfilled by `run_research_pipeline.py` still make it into the wiki. Dates already archived are skipped in the loop.

It deliberately does *not* reuse the audiobook watermark that `run_research_pipeline.py` keys off. This step runs last, after `generate_audiobook.py` has already uploaded the backfilled days — so by the time it looks, the watermark has advanced past exactly the dates it still needs to archive. The transcripts on disk are the honest signal.

By default this just archives the day's transcript verbatim into `wiki/raw_summary/` (`WikiIngestionEngine.archive_raw_summary` — no LLM calls). Pass `--llm-wiki` to opt into the older, slower full pipeline (`WikiIngestionEngine.ingest_transcript`, one classify+extract LLM call per section, described under [Ingesting a New Transcript into the Wiki](#ingesting-a-new-transcript-into-the-wiki) below) — that path was previously the single biggest contributor to multi-hour pipeline runs, so it's opt-in rather than default.

---

## Output

### Transcript File

Written to `src/audiobooks/raw_content/research_digest_{YYYY-MM-DD}.txt`

The transcript contains:
1. **Deep-dive segments** — one per paper, each a thorough narration covering problem, methodology, results, and implications
2. **Summary section** — grouped by Arxiv category with TTS-friendly headings, listing remaining papers with title and abstract
3. **Triage preview** — a short `=== TODAY'S TRIAGE ===` recap (deep-dive titles + hooks, focus-tag tally), only when triage cards were generated

### Supabase Metadata

A JSON payload is POSTed to the `/research-papers` edge function containing:
```json
{
  "date": "2026-03-19",
  "papers": [
    {
      "url": "https://arxiv.org/abs/2603.12345",
      "title": "Paper Title",
      "abstract": "Paper abstract...",
      "score": 10,
      "tier": "deep_dive",
      "source": "arxiv",
      "clicked": false
    }
  ]
}
```

Triage adds optional fields, omitted when unavailable: `card` (see Triage Generator) on deep-dive papers only, plus `hook` and `focus_tags` on those papers, copied from the card.

This feeds the Research Review frontend page where users can browse papers and implicitly provide feedback via clicks.

### Logs

Detailed logs are written to both `research_pipeline.log` and stdout, covering every pipeline stage with paper counts, scoring results, batch job status, and error details.

---

## Feedback Loop

The system learns from user behavior over time:

```
Day 1: Score papers with base interests only
         ↓
Day 1: User clicks 3 papers on Research Review page
         ↓
Day 2: FeedbackClient fetches clicked papers from Supabase
         ↓
Day 2: PreferenceProfileManager uses OpenRouter to extract interest patterns
         ↓
Day 2: Updated preference profile appended to the scorer's interest query
         ↓
Day 2: Scoring now reflects both base interests AND learned preferences
         ↓
        ... cycle continues, profile grows cumulatively ...
```

The preference profile is stored locally at `preference_profile.json` and caps at 50 example papers to prevent unbounded growth.

---

## Design Principles

- **SOLID Architecture**: abstract interfaces → concrete implementations → dependency injection → testable components
- **TDD**: all components have comprehensive test suites with mocked external APIs
- **Idempotency**: re-running for the same date is a no-op if the output file exists
- **Graceful degradation**: API failures, download errors, and malformed emails are all handled — the pipeline continues with whatever papers it can process
- **Rate limit respect**: configurable delays between Arxiv requests (default 3s)
- **Cost optimization**: local embedding scoring makes no API calls; OpenRouter is used only for transcript generation, triage, and preference extraction
- **Global ranking**: top-N selection happens across all sources and categories in one ranking

---

## Testing

The test suite lives in [tests/](tests/) and covers every component with unit tests using mocked external dependencies.

```bash
# Run all tests from the research_papers directory
pytest tests/ -v

# Run tests for a specific component
pytest tests/test_email_parser.py -v
pytest tests/test_paper_downloader.py -v
pytest tests/test_paper_scorer.py -v
pytest tests/test_transcript_generator.py -v
pytest tests/test_pipeline.py -v
pytest tests/test_feedback.py -v
```

| Test File | Coverage |
|-----------|----------|
| `test_email_parser.py` | Arxiv HTML + plain-text parsing, HuggingFace parsing, category extraction, deduplication, edge cases |
| `test_paper_downloader.py` | Arxiv PDF extraction, HuggingFace page extraction, text cleaning, rate limiting, size limits, error handling |
| `test_paper_scorer.py` | Embedding scorer: similarity-to-score mapping, tiering, sort order, preference profile appended to the interest query, empty input, neutral-score fallback on model errors (MagicMock stubs for optional deps) |
| `test_transcript_generator.py` | Prompt construction, per-paper generation, batch mode, summary text assembly, category grouping |
| `test_pipeline.py` | Full end-to-end orchestration, global top-N selection, idempotency, Supabase metadata push, error scenarios |
| `test_feedback.py` | Profile loading/writing, interest extraction, growth capping, FeedbackClient API calls |
| `test_openrouter_client.py` | `Retry-After` parsing, retry/back-off on 429/5xx, timeouts and empty responses, immediate failure on non-retryable errors, request payload shape |
| `test_llm_clients.py` | `FallbackLLMClient` (primary success, fallback on any primary failure, no-fallback re-raise), `GeminiFallbackClient` (timeout, retries, 4xx not retried, payload), `build_llm_client`, and an OpenRouter-rejects → Gemini-answers end-to-end case |
| `test_run_wiki_ingestion.py` | `run_wiki_ingestion.py` CLI: default no-LLM archive path (idempotency skip, date-range iteration, per-date failure isolation), opt-in `--llm-wiki` path, correct done-marker per mode |
| `test_wiki_classifier.py` | Section classification, `split_transcript_into_sections`, `extract_source_urls_from_section` (arXiv/HF markers, deduplication, malformed markers) |
| `test_wiki_ingestion.py` | Source page creation, concept extraction, upsert, index rebuild, auto-commit, WIKI_SOURCE_URL marker preservation in concept frontmatter, combined section analysis (single call per section, legacy two-call path, parallel ordering, per-section failure isolation), `llm_merge_updates` behaviour, `archive_raw_summary` (verbatim write, frontmatter, never calls the LLM, auto-commit gating) |
| `test_wiki_e2e.py` | Full ingestion pipeline, index rebuild, search, query save/find, lint |
| `test_wiki_git_hooks.py` | WikiGitManager auto-commit on new/modified files, change detection |
| `test_wiki_mcp_server.py` | Tool listing, `wiki_search`, `wiki_get_page`, `wiki_list_pages`, `wiki_save_query`, dispatch/error resilience |
| `test_wiki_linter.py` | Orphan detection, contradiction finding, implicit concept extraction, lint report, auto-commit |
| `test_wiki_query_saver.py` | Query save, YAML frontmatter, naming, collision handling, index rebuild |
| `test_wiki_search.py` | BM25 fallback search, relevance ranking, qmd availability detection |

---

---

## LLM Wiki & MCP Server

The wiki pipeline transforms daily transcripts into a versioned knowledge base and exposes it to LLM agents (GitHub Copilot, Claude Desktop, etc.) via a local MCP (Model Context Protocol) server.

### Wiki Structure

```
wiki/
├── index.md          # Auto-rebuilt on every ingestion run
├── raw_summary/      # Default: verbatim daily transcript archive (no LLM), from run_wiki_ingestion.py
├── sources/          # One page per daily transcript (--llm-wiki path only)
├── concepts/         # Synthesized concept pages, upserted, never overwritten (--llm-wiki path only)
└── queries/          # Saved Q&A exchanges
```

### MCP Tools Available to Agents

| Tool | What it does |
|------|-------------|
| `wiki_search` | Hybrid BM25+semantic search over all wiki pages |
| `wiki_get_page` | Read full Markdown content of a specific page |
| `wiki_list_pages` | List all pages, optionally filtered by type (`concept`, `source`, `query-result`) |
| `wiki_save_query` | Persist a Q&A exchange to `wiki/queries/` so it survives beyond the chat session |

---

### Installation

Install the MCP Python SDK (one-time):

```powershell
cd src\audiobooks
pip install "mcp<2.0.0"
```

Pinned below 2.0 because that release renamed `McpError` to `MCPError` and changed its constructor signature; `wiki_engine/mcp_server.py` targets the 1.x API (verified against 1.29.0). See `requirements.txt`.

---

### Smoke Testing the MCP Server

#### 1. Unit tests (no server process needed)

```powershell
cd src\audiobooks\research_papers
python -m pytest tests/test_wiki_mcp_server.py -v
```

All 19 tests exercise the tool handlers in isolation with mocked dependencies — no real wiki files or network calls required.

#### 2. JSON-RPC smoke test (raw stdio)

Verify the server starts and responds to a `tools/list` request:

```powershell
cd src\audiobooks\research_papers
python tests/smoke_test_mcp_server.py
```

A valid response looks like:
```
OK — server returned 4 tool(s):
  • wiki_search
  • wiki_get_page
  • wiki_list_pages
  • wiki_save_query
```

> **Note:** The MCP protocol requires an `initialize` → `notifications/initialized` handshake
> before any tool calls. Piping a bare `tools/list` message directly to the server will fail
> with *"Received request before initialization was complete"* — the helper script above
> performs the full handshake automatically.

#### 3. MCP Inspector (browser UI — recommended)

The inspector lets you call each tool manually and inspect inputs/outputs:

```powershell
# One-time install
npm install -g @modelcontextprotocol/inspector

# Launch — opens a browser tab automatically
npx @modelcontextprotocol/inspector python -m wiki_engine.mcp_server
```

From the browser UI you can:
- Click **List Tools** to confirm all 4 tools appear
- Enter a query and call `wiki_search` directly
- Browse pages via `wiki_list_pages`
- Read a specific page via `wiki_get_page`

---

### Running in Production (VS Code Copilot)

The `.vscode/mcp.json` file at the project root registers the server with VS Code automatically.

1. Open the workspace in VS Code
2. Open the **GitHub Copilot Chat** panel
3. Click the **Tools** icon (plug icon) in the chat input bar — you should see `llm-wiki` listed with all 4 tools
4. In a chat, ask Copilot to use the tools, e.g.:
   - *"Search the wiki for information about attention mechanisms"*
   - *"List all concept pages in the wiki"*
   - *"Save this answer about LoRA to the wiki"*

The server process is started automatically by VS Code when a tool call is needed and shut down when the session ends. No manual process management required.

#### Running in Production (Claude Desktop)

Add this block to your `claude_desktop_config.json` (`%APPDATA%\Claude\claude_desktop_config.json` on Windows):

```json
{
  "mcpServers": {
    "llm-wiki": {
      "command": "python",
      "args": ["-m", "wiki_engine.mcp_server"],
      "cwd": "src\\audiobooks\\research_papers"
    }
  }
}
```

Restart Claude Desktop and the wiki tools will appear in the tool palette.

---

### Ingesting a New Transcript into the Wiki

This is the opt-in full LLM pipeline (`--llm-wiki` on `run_wiki_ingestion.py`, or call it directly as below). The default, no-LLM path used by the daily pipeline is `WikiIngestionEngine.archive_raw_summary()`, which writes the transcript verbatim to `wiki/raw_summary/digest_{date}.md` with no LLM calls — see [Wiki Archiving](#wiki-archiving-separate-step) above.

```powershell
cd src\audiobooks\research_papers
python -c "
from wiki_engine.ingestion import WikiIngestionEngine
p = WikiIngestionEngine(wiki_dir='wiki', auto_commit=True)
p.ingest_transcript('raw_content/research_digest_2026-04-20.txt', '2026-04-20')
"
```

After ingestion, `wiki/index.md` is rebuilt and a git commit is created automatically if `auto_commit=True`.

**Combined section analysis (default):** with `combined_analysis=True` (the default), classification and concept extraction for a section happen in a **single** LLM call against `prompts/analyze_section_system.txt`, halving the number of requests per transcript. Set `combined_analysis=False` to fall back to the two-call path (`classify_system.txt` then `extract_concepts_system.txt`).

**Parallel sections:** sections are analyzed through a thread pool of `max_workers` threads (default 4); pass `max_workers=1` to run sequentially with no executor. Results keep their original section order, a failure in one section is isolated (that section becomes `Other`/`Unclassified` with no concepts), and concept-page upserts always run sequentially so two threads can never write the same slug.

**Concept merges:** updating an existing concept page appends a new dated section by default. Pass `llm_merge_updates=True` to instead have the LLM rewrite the page using `prompts/update_concept_system.txt`.

**Source URL injection (Python-side, no LLM):** `ingest_transcript` parses `<!-- WIKI_SOURCE_URL: ... -->` markers embedded by the transcript generator and injects the original arXiv / Hugging Face URLs directly into concept page `sources:` frontmatter. This guarantees reliable URL provenance — the LLM is only involved in concept extraction, not URL retrieval.

---

## Dependencies

Core Python packages (see `requirements.txt` in parent directory):

| Package | Purpose |
|---------|---------|
| `pydantic` | Structured-output schemas + response validation for the wiki engine |
| `pymupdf` | PDF text extraction for Arxiv papers |
| `beautifulsoup4` | HTML parsing for emails and HuggingFace pages |
| `requests` | HTTP calls for paper downloads and Supabase API |
| `httpx` | HTTP client for OpenRouter LLM calls (`openrouter_client.py`) |
| `google-genai` | Gemini SDK, used only by the fallback client (`llm_clients.py`) |
| `google-api-python-client` | Gmail API access |
| `google-auth-oauthlib` | Gmail OAuth authentication |
| `mcp` (`<2.0.0`) | MCP stdio server SDK for `wiki_engine/mcp_server.py` |
| `pytest` | Test framework |

---

## Project Structure

```
research_papers/
├── __init__.py                  # Package marker
├── interfaces.py                # Abstract base classes (PaperSource, ContentExtractor, etc.)
├── models.py                    # Data classes (PaperReference, PaperContent, ScoredPaper)
├── email_parser.py              # Gmail → paper references (Arxiv + HuggingFace)
├── paper_downloader.py          # PDF/HTML → full text extraction
├── paper_scorer.py              # Embedding relevance scoring
├── transcript_generator.py      # OpenRouter podcast narration
├── triage_generator.py          # OpenRouter triage cards (non-fatal)
├── triage_preview.py            # Deterministic spoken triage recap
├── rate_limiter.py              # Shared RPM/TPM sliding-window limiter
├── concurrency.py               # Bounded thread pool for LLM calls (run_concurrently)
├── openrouter_client.py         # OpenRouterClient: primary LLM client (retries, Retry-After, timeouts)
├── llm_clients.py               # GeminiFallbackClient + FallbackLLMClient + build_llm_client
├── feedback.py                  # Preference profile management + Supabase feedback client
├── pipeline.py                  # Pipeline orchestrator (wires everything together)
├── run_research_pipeline.py     # CLI entry point (config loading, Gmail auth, arg parsing)
├── run_wiki_ingestion.py        # Standalone CLI: archives transcripts into the wiki (default no-LLM; --llm-wiki opt-in)
├── PLAN.md                      # Original implementation plan and design decisions
├── README.md                    # This file
├── prompts/
│   ├── narrator_system.txt      # System prompt for deep-dive narration
│   └── interest_profile.txt     # Interest query for the embedding scorer
├── wiki_engine/
│   ├── __init__.py
│   ├── classifier.py        # Section classification + extract_source_urls_from_section
│   ├── ingestion.py         # WikiIngestionEngine (transcript → concept/source pages)
│   ├── index_builder.py     # Rebuilds wiki/index.md
│   ├── git_hooks.py         # WikiGitManager (auto-commit wiki changes)
│   ├── linter.py            # Orphan/contradiction/implicit-concept detection
│   ├── models.py            # WikiPageMeta, ExtractedConcept, ClassifiedSection
│   ├── mcp_server.py        # MCP stdio server (4 tools)
│   ├── query_saver.py       # Saves Q&A exchanges to wiki/queries/
│   ├── search.py            # BM25 + qmd hybrid search
│   ├── utils.py             # load_prompt, slugify, format_page
│   └── prompts/
│       ├── analyze_section_system.txt
│       ├── extract_concepts_system.txt
│       └── update_concept_system.txt
└── tests/
    ├── __init__.py
    ├── conftest.py              # sys.path setup; pytest_configure stubs for optional deps; autouse dedup CSV isolation
    ├── test_email_parser.py
    ├── test_paper_downloader.py
    ├── test_paper_scorer.py
    ├── test_transcript_generator.py
    ├── test_pipeline.py
    ├── test_feedback.py
    ├── test_openrouter_client.py
    ├── test_llm_clients.py
    ├── test_run_wiki_ingestion.py
    ├── test_wiki_classifier.py
    ├── test_wiki_ingestion.py
    ├── test_wiki_e2e.py
    ├── test_wiki_git_hooks.py
    ├── test_wiki_mcp_server.py
    ├── test_wiki_linter.py
    ├── test_wiki_query_saver.py
    └── test_wiki_search.py
```
