"""CLI entry point for the research paper pipeline."""

import argparse
import configparser
import datetime
import logging
import os
import sys

# Add parent directory to path so we can import from the audiobooks package
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# date_range lives one level up, in src/audiobooks/, because it is shared with
# generate_audiobook.py — this is the same sys.path entry inserted above.
from date_range import DEFAULT_MAX_BACKFILL_DAYS, resolve_default_dates

from research_papers.concurrency import DEFAULT_LLM_CONCURRENCY
from research_papers.email_parser import ArxivHFEmailParser
from research_papers.paper_downloader import PaperContentDownloader
from research_papers.paper_scorer import EmbeddingPaperScorer
from research_papers.paths import RAW_CONTENT_DIR
from research_papers.llm_clients import GEMINI_FALLBACK_MODEL, build_llm_client
from research_papers.rate_limiter import RateLimiter
from research_papers.transcript_generator import OpenRouterTranscriptGenerator
from research_papers.triage_generator import OpenRouterTriageGenerator
from research_papers.feedback import PreferenceProfileManager, FeedbackClient
from research_papers.pipeline import ResearchPaperPipeline

logger = logging.getLogger(__name__)
SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]


def _resolve_config_relative_path(config_dir, path_value):
    """Resolve config-relative paths without altering absolute paths."""
    if not path_value:
        return path_value
    return (
        os.path.normpath(path_value)
        if os.path.isabs(path_value)
        else os.path.normpath(os.path.join(config_dir, path_value))
    )


def setup_logging():
    """Configure logging for the research pipeline."""
    log_file = "research_pipeline.log"
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if root_logger.hasHandlers():
        root_logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    file_handler = logging.FileHandler(log_file, mode="w", encoding="utf-8")
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    root_logger.addHandler(stream_handler)
    logger.info("Research paper pipeline starting...")


# Sample values from the README that must never be treated as real keys.
_PLACEHOLDER_SECRETS = {"your-gemini-api-key", "your-openrouter-key"}


def _secret(config, section, key, required=False):
    """Read a config value, treating blank/placeholder values as unset.

    Required values raise KeyError (handled by ``load_config``) so a bad key
    stops the run up front with a clear message; optional ones return None.
    """
    value = (config.get(section, key, fallback="") or "").strip()
    if value == "" or value.lower() in _PLACEHOLDER_SECRETS:
        if required:
            raise KeyError(f"{section}.{key} is missing, blank or a placeholder")
        if value:
            logger.info(f"Ignoring placeholder value for [{section}] {key}.")
        return None
    return value


def load_config(config_path=None):
    """Load configuration from INI file."""
    if config_path is None:
        # config.ini lives one directory up from this script (src/audiobooks/)
        script_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(os.path.dirname(script_dir), "config.ini")
    if not os.path.exists(config_path):
        logger.error(f"Config file not found: {config_path}")
        sys.exit(1)

    config = configparser.ConfigParser()
    config.read(config_path)
    config_dir = os.path.dirname(os.path.abspath(config_path))

    try:
        return {
            "api_url": config["WebApp"]["API_URL"],
            "api_key": config["WebApp"]["API_KEY"],
            "credentials_file": _resolve_config_relative_path(
                config_dir, config["Gmail"]["CREDENTIALS_FILE"]
            ),
            "token_file": _resolve_config_relative_path(
                config_dir, config["Gmail"]["TOKEN_FILE"]
            ),
            "scoring_model_name": config.get(
                "Scoring", "MODEL_NAME", fallback="all-MiniLM-L6-v2"
            ),
            "arxiv_senders": [
                s.strip() for s in config["ResearchPapers"]["ARXIV_SENDERS"].split(",")
            ],
            "huggingface_senders": [
                s.strip()
                for s in config["ResearchPapers"]["HUGGINGFACE_SENDERS"].split(",")
            ],
            "top_n_threshold": config.getint(
                "ResearchPapers", "TOP_N_THRESHOLD", fallback=10
            ),
            "top_n_deep_dive": config.getint(
                "ResearchPapers", "TOP_N_DEEP_DIVE", fallback=10
            ),
            "arxiv_delay_seconds": config.getint(
                "ResearchPapers", "ARXIV_DELAY_SECONDS", fallback=3
            ),
            "wiki_auto_commit": config.getboolean(
                "Wiki", "AUTO_COMMIT", fallback=False
            ),
            "wiki_auto_push": config.getboolean("Wiki", "AUTO_PUSH", fallback=False),
            "wiki_push_parent": config.getboolean(
                "Wiki", "PUSH_PARENT", fallback=False
            ),
            # Every LLM call goes through OpenRouter, so this section is required.
            "openrouter_api_key": _secret(
                config, "OpenRouter", "OPENROUTER_API_KEY", required=True
            ),
            "openrouter_model": _secret(
                config, "OpenRouter", "OPENROUTER_MODEL", required=True
            ),
            # Gemini is optional: it is only the fallback when OpenRouter fails.
            "gemini_api_key": _secret(config, "Gemini", "API_KEY"),
            "gemini_fallback_model": _secret(config, "Gemini", "FALLBACK_MODEL")
            or GEMINI_FALLBACK_MODEL,
        }
    except KeyError as e:
        logger.error(f"Missing config key: {e}")
        sys.exit(1)


def authenticate_gmail(token_file, credentials_file):
    """Authenticate with Gmail API (reused pattern from generate_audiobook.py)."""
    creds = None
    if os.path.exists(token_file):
        creds = Credentials.from_authorized_user_file(token_file, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(credentials_file):
                logger.error(f"Credentials file not found: {credentials_file}")
                sys.exit(1)
            flow = InstalledAppFlow.from_client_secrets_file(credentials_file, SCOPES)
            creds = flow.run_local_server(port=8080, open_browser=False)
        with open(token_file, "w") as token:
            token.write(creds.to_json())
    return creds


def main():
    setup_logging()

    parser = argparse.ArgumentParser(description="Research paper digest pipeline")
    date_group = parser.add_mutually_exclusive_group()
    date_group.add_argument("--date", help="Process a single date (YYYY-MM-DD)")
    date_group.add_argument("--start-date", help="Start of date range (YYYY-MM-DD)")
    parser.add_argument("--end-date", help="End of date range (YYYY-MM-DD)")
    parser.add_argument(
        "--max-backfill-days",
        type=int,
        default=DEFAULT_MAX_BACKFILL_DAYS,
        help=(
            "Cap on how far back the automatic backfill reaches when no date "
            "flags are given (0 disables the cap). Defaults to dedup.py's "
            "14-day rolling window."
        ),
    )
    args = parser.parse_args()

    if args.end_date and not args.start_date:
        parser.error("--end-date requires --start-date")

    # Load config
    config = load_config()

    # Determine dates to process
    yesterday = datetime.date.today() - datetime.timedelta(days=1)
    dates_to_process = []

    if args.date:
        dates_to_process.append(
            datetime.datetime.strptime(args.date, "%Y-%m-%d").date()
        )
    elif args.start_date:
        start = datetime.datetime.strptime(args.start_date, "%Y-%m-%d").date()
        end = (
            datetime.datetime.strptime(args.end_date, "%Y-%m-%d").date()
            if args.end_date
            else yesterday
        )
        current = start
        while current <= end:
            dates_to_process.append(current)
            current += datetime.timedelta(days=1)
    else:
        # No explicit dates: backfill every day since the last audiobook
        # upload, matching generate_audiobook.py. Without this, a missed run
        # left a permanent hole — the audiobook stage would still process the
        # skipped days, but with no research digest to fold in.
        dates_to_process = resolve_default_dates(
            config["api_url"],
            config["api_key"],
            yesterday,
            max_backfill_days=args.max_backfill_days,
        )

    if not dates_to_process:
        logger.info("No dates to process. Exiting.")
        return

    logger.info(
        f"Processing dates: {[d.strftime('%Y-%m-%d') for d in dates_to_process]}"
    )

    # Authenticate Gmail
    creds = authenticate_gmail(config["token_file"], config["credentials_file"])
    gmail_service = build("gmail", "v1", credentials=creds)

    # Wire up components
    script_dir = os.path.dirname(os.path.abspath(__file__))
    output_dir = RAW_CONTENT_DIR
    profile_path = os.path.join(script_dir, "preference_profile.json")

    email_parser = ArxivHFEmailParser(
        arxiv_senders=config["arxiv_senders"],
        huggingface_senders=config["huggingface_senders"],
    )
    paper_downloader = PaperContentDownloader(
        delay_seconds=config["arxiv_delay_seconds"]
    )
    interest_profile_path = os.path.join(script_dir, "prompts", "interest_profile.txt")
    paper_scorer = EmbeddingPaperScorer(
        model_name=config["scoring_model_name"],
        top_n=config["top_n_threshold"],
        interest_profile_path=interest_profile_path,
    )
    # One limiter and one client (one connection pool) shared by every LLM
    # caller. The limiter goes to the client too, so OpenRouter retries count.
    rate_limiter = RateLimiter()
    llm_client = build_llm_client(
        openrouter_api_key=config["openrouter_api_key"],
        openrouter_model=config["openrouter_model"],
        gemini_api_key=config.get("gemini_api_key"),
        gemini_model=config["gemini_fallback_model"],
        rate_limiter=rate_limiter,
    )
    llm_workers = DEFAULT_LLM_CONCURRENCY
    raw = os.environ.get("LLM_MAX_WORKERS")
    if raw:
        try:
            llm_workers = max(1, int(raw))
        except ValueError:
            logger.warning(f"Ignoring non-integer LLM_MAX_WORKERS={raw!r}")
    transcript_generator = OpenRouterTranscriptGenerator(
        llm_client=llm_client,
        rate_limiter=rate_limiter,
        max_workers=llm_workers,
    )
    triage_generator = OpenRouterTriageGenerator(
        llm_client=llm_client,
        rate_limiter=rate_limiter,
        max_workers=llm_workers,
    )
    feedback_manager = PreferenceProfileManager(
        profile_path=profile_path,
        llm_client=llm_client,
    )
    feedback_client = FeedbackClient(
        api_url=config["api_url"],
        api_key=config["api_key"],
    )

    pipeline = ResearchPaperPipeline(
        email_parser=email_parser,
        paper_downloader=paper_downloader,
        paper_scorer=paper_scorer,
        transcript_generator=transcript_generator,
        feedback_manager=feedback_manager,
        feedback_client=feedback_client,
        gmail_service=gmail_service,
        api_url=config["api_url"],
        api_key=config["api_key"],
        output_dir=output_dir,
        top_n_deep_dive=config["top_n_deep_dive"],
        triage_generator=triage_generator,
    )

    # Run pipeline for each date. Wiki ingestion is intentionally not run
    # here — it's a separate, slower, less reliable stage (LLM-per-section
    # over OpenRouter) that must not be able to block or delay the
    # audiobook. See run_wiki_ingestion.py, invoked as its own later step.
    for date in dates_to_process:
        date_str = date.strftime("%Y-%m-%d")
        try:
            pipeline.run(date_str)
        except Exception as e:
            logger.error(f"Pipeline failed for {date_str}: {e}", exc_info=True)
            continue

    logger.info("Research paper pipeline finished.")


if __name__ == "__main__":
    main()
