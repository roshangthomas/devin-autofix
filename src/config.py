"""Central configuration loaded from environment variables.

Every secret and tunable lives here so the rest of the code never reads
``os.environ`` directly. Values are read once at import time.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Config:
    # --- Devin ---
    devin_mode: str = os.environ.get("DEVIN_MODE", "mock")  # "mock" | "live"
    devin_api_key: str = os.environ.get("DEVIN_API_KEY", "")
    devin_org_id: str = os.environ.get("DEVIN_ORG_ID", "")
    devin_base_url: str = os.environ.get(
        "DEVIN_BASE_URL", "https://api.devin.ai/v3/organizations"
    )

    # --- GitHub ---
    github_mode: str = os.environ.get("GITHUB_MODE", "mock")  # "mock" | "live"
    github_token: str = os.environ.get("GITHUB_TOKEN", "")
    github_repo: str = os.environ.get("GITHUB_REPO", "your-org/superset")
    github_api: str = os.environ.get("GITHUB_API", "https://api.github.com")
    label: str = os.environ.get("DEVIN_LABEL", "devin-fix")

    # --- Orchestrator ---
    poll_interval: int = _int("POLL_INTERVAL", 20)
    max_concurrency: int = _int("MAX_CONCURRENCY", 3)
    db_path: str = os.environ.get("DB_PATH", "data/autofix.db")
    # When false, the background poller does not auto-run — trigger manually
    # via the "Run now" button, POST /run, or `python -m scripts.run_demo`.
    scheduler_enabled: bool = os.environ.get("SCHEDULER_ENABLED", "true").lower() != "false"

    # --- Mock tuning (only used when a *_mode is "mock") ---
    mock_duration: int = _int("MOCK_DURATION", 20)  # seconds a mock session "works"


config = Config()
