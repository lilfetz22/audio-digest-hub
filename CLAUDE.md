# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

A monorepo with three loosely-coupled subsystems that together turn email newsletters and research-paper digests into a daily audiobook:

1. **Python pipeline** (`src/audiobooks/`) — runs headless (GitHub Actions / cron), reads Gmail, generates a transcript, synthesizes MP3 with Kokoro TTS, uploads to the backend.
2. **Supabase backend** (`supabase/`) — Postgres + storage + Deno edge functions that the Python pipeline POSTs to and the frontend reads from.
3. **React frontend** (`src/` outside `audiobooks/`) — Vite + TypeScript + shadcn/ui player and dashboard.

The Python side is the center of gravity; the frontend is mostly a consumer of what the pipeline produces.

**Python is pinned to 3.12 — this is a hard ceiling, not a lag.** `kokoro`/`misaki` (the TTS engine) declare `requires-python <3.13` and have no 3.13+ release; the fix is merged upstream but unreleased with no maintainer response. `curated-tokenizers`, reached via `misaki[en]`, ships cp312 wheels max and was abandoned in 2024. Do not attempt 3.13/3.14 without re-verifying both of those first. (`scripts/install-python-deps.sh` removes `curated-tokenizers` only *after* `pip install -r requirements.txt` has resolved and installed it, and it is still pulled in via `misaki[en]` during that install — so on 3.13+ it must still install (or be excluded, e.g. by installing `misaki` deps without `spacy-curated-transformers`) before the `kokoro`/`misaki` `requires-python` cap becomes the only blocker.)

**Install Python deps in CI with `scripts/install-python-deps.sh`, not a bare `pip install -r`.** `torch` is deliberately unpinned. `misaki[en]` drags in `spacy-curated-transformers` → `curated-transformers`, which Kokoro never uses but spaCy imports whenever *any* pipeline loads; it calls `@torch.jit.script` at import, which torch 2.16 removed, so TTS died with `module 'torch.jit' has no attribute 'script'` (and silently skipped the 2026-12-16 audiobook). The script uninstalls those three packages and smoke-tests the spaCy plugin import so a regression fails the install step, not 15 minutes into a run. `torchaudio` is not installed — nothing imports it. If a future torch release breaks something else, fix the cause in that script rather than pinning torch.

## Commands

### Frontend

```bash
npm run dev          # Vite dev server
npm run build        # production build
npm run lint         # eslint (the only frontend check — there is no JS test suite)
```

### Python pipeline

Run from the repo root with the venv at `src/audiobooks/.venv` (or `audiogeneratorvenv`); `pipeline.py` locates the interpreter itself.

```bash
python pipeline.py                          # full daily run (research pipeline → audiobook)
python pipeline.py --skip-cleanup           # skip the Friday-only cleanup steps
python pipeline.py --reset-latest-research-day   # maintenance: drop the newest day from seen_papers.csv and exit
```

Individual stages:

```bash
python src/audiobooks/research_papers/run_research_pipeline.py --date 2026-03-19
python src/audiobooks/generate_audiobook.py --start-date 2026-03-15 --end-date 2026-03-19
python src/audiobooks/generate_audiobook.py --reauth   # force Google OAuth, rewrite token.json, exit
python src/audiobooks/generate_tts_audio.py path/to/digest.txt --voice af_heart --workers 4
python src/audiobooks/research_papers/run_wiki_ingestion.py --date 2026-03-19   # default: no-LLM verbatim archive
python src/audiobooks/upload_mp3.py "C:\path\to\file.mp3"   # manual upload, auto-splits >35 MB
python src/audiobooks/tts_on_demand.py --job-id <uuid>      # process a user-submitted TTS job (triggered by CI)
```

**Date selection lives in one place: `src/audiobooks/date_range.py`.** `pipeline.py` runs it once as a subprocess before any stage, then passes the resolved window to all three stages as `--start-date`/`--end-date`, so they cannot disagree. Standalone, each stage falls back to its own default from the same module. See "Which days get processed" below. `generate_tts_audio.py --workers` controls how many worker processes synthesize TTS chunks in parallel (default `min(cpu_count, 4)`; pass `1` for the original sequential path).

**TTS on-demand:** the `tts_on_demand.py` script processes user-submitted pasted-text TTS jobs. It fetches job input from the `/tts-jobs` API, synthesizes with `generate_audio_from_text()` (same Kokoro pipeline as the daily digest), reports progress back to the API as it goes, and uploads the MP3 to `/audiobooks` so it appears in the library. Triggered by `.github/workflows/tts-on-demand.yml` when a job is created.

### Python tests

There is no pytest config file — rely on default discovery. Test files use both `test_*.py` (research_papers) and `*_test.py` (top-level audiobooks) naming.

```bash
cd src/audiobooks && python -m pytest                       # everything
cd src/audiobooks && python -m pytest generate_audiobook_test.py -v
cd src/audiobooks/research_papers && pytest tests/ -v
cd src/audiobooks/research_papers && pytest tests/test_pipeline.py -v
cd src/audiobooks/research_papers && pytest tests/test_pipeline.py::TestName::test_case -v
python -m pytest pipeline_test.py                            # root orchestrator (not under src/)
```

`pipeline_test.py` sits at the repo root next to the orchestrator it tests, so neither of the two `cd`-based commands above collects it — run it explicitly. It only needs `pytest` + `pytest-mock`, since `pipeline.py` imports nothing outside the stdlib.

`research_papers/tests/conftest.py` inserts `research_papers/` and `src/audiobooks/` into `sys.path` and stubs `sentence_transformers` and `pymupdf` in `pytest_configure`, so tests run without those heavy deps installed. If you add a module that imports a heavy optional dep at import time, add a stub there or collection will break. It also installs an autouse fixture that repoints `dedup._csv_path()` at a temp file, so no test can rewrite the committed `seen_papers.csv`.

### Supabase

Schema is managed **remote-first** (see `workflow_for_new_features.md`): make changes in the Supabase dashboard, download them as a migration file into `supabase/migrations/`, then regenerate types:

```bash
npx supabase gen types typescript --project-id fpflgstvoztlbmowvpeo > src/integrations/supabase/types.ts
```

Do not author migrations locally and push them up.

**One deliberate exception: `20261202120000_paper_triage.sql`.** The Research Triage tables (`paper_triage`, `research_themes`, `paper_triage_themes`) were written by hand because the Supabase CLI can't be installed on the dev machine, so the file was authored locally and then run in the dashboard SQL editor. It is idempotent (`if not exists` / `drop policy if exists`), so re-running it is safe. For the same reason the three tables in `src/integrations/supabase/types.ts` were **hand-added** rather than generated; the next `supabase gen types` run on a machine that has the CLI will overwrite them with the same shape.

## Architecture

### Daily data flow

```
Gmail ──┬─ arxiv/HF digest emails ─→ research_papers pipeline ─→ raw_content/research_digest_{date}.txt
        │                                     └─→ paper metadata (+ triage cards) POST → Supabase /research-papers
        └─ newsletter emails ────────────────────────┐
                                                     ▼
                              generate_audiobook.py: emails + raw_content/*.txt for the date
                                                     ▼
                              generate_tts_audio.py (Kokoro, CPU, 24 kHz) → archive_mp3/*.mp3
                                                     ▼
                              upload → Supabase /audiobooks edge function → storage + DB
                                                     ▼
                              React player (chapters = one text block per source)

raw_content/research_digest_{date}.txt ──→ run_wiki_ingestion.py (last, non-fatal) ──→ wiki/raw_summary/*.md
```

`pipeline.py` runs `run_wiki_ingestion.py` as its last step, after the audiobook is already generated and uploaded, and never lets it fail the run (see `run_step(..., fatal=False)`). By default it just archives the day's transcript verbatim into `wiki/raw_summary/` — no LLM calls. The old LLM classify+extract pipeline (concept pages under `wiki/concepts/`) is opt-in via `--llm-wiki`.

The two Python stages communicate through the **filesystem**, not function calls: the research pipeline writes `src/audiobooks/raw_content/research_digest_{date}.txt`, and `generate_audiobook.py` picks up any `raw_content/` file whose filename carries that date and concatenates it with the day's newsletter emails. That directory is gitignored, with one exception: if a run fails after research finished, the workflow's "Persist research state" step commits that day's `research_digest_*.txt` as a pending digest so a rerun skips research, and the next successful run removes it again. It lives in git, never in the Actions cache.

### Which days get processed

**All date selection lives in `src/audiobooks/date_range.py`, and `pipeline.py` resolves the window exactly once per run.** Because the stages hand work to each other through dated filenames, they have to agree on the date set — and when they each decided for themselves, they didn't. `generate_audiobook.py` backfilled from the last upload while the research stage only ever did yesterday, so a missed run (server down, CI outage) permanently produced an audiobook with no research digest folded into it.

`pipeline.py` shells out to `python src/audiobooks/date_range.py`, which prints `START END` on stdout (logs go to stderr), then passes `--start-date START --end-date END` to all three stages. Three outcomes:

| `date_range.py` result | `pipeline.py` behaviour |
| --- | --- |
| `2026-08-11 2026-08-13` | pass that window to every stage |
| empty stdout, exit 0 | watermark is current — log and skip the whole run |
| non-zero exit | pass no date flags; each stage falls back to its own default |

That last row is why the per-stage defaults still exist. They are **not** the normal path:

- `resolve_default_dates()` — used by `generate_audiobook.py` and `run_research_pipeline.py`. Queries `/audiobooks`, takes the newest date found in a title as the watermark, and returns day-after-watermark through yesterday. Empty when caught up; yesterday-only if the API is unreachable or has no dated audiobooks.
- `resolve_transcript_dates()` — used by `run_wiki_ingestion.py`, and deliberately **not** the watermark. Wiki ingestion runs *after* the audiobook upload, so by then the watermark has advanced past exactly the days it still needs to archive. It scans `raw_content/research_digest_*.txt` instead.

All of them cap the lookback at `--max-backfill-days` (default 14, matching `dedup.py`'s rolling window — past that `seen_papers.csv` no longer holds the state that stops a backfill re-processing old papers as new, and it keeps a dormant deployment from synthesizing months of TTS in one go). Note this cap is new for `generate_audiobook.py`, which was previously unbounded; pass `0` to disable it.

Re-feeding an already-done date is safe — `generate_audiobook.py` checks `check_existing_audiobook`, `ResearchPaperPipeline.run` short-circuits on an existing transcript, and wiki ingestion skips dates it has already archived.

`http_utils.requests_get_with_retry` is shared between `generate_audiobook.py` and `date_range.py`; it lives in its own module because `generate_audiobook.py` pulls in Kokoro/torch at import time, which is far too heavy for anything that just wants to call the API.

### research_papers subsystem

Strict SOLID/DI layout — `interfaces.py` defines abstract contracts, concrete classes are constructor-injected by `pipeline.py`, and `run_research_pipeline.py` is the only wiring/config/CLI layer. Every external call (Gmail, OpenRouter, HTTP) is mockable; the test suite never hits a real API. Read `src/audiobooks/research_papers/README.md` before changing anything here — it documents each component in depth.

Two things worth knowing before editing:

- **Arxiv and HuggingFace are ranked together.** Every paper from both sources is scored in one pass by `EmbeddingPaperScorer` (local sentence-transformers, no API calls) against `prompts/interest_profile.txt`, and the top `TOP_N_DEEP_DIVE` (default 10) become `deep_dive` globally. There are no per-source or per-category quotas. Summary papers are metadata only and are never narrated.
- **`dedup.py` maintains a 14-day rolling window** in `seen_papers.csv`, which is **committed to the repo** by the GitHub Actions workflow so dedup state survives between runs. That is why the commit log is full of `chore: update seen_papers.csv [skip ci]`.

**Every LLM call goes through one shared client, OpenRouter first.** `llm_clients.build_llm_client` returns a `FallbackLLMClient`: `openrouter_client.OpenRouterClient` is tried first (model `OPENROUTER_MODEL`, normally `openrouter/free`, which OpenRouter resolves per request to a random free model; it retries 429/5xx, network errors, timeouts and empty replies itself). If that still fails, or rejects the request (e.g. context too long for the randomly chosen model), the same call is retried once on Gemini (`GeminiFallbackClient`, `gemini-flash-latest` by default, using `[Gemini] API_KEY`; optional, and without a key the pipeline is OpenRouter-only). Add new LLM calls through this shared client (`interfaces.LLMClient`); do not call a provider directly.

`rate_limiter.RateLimiter` enforces OpenRouter's 20 RPM free-model limit and is safe to share across threads (it sleeps outside its lock). Transcript and triage-card calls run up to `concurrency.DEFAULT_LLM_CONCURRENCY` (4) at a time via `concurrency.run_concurrently`; OpenRouter documents no concurrent-request cap, so the limiter is the only real guard. `run_research_pipeline.py` builds **one** client and **one** limiter and injects the client into `OpenRouterTranscriptGenerator`, `OpenRouterTriageGenerator` and `PreferenceProfileManager`, and the limiter into the two generators only (preference extraction is one call per run and is not rate-limited), so the generators stay under the limit *together*. Give any new high-volume LLM caller in this subsystem that same limiter instance rather than a fresh one.

### Research Triage

Audio is for breadth; triage is how a paper actually gets learned. The transcript used to end with an LLM-generated "Interrogator" quiz; that is **gone** (`prompts/interrogator_qa_system.txt` deleted). In its place:

- **Pipeline side.** `OpenRouterTriageGenerator` (`triage_generator.py`, behind the `TriageGenerator` ABC) produces a full card per deep-dive paper (`hook`, `focus_tags`, `problem`, `mechanism`, `tradeoffs`, `so_what`, `exec_takeaway`, `hype_check`). Summary papers get no LLM call and go out with title and abstract only. Tags come from `models.FOCUS_TAGS` (`agentic_engineering`, `llm_vlm_evaluation`, `supply_chain_ai`, `cv_vlm_ocr`). Every failure is logged and non-fatal: triage can never block the transcript, the audio, or the metadata push.
- **Audio side.** `triage_preview.build_triage_preview()` is a pure function (no LLM call) that appends a `=== TODAY'S TRIAGE ===` recap to the transcript and points the listener at the triage page. It returns `""` when no deep-dive paper has a card. It carries no `WIKI_SOURCE_URL` marker, same as the old quiz section.
- **Data split.** The pipeline-produced feed is immutable and stays in the `research-papers` Storage bucket as one JSON per day (`card` on deep-dive papers, with `hook` and `focus_tags` taken from the card; all optional, so days from before this feature simply lack them). **Triage state is owned by the browser** and lives in Postgres with owner-only RLS: `paper_triage` (status `learn`/`later`/`skip`, five note fields, `learned_at`), `research_themes`, and the `paper_triage_themes` link table. Nothing in the Python pipeline reads or writes those tables, and the `research-papers` edge function needed no change.
- **Frontend.** `/research-review` (nav label "Research Triage") is `src/pages/ResearchReview.tsx` plus `src/components/triage/`. `triageApi.ts` talks to Supabase directly and sets `updated_at` itself on every write, because the tables have **no `updated_at` trigger**. The "Reveal AI breakdown" button in `LearnSession` stays disabled until the user has typed their own notes; that gate is the point of the feature, so don't loosen it.
- **Not wired yet:** Learn/Later picks do not feed back into paper scoring. `FeedbackClient` still only sees the legacy `clicked` flag.

### wiki_engine

`src/audiobooks/research_papers/wiki_engine/` ingests generated transcripts into a Markdown knowledge base and exposes it over MCP (`python -m wiki_engine.mcp_server`, 4 tools). The `wiki/` directory is a **git submodule** pointing at a separate private repo — treat it as external state, and expect it to be absent or empty in fresh clones that skipped `--recurse-submodules`. `daily-digest.yml` checks it out with `submodules: true` using `GH_PAT` (the default `GITHUB_TOKEN` cannot read a private repo); without that, `run_wiki_ingestion.py` logs "not initialised" and skips.

`generate_audiobook.py` exits non-zero if any date's TTS/upload fails (already-uploaded and no-content days are not failures). That exit code is load-bearing: `daily-digest.yml`'s "Persist research state" step keeps the day's research digest in git only when the pipeline step did *not* succeed, so a swallowed TTS failure used to delete the digest.

Ingestion is triggered by `run_wiki_ingestion.py`, a standalone CLI script (not by `run_research_pipeline.py`, which used to call `WikiIngestionEngine` directly but no longer imports it at all). Default behavior is `WikiIngestionEngine.archive_raw_summary()` — a cheap, no-LLM verbatim copy of the day's transcript into `wiki/raw_summary/`. The old per-section LLM classify+extract flow (`WikiIngestionEngine.ingest_transcript()`, writing `wiki/sources/` + `wiki/concepts/`) is opt-in via `--llm-wiki`, since it was previously the single biggest contributor to multi-hour pipeline runs. The `mcp` package is pinned to `<3.0.0` in `requirements.txt` (2.x). `wiki_engine/mcp_server.py` uses the 2.x API: `MCPError`, and `on_list_tools`/`on_call_tool` handlers passed to `Server(...)`.

Provenance relies on `<!-- WIKI_SOURCE_URL: ... -->` markers that `transcript_generator.py` embeds per deep-dive section and `ingestion.py` parses in Python. Do not remove those markers or ask the LLM to re-derive URLs from prose.

### Backend auth model

Edge functions (`supabase/functions/{audiobooks,sources,research-papers,cleanup,tts-jobs}/index.ts`) authenticate the Python pipeline with a **bearer API key that is SHA-256 hashed and matched against the `api_keys` table** — not a Supabase JWT. The frontend, by contrast, uses Supabase Auth with RLS; every route except `/` is wrapped in `ProtectedRoute`. Keep those two paths separate when adding endpoints. The one deliberate exception is `tts-jobs`, which accepts both credential types: the signed-in browser (JWT) creates and polls jobs, while the GitHub Actions worker (API key) fetches input and reports progress.

## Configuration and secrets

`src/audiobooks/config.ini` holds everything (`[WebApp]`, `[Gmail]`, `[OpenRouter]` (required), `[Gemini]` (optional fallback), `[ResearchPapers]` sections) and is gitignored, along with `credentials.json` and `token.json`. There is no committed example file; the section/key layout is documented in `src/audiobooks/research_papers/README.md`.

In CI, `.github/workflows/daily-digest.yml` reconstructs all three files from the `CONFIG_INI`, `GOOGLE_CREDENTIALS_JSON`, and `GOOGLE_TOKEN_JSON` secrets, and writes the refreshed OAuth token back to `GOOGLE_TOKEN_JSON` via `GH_PAT` after every run. If you change what the pipeline reads from disk, update that workflow step too.

The frontend has **no build-time env vars**. Despite what older docs implied, nothing in `src/` reads `import.meta.env.VITE_*` — the Supabase URL and anon key are hardcoded in `src/integrations/supabase/client.ts`. Don't add a `.env.local` requirement without also wiring it into Vercel.

## Frontend deployment (Vercel)

The frontend is hosted on **Vercel**, built from `main`. `vercel.json` pins the whole build (`framework: vite`, `npm ci`, `npm run build`, `dist`) plus the catch-all rewrite to `/index.html` that React Router deep links depend on — removing that rewrite makes every route except `/` 404 on refresh.

**`npm ci` must keep working without `--legacy-peer-deps`.** It used to fail: `cmdk`, `next-themes` and `vaul` declared `react@^18` peers while the app runs React 19, and the lockfile pinned exactly those pre-React-19 versions. Those three were bumped (`^1.1.1`, `^0.4.6`, `^1.1.2`) and the rest of the tree re-resolved inside its existing `^` ranges. If `npm ci` starts throwing `ERESOLVE` again, a dependency has regressed into a React 19 peer conflict — bump that dependency instead of restoring the flag, which would let Vercel install a tree npm considers invalid.

npm is pinned on purpose as well: a stale `bun.lockb` from the original Lovable scaffold is still committed, and pinning the install command keeps Vercel on npm and `package-lock.json` no matter which lockfiles it detects.

Two things that live outside the repo and won't show up in a diff:

- **Supabase Auth URL configuration.** `useAuth.tsx` derives its signup redirect from `window.location.origin`, so every domain the app is served from must be allow-listed under Authentication → URL Configuration. Changing domains means updating Supabase, not code.
- **Lovable is still connected** as a visual editor. `lovable-tagger` is a dev-mode-only vite plugin and has no effect on the production build, so leave it unless you're cutting Lovable loose entirely.

**`react-day-picker` is on v9, not the shadcn-scaffold v8 — its classNames/component API is unrelated to the old one.** v8 styled the day *button* directly through classNames keys like `day_selected`/`day_today`; v9 only auto-applies modifier classes (`selected`/`today`/`outside`/`disabled`) to the day *cell*, so `components/ui/calendar.tsx` overrides `DayButton` and reads `modifiers` directly to reapply the same Tailwind states. `date-fns` moved to `^4.2.1` in lockstep — v9 (and v10) depend on `date-fns@^4.1.0` directly, which is what forced the bump in the first place (v8 pinned `date-fns@^2||^3` as a peer, which is why this was stuck on v3 for a while). Nothing in `src/` renders `Calendar` today, so none of this is exercised by the running app — verify any future change to this file by mounting it directly (there's no route for it) rather than trusting a production build that tree-shakes it away.

## Conventions

- **Conventional Commits** for every commit message (from `.cursorrules`).
- Kokoro TTS requires `espeak-ng` on the host for phonemization; text is chunked to 250 characters before synthesis. Chunks synthesize in parallel across worker processes (`--workers`, default `min(process_cpu_count, 4)`, falling back to `os.cpu_count()` on this project's Python 3.12), each holding its own Kokoro pipeline copy; pass `--workers 1` for the original sequential single-process path.
  - `generate_audio_from_text()` accepts an optional `progress_callback(done, total)` for real-time synthesis progress reporting (e.g., to update a frontend status bar). The callback is called after each chunk completes, and errors are logged but don't abort synthesis.
- The Friday-only cleanup (`scripts/cleanup-trigger.js` + `scripts/cleanup-local-files.js`) deletes audiobooks older than a Friday at least 7 days back — always a full week of retention. Test it with `node scripts/cleanup-trigger.js --force`.

## Known quirk

`generate_audiobook.py` defines `process_emails` **twice** (around lines 364 and 457). The second definition wins at import time; the first is dead code. Edit the later one, or the change silently does nothing.
