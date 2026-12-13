"""Runtime settings, read once from the environment (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Adzuna country endpoints and the currency each one reports salaries in.
ADZUNA_COUNTRIES: dict[str, str] = {
    "at": "EUR", "au": "AUD", "be": "EUR", "br": "BRL", "ca": "CAD", "ch": "CHF",
    "de": "EUR", "es": "EUR", "fr": "EUR", "gb": "GBP", "in": "INR", "it": "EUR",
    "mx": "MXN", "nl": "EUR", "nz": "NZD", "pl": "PLN", "sg": "SGD", "us": "USD",
    "za": "ZAR",
}


@dataclass(frozen=True)
class Settings:
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4.1-mini"))
    openai_model_strong: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL_STRONG", "gpt-4.1"))
    adzuna_app_id: str = field(default_factory=lambda: os.getenv("ADZUNA_APP_ID", ""))
    adzuna_app_key: str = field(default_factory=lambda: os.getenv("ADZUNA_APP_KEY", ""))
    cache_dir: Path = field(default_factory=lambda: Path(os.getenv("SCOUT_CACHE_DIR", ".cache")))
    # Reuse LLM answers for identical prompts for 24h (set SCOUT_LLM_CACHE=0 to always call the model).
    llm_cache: bool = field(default_factory=lambda: os.getenv("SCOUT_LLM_CACHE", "1") != "0")
    # Web app runs and graph checkpoints, so history and paused runs survive restarts.
    db_path: Path = field(default_factory=lambda: Path(os.getenv("SCOUT_DB", ".cache/scout.db")))

    # "Enough postings?" threshold: below this many relevant postings we broaden.
    min_postings: int = field(default_factory=lambda: int(os.getenv("SCOUT_MIN_POSTINGS", "30")))
    # How many postings the search plan aims for per attempt.
    target_postings: int = field(default_factory=lambda: int(os.getenv("SCOUT_TARGET_POSTINGS", "150")))

    max_broaden_retries: int = 2      # spec: broaden at most twice
    max_clarify_rounds: int = 2       # ask, then ask once more at most, then assume
    analysis_batch_size: int = 25     # postings per LLM analysis call (batches run in parallel)
    max_concurrency: int = 6          # cap on parallel graph tasks (batch LLM calls), avoids 429s
    description_chars: int = 600      # description text sent to the LLM per posting


settings = Settings()


def quiet_http_logs() -> None:
    """HTTP client logs print full request URLs, which include the Adzuna app_key. Keep them off."""
    import logging

    for name in ("httpx", "httpx2", "httpcore", "openai", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
