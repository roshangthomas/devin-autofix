"""SQLite persistence + metric queries.

One table, ``issues``, is the single source of truth for the whole pipeline.
Everything the dashboard shows is derived from queries here.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .config import config

# Issue lifecycle states.
QUEUED = "QUEUED"          # labeled, no Devin session yet
STARTING = "STARTING"      # creating the session
RUNNING = "RUNNING"        # Devin is working
SUCCEEDED = "SUCCEEDED"    # session finished AND a PR exists
FAILED = "FAILED"          # blocked / expired / error, or finished with no PR
NEEDS_INPUT = "NEEDS_INPUT"  # Devin is waiting for a human

TERMINAL = {SUCCEEDED, FAILED}
ACTIVE = {STARTING, RUNNING}

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        Path(config.db_path).parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(config.db_path, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
    return _conn


# Seed rules distilled from the Superset CLAUDE.md — the standards a coding
# agent should follow. Purely illustrative for the dashboard; not wired into
# Devin prompts.
DEFAULT_RULES = [
    "No `any` types — use proper TypeScript types.",
    "No JavaScript files — write new frontend code as TypeScript (.ts/.tsx).",
    "Use @superset-ui/core components; don't import Ant Design directly.",
    "Prefer antd theming tokens over legacy theming tokens.",
    "Avoid custom CSS/styles — follow antd best practices.",
    "All new Python code must have type hints and be mypy-compliant.",
    "New source files must include the Apache ASF license header.",
    "Avoid time-specific words like 'now'/'currently' in comments.",
    "Prefer unit tests over integration tests, and integration over e2e.",
    "Use `test()` instead of `describe()` in frontend tests.",
    "Run `pre-commit run --all-files` and ensure all checks pass before finishing.",
    "Use the SQLAlchemy negation operator `~Model.field` instead of `== False`.",
    "Prefer UUIDs over auto-incrementing IDs for new models.",
    "Update UPDATING.md for breaking changes and docs/ for user-facing changes.",
]


def init_db() -> None:
    with _lock:
        conn = _connect()
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS issues (
                issue_number      INTEGER PRIMARY KEY,
                title             TEXT NOT NULL,
                category          TEXT NOT NULL,
                github_url        TEXT,
                status            TEXT NOT NULL,
                session_id        TEXT,
                session_url       TEXT,
                pr_url            TEXT,
                structured_output TEXT,
                error             TEXT,
                attempts          INTEGER NOT NULL DEFAULT 0,
                created_at        REAL NOT NULL,
                started_at        REAL,
                finished_at       REAL,
                log               TEXT
            )
            """
        )
        # Migration-safe: add newer columns to pre-existing DBs that lack them.
        for ddl in (
            "ALTER TABLE issues ADD COLUMN log TEXT",
            "ALTER TABLE issues ADD COLUMN pr_files INTEGER",
            "ALTER TABLE issues ADD COLUMN pr_lines INTEGER",
        ):
            try:
                conn.execute(ddl)
            except sqlite3.OperationalError:
                pass
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rules (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                text       TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        conn.commit()
    _seed_rules_if_empty()


def upsert_queued_issue(number: int, title: str, category: str, url: str) -> bool:
    """Insert a newly-discovered issue as QUEUED. Returns True if it was new."""
    with _lock:
        conn = _connect()
        existing = conn.execute(
            "SELECT 1 FROM issues WHERE issue_number = ?", (number,)
        ).fetchone()
        if existing:
            return False
        conn.execute(
            """
            INSERT INTO issues (issue_number, title, category, github_url,
                                status, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (number, title, category, url, QUEUED, time.time()),
        )
        conn.commit()
        return True


def mark_started(number: int, session_id: str, session_url: str) -> None:
    with _lock:
        conn = _connect()
        conn.execute(
            """
            UPDATE issues
               SET status = ?, session_id = ?, session_url = ?,
                   started_at = ?, attempts = attempts + 1
             WHERE issue_number = ?
            """,
            (RUNNING, session_id, session_url, time.time(), number),
        )
        conn.commit()


def update_status(
    number: int,
    status: str,
    pr_url: Optional[str] = None,
    structured_output: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    finished = time.time() if status in TERMINAL else None
    with _lock:
        conn = _connect()
        conn.execute(
            """
            UPDATE issues
               SET status = ?,
                   pr_url = COALESCE(?, pr_url),
                   structured_output = COALESCE(?, structured_output),
                   error = COALESCE(?, error),
                   finished_at = COALESCE(?, finished_at)
             WHERE issue_number = ?
            """,
            (status, pr_url, structured_output, error, finished, number),
        )
        conn.commit()


def _rows(where: str = "", params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with _lock:
        conn = _connect()
        sql = "SELECT * FROM issues"
        if where:
            sql += f" WHERE {where}"
        sql += " ORDER BY created_at DESC"
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def all_issues() -> list[dict[str, Any]]:
    return _rows()


def get_issue(number: int) -> Optional[dict[str, Any]]:
    rows = _rows("issue_number = ?", (number,))
    if not rows:
        return None
    row = rows[0]
    row["log_messages"] = json.loads(row["log"]) if row.get("log") else []
    return row


def set_pr_stats(number: int, files: int, lines: int) -> None:
    with _lock:
        conn = _connect()
        conn.execute(
            "UPDATE issues SET pr_files = ?, pr_lines = ? WHERE issue_number = ?",
            (files, lines, number),
        )
        conn.commit()


def set_log(number: int, messages: list[dict[str, Any]]) -> None:
    if not messages:
        return
    with _lock:
        conn = _connect()
        conn.execute(
            "UPDATE issues SET log = ? WHERE issue_number = ?",
            (json.dumps(messages), number),
        )
        conn.commit()


def issues_by_status(*statuses: str) -> list[dict[str, Any]]:
    placeholders = ",".join("?" for _ in statuses)
    return _rows(f"status IN ({placeholders})", statuses)


def active_session_count() -> int:
    return len(issues_by_status(*ACTIVE))


def metrics() -> dict[str, Any]:
    """Aggregate everything the dashboard KPI header needs."""
    rows = all_issues()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    succeeded = counts.get(SUCCEEDED, 0)
    failed = counts.get(FAILED, 0)
    completed = succeeded + failed
    success_rate = round(100 * succeeded / completed, 1) if completed else None

    durations = [
        r["finished_at"] - r["started_at"]
        for r in rows
        if r["status"] == SUCCEEDED and r["started_at"] and r["finished_at"]
    ]
    avg_time_to_pr = round(sum(durations) / len(durations), 1) if durations else None

    from . import timesaved  # local import to avoid a cycle

    time_saved_min = sum(timesaved.row_minutes(r) for r in rows)

    return {
        "total": len(rows),
        "in_flight": counts.get(STARTING, 0) + counts.get(RUNNING, 0),
        "queued": counts.get(QUEUED, 0),
        "succeeded": succeeded,
        "failed": failed,
        "needs_input": counts.get(NEEDS_INPUT, 0),
        "success_rate": success_rate,
        "avg_time_to_pr_s": avg_time_to_pr,
        "time_saved_min": time_saved_min,
        "time_saved_display": timesaved.format_minutes(time_saved_min),
        "counts": counts,
    }


# --- Rules (project standards shown on the dashboard) ------------------------
def _seed_rules_if_empty() -> None:
    with _lock:
        conn = _connect()
        (count,) = conn.execute("SELECT COUNT(*) FROM rules").fetchone()
        if count:
            return
        now = time.time()
        conn.executemany(
            "INSERT INTO rules (text, created_at) VALUES (?, ?)",
            [(text, now) for text in DEFAULT_RULES],
        )
        conn.commit()


def all_rules() -> list[dict[str, Any]]:
    with _lock:
        conn = _connect()
        return [
            dict(r)
            for r in conn.execute("SELECT * FROM rules ORDER BY id").fetchall()
        ]


def add_rule(text: str) -> None:
    text = text.strip()
    if not text:
        return
    with _lock:
        conn = _connect()
        conn.execute(
            "INSERT INTO rules (text, created_at) VALUES (?, ?)",
            (text, time.time()),
        )
        conn.commit()


def delete_rule(rule_id: int) -> None:
    with _lock:
        conn = _connect()
        conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
        conn.commit()
