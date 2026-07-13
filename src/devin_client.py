"""Client for the Devin API, with a drop-in mock backend.

The rest of the system only calls ``create_session`` and ``get_session`` and
never cares whether it is talking to the real API or the mock. Flip
``DEVIN_MODE`` between "live" and "mock" to switch.

Live API shape (see https://docs.devin.ai/api-reference):
  POST {base}/{org_id}/sessions        -> { "session_id": ..., "url": ... }
  GET  {base}/{org_id}/sessions/{id}   -> { "status": ..., "pull_request": {...},
                                            "structured_output": {...} }
"""

from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from .config import config


class DevinResult:
    """Normalized view of a session, regardless of backend."""

    def __init__(
        self,
        status: str,
        pr_url: Optional[str] = None,
        structured_output: Optional[str] = None,
        messages: Optional[list[dict[str, Any]]] = None,
    ) -> None:
        self.status = status  # raw Devin status: working|blocked|expired|finished|...
        self.pr_url = pr_url
        self.structured_output = structured_output
        # Devin's activity log — each item has type/message/timestamp.
        self.messages = messages or []


class LiveDevinClient:
    def __init__(self) -> None:
        self._base = f"{config.devin_base_url}/{config.devin_org_id}/sessions"
        self._headers = {
            "Authorization": f"Bearer {config.devin_api_key}",
            "Content-Type": "application/json",
        }

    def create_session(
        self, prompt: str, idempotent_key: str, category: str
    ) -> tuple[str, str]:
        payload = {
            "prompt": prompt,
            "idempotent": True,
            "tags": [idempotent_key, category],
        }
        resp = httpx.post(self._base, headers=self._headers, json=payload, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        return data["session_id"], data.get("url", "")

    def get_session(self, session_id: str) -> DevinResult:
        resp = httpx.get(
            f"{self._base}/{session_id}", headers=self._headers, timeout=60
        )
        resp.raise_for_status()
        data = resp.json()

        # The v3 endpoint returns `pull_requests` (a list); older shapes used
        # `pull_request` (a dict). Handle both.
        pr_url = None
        prs = data.get("pull_requests") or []
        if isinstance(prs, list) and prs:
            first = prs[0]
            if isinstance(first, dict):
                pr_url = first.get("pr_url") or first.get("url")
            else:
                pr_url = first
        elif isinstance(data.get("pull_request"), dict):
            pr_url = data["pull_request"].get("url")

        so = data.get("structured_output")

        # This endpoint may not return a `messages` array; fall back to
        # `status_detail` so the activity log shows the latest step.
        messages = [
            {
                "type": m.get("type", "devin_message"),
                "message": m.get("message", ""),
                "timestamp": m.get("timestamp"),
                "origin": m.get("origin"),
            }
            for m in (data.get("messages") or [])
        ]
        detail = data.get("status_detail")
        if not messages and detail:
            messages = [
                {"type": "status", "message": str(detail), "timestamp": None, "origin": "devin"}
            ]

        # The meaningful lifecycle is in `status_detail` (e.g. working,
        # waiting_for_user, finished); top-level `status` stays "running".
        return DevinResult(
            status=data.get("status_detail") or data.get("status") or "running",
            pr_url=pr_url,
            structured_output=_stringify(so),
            messages=messages,
        )


class MockDevinClient:
    """Simulates a realistic session lifecycle without touching the API.

    A session reports ``working`` for ``MOCK_DURATION`` seconds, then reaches a
    terminal state. Outcome is deterministic by category so demos are
    repeatable: js2ts and dep-upgrade succeed (open a PR), security "fails"
    (finishes without a PR) so the dashboard exercises the failure path too.
    """

    def __init__(self) -> None:
        self._sessions: dict[str, dict[str, Any]] = {}

    def create_session(
        self, prompt: str, idempotent_key: str, category: str
    ) -> tuple[str, str]:
        session_id = f"mock-{idempotent_key}-{int(time.time())}"
        self._sessions[session_id] = {
            "created_at": time.time(),
            "category": category,
        }
        url = f"https://app.devin.ai/sessions/{session_id}"
        return session_id, url

    def get_session(self, session_id: str) -> DevinResult:
        s = self._sessions.get(session_id)
        if not s:
            return DevinResult(status="expired")

        elapsed = time.time() - s["created_at"]
        category = s["category"]
        fraction = min(1.0, elapsed / max(config.mock_duration, 0.001))
        messages = self._mock_messages(s, category, fraction)

        if elapsed < config.mock_duration:
            return DevinResult(status="working", messages=messages)

        if category == "security":
            return DevinResult(
                status="finished",
                pr_url=None,
                structured_output=(
                    "Investigated the flagged dependency. The advisory has no "
                    "patched release yet; recommend pinning and human review "
                    "before upgrading. No PR opened."
                ),
                messages=messages,
            )
        pr_url = f"https://github.com/{config.github_repo}/pull/{abs(hash(session_id)) % 900 + 100}"
        return DevinResult(
            status="finished",
            pr_url=pr_url,
            structured_output=(
                f"Remediated the {category} issue: applied the change, ran "
                "pre-commit and the relevant test suite (all green), and opened "
                "a PR referencing the issue."
            ),
            messages=messages,
        )

    # Scripted activity logs, revealed progressively so a session's log grows
    # over its lifetime just like a real Devin session.
    _SCRIPTS = {
        "js2ts": [
            (0.0, "Session started. Cloning repository…"),
            (0.15, "Located target file `superset-frontend/src/utils/common.js`."),
            (0.35, "Rewriting module as TypeScript; inferring and adding types (no `any`)."),
            (0.55, "Updating imports and call sites that referenced the old file."),
            (0.7, "Running `pre-commit run --all-files` (eslint, prettier, tsc)…"),
            (0.85, "Running the Jest suite for the affected module…"),
            (1.0, "All checks green. Opening pull request referencing the issue."),
        ],
        "dep-upgrade": [
            (0.0, "Session started. Cloning repository…"),
            (0.15, "Reading `superset-frontend/package.json`; resolving latest compatible version."),
            (0.35, "Bumping dependency and reinstalling the lockfile."),
            (0.55, "Repairing two call sites affected by the API change."),
            (0.7, "Running `pre-commit run --all-files`…"),
            (0.85, "Running the build and test suite…"),
            (1.0, "All checks green. Opening pull request referencing the issue."),
        ],
        "security": [
            (0.0, "Session started. Cloning repository…"),
            (0.2, "Running `pip-audit`; inspecting the flagged transitive dependency."),
            (0.45, "Checking the advisory for a patched release…"),
            (0.7, "No safe patched version is available for this advisory."),
            (1.0, "Reporting findings for human review. No PR opened."),
        ],
    }

    def _mock_messages(
        self, s: dict[str, Any], category: str, fraction: float
    ) -> list[dict[str, Any]]:
        script = self._SCRIPTS.get(category, self._SCRIPTS["js2ts"])
        base = s["created_at"]
        out = []
        for offset, text in script:
            if offset <= fraction:
                out.append(
                    {
                        "type": "devin_message",
                        "message": text,
                        "timestamp": _iso(base + offset * config.mock_duration),
                        "origin": "devin",
                    }
                )
        return out


def _iso(epoch: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%H:%M:%S")


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    import json

    return json.dumps(value)


_client: LiveDevinClient | MockDevinClient | None = None


def get_client() -> LiveDevinClient | MockDevinClient:
    """Return a cached singleton so the stateful mock keeps its sessions."""
    global _client
    if _client is None:
        _client = LiveDevinClient() if config.devin_mode == "live" else MockDevinClient()
    return _client
