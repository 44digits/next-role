"""The retry file: a config listing only the sites that failed retryably."""

import json
from datetime import datetime
from pathlib import Path

from .config import config_to_payload
from .models import RunSummary

_FILENAME_FORMAT = "next-role-job-fetcher-retry_%y%m%d-%H%M%S.json"


def retry_filename(started_at: datetime) -> str:
    return started_at.strftime(_FILENAME_FORMAT)


def write_retry_config(directory: Path, summary: RunSummary) -> Path:
    """Write the run's retry config to a new file in directory and return it.

    The file is written even when nothing failed; it then holds an empty
    company list. Existing files are never removed.
    """
    started_at = summary.started_at or datetime.now().astimezone()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / retry_filename(started_at)
    payload = config_to_payload(summary.retry_config())
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return path
