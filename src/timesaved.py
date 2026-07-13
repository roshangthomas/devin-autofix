"""Estimated engineering time saved per remediation.

This is a deliberately simple, auditable heuristic — NOT Devin's runtime. It
estimates the human effort a task would have taken, anchored on a per-category
fixed cost (reading/understanding/investigating) plus a size term (files and
lines changed in the PR).

    saved_minutes = BASE[category] + files * PER_FILE + min(lines, CAP) * PER_LINE
"""

from __future__ import annotations

from typing import Any, Optional

# Fixed cognitive cost per category, in minutes.
BASE = {
    "js2ts": 45,
    "dep-upgrade": 90,
    "security": 120,
    "unknown": 60,
}
PER_FILE = 15  # minutes per changed file
PER_LINE = 0.5  # minutes per changed line
LINE_CAP = 400  # clamp so one huge PR doesn't distort the demo

# Fallback PR sizes when real stats aren't available (files, lines).
DEFAULT_SIZE = {
    "js2ts": (1, 70),
    "dep-upgrade": (2, 45),
    "security": (1, 20),
    "unknown": (1, 40),
}


def default_size(category: str) -> tuple[int, int]:
    return DEFAULT_SIZE.get(category, DEFAULT_SIZE["unknown"])


def estimate_minutes(
    category: str, files: Optional[int], lines: Optional[int]
) -> int:
    if files is None or lines is None:
        files, lines = default_size(category)
    base = BASE.get(category, BASE["unknown"])
    return round(base + files * PER_FILE + min(lines, LINE_CAP) * PER_LINE)


def row_minutes(row: dict[str, Any]) -> int:
    """Time saved for a single issue row. Only successful PRs count."""
    from . import store  # local import to avoid a cycle

    if row.get("status") != store.SUCCEEDED or not row.get("pr_url"):
        return 0
    return estimate_minutes(row.get("category"), row.get("pr_files"), row.get("pr_lines"))


def format_minutes(minutes: int) -> str:
    if minutes <= 0:
        return "—"
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h}h {m}m"
    return f"{h}h" if h else f"{m}m"
