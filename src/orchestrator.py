"""The core remediation logic: discover work, start sessions, track them.

This module is deliberately trigger-agnostic. The scheduler calls these
functions on a timer, but a webhook handler could call the exact same ones.
"""

from __future__ import annotations

import logging
import threading
import time

from . import store
from .config import config
from .devin_client import get_client as get_devin
from .github_client import get_client as get_github
from .prompts import build_prompt

log = logging.getLogger("orchestrator")

# Raw Devin statuses that mean "done" (used only when no PR was produced).
_TERMINAL_STATUSES = {"finished", "completed", "expired", "stopped", "cancelled", "error"}
# Statuses meaning Devin is waiting on a human.
_NEEDS_INPUT_STATUSES = {"blocked", "suspended", "waiting_for_user", "waiting_for_approval"}


def discover_issues() -> int:
    """Pull labeled issues from GitHub and register new ones as QUEUED."""
    gh = get_github()
    new = 0
    for issue in gh.list_labeled_issues():
        if store.upsert_queued_issue(
            issue["number"], issue["title"], issue["category"], issue["url"]
        ):
            new += 1
            log.info("discovered issue #%s (%s)", issue["number"], issue["category"])
    return new


def start_sessions() -> int:
    """Start Devin sessions for QUEUED issues, honoring the concurrency cap."""
    devin = get_devin()
    gh = get_github()
    started = 0

    # Rebuild the issue payload from GitHub so prompts have the latest body.
    issues_by_number = {i["number"]: i for i in gh.list_labeled_issues()}

    for row in store.issues_by_status(store.QUEUED):
        if store.active_session_count() >= config.max_concurrency:
            break  # idempotency + backpressure: don't exceed the cap

        number = row["issue_number"]
        issue = issues_by_number.get(number)
        if not issue:
            continue

        key = f"issue-{number}"
        try:
            session_id, session_url = devin.create_session(
                build_prompt(issue), key, issue["category"]
            )
        except Exception as exc:  # noqa: BLE001 - surface any API failure as FAILED
            log.exception("failed to start session for #%s", number)
            store.update_status(number, store.FAILED, error=str(exc))
            continue

        store.mark_started(number, session_id, session_url)
        gh.add_label(number, "devin-working")
        started += 1
        log.info("started session %s for issue #%s", session_id, number)

    return started


def track_sessions() -> None:
    """Poll active sessions and advance their state; post PRs when done."""
    devin = get_devin()
    gh = get_github()

    # Poll active issues AND those waiting on input: Devin often opens the PR
    # and then sits at waiting_for_user, so a NEEDS_INPUT issue can still
    # transition to a real PR and must keep being tracked.
    for row in store.issues_by_status(*store.ACTIVE, store.NEEDS_INPUT):
        number = row["issue_number"]
        session_id = row["session_id"]
        if not session_id:
            continue

        try:
            result = devin.get_session(session_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("failed to poll session for #%s", number)
            store.update_status(number, store.FAILED, error=str(exc))
            continue

        # Surface Devin's activity log into the Control Tower on every poll.
        store.set_log(number, result.messages)

        if result.pr_url:
            # A PR is the definitive success signal, regardless of status wording.
            store.update_status(
                number,
                store.SUCCEEDED,
                pr_url=result.pr_url,
                structured_output=result.structured_output,
            )
            try:
                files, lines = gh.get_pr_stats(result.pr_url, row["category"])
                store.set_pr_stats(number, files, lines)
            except Exception:  # noqa: BLE001 - fall back to category defaults
                log.warning("could not fetch PR stats for #%s", number)
            gh.comment(
                number,
                f"✅ Devin opened a PR: {result.pr_url}\n\n{result.structured_output or ''}",
            )
            log.info("issue #%s SUCCEEDED -> %s", number, result.pr_url)
        elif result.status in _TERMINAL_STATUSES:
            store.update_status(
                number,
                store.FAILED,
                structured_output=result.structured_output,
                error=f"session ended ({result.status}) without a pull request",
            )
            gh.comment(
                number,
                f"⚠️ Devin ended without opening a PR.\n\n{result.structured_output or ''}",
            )
            log.info("issue #%s FAILED (no PR, status=%s)", number, result.status)
        elif result.status in _NEEDS_INPUT_STATUSES:
            if row["status"] != store.NEEDS_INPUT:
                store.update_status(number, store.NEEDS_INPUT)
        else:
            if row["status"] != store.RUNNING:
                store.update_status(number, store.RUNNING)


def tick() -> dict[str, int]:
    """One full pass. Returns a small summary for logging/metrics."""
    discovered = discover_issues()
    started = start_sessions()
    track_sessions()
    return {"discovered": discovered, "started": started}


def has_pending() -> bool:
    """True while any issue is still queued or in flight."""
    return bool(store.issues_by_status(store.QUEUED, *store.ACTIVE))


_run_lock = threading.Lock()


def run_active() -> bool:
    """True while a run_to_completion pass is in progress (drives live refresh)."""
    return _run_lock.locked()


def run_to_completion(max_ticks: int = 240) -> dict:
    """Kick off the pipeline and drive every issue to a terminal state.

    Used by the manual trigger (Run now / POST /run / CLI). Ticks repeatedly,
    sleeping one poll interval between passes, until nothing is pending. Guarded
    so overlapping triggers don't run concurrently.
    """
    if not _run_lock.acquire(blocking=False):
        log.info("run already in progress; ignoring trigger")
        return {"skipped": True}
    try:
        ticks = 0
        while ticks < max_ticks:
            tick()
            ticks += 1
            if not has_pending():
                break
            time.sleep(config.poll_interval)
        log.info("run complete after %s tick(s)", ticks)
        return {"ticks": ticks, **store.metrics()}
    finally:
        _run_lock.release()
