"""Per-category prompt templates handed to Devin when a session is created.

Each prompt is scoped tightly to the issue's blast radius, requires Devin to
self-verify (pre-commit + tests) before opening a PR, and asks for a structured
summary so the orchestrator has machine-readable output to record.
"""

from __future__ import annotations

from typing import Any

from .config import config

_SHARED_RULES = """
Hard requirements:
- Work only within the scope of this issue. Do NOT refactor unrelated code.
- Follow the repo's CLAUDE.md conventions (TypeScript, no `any`, type hints, etc.).
- Verify your change by running the checks that cover the files you touched
  (e.g. `pre-commit run --files <changed files>` and the tests relevant to them).
  Your own changes must pass.
- Do NOT fix pre-existing failures unrelated to this change. If checks fail for
  reasons independent of your edit (flaky tests, lint on files you did not touch,
  environment issues), leave them alone, note them briefly in the PR description,
  and proceed. Do not block the PR on ambient repo noise.
- Open a pull request that references this issue (e.g. "Fixes #{number}").
- Populate structured_output with: a one-line summary, the files changed, whether
  your change's checks passed, and the PR URL.
""".strip()

_CATEGORY_INTRO = {
    "js2ts": (
        "You are migrating a JavaScript file to TypeScript in the Apache Superset "
        "repository as part of the project's ongoing TS migration."
    ),
    "dep-upgrade": (
        "You are upgrading a dependency in the Apache Superset repository and "
        "repairing any resulting breakage."
    ),
    "security": (
        "You are remediating a dependency vulnerability in the Apache Superset "
        "repository flagged by an automated audit."
    ),
    "unknown": (
        "You are resolving an engineering issue in the Apache Superset repository."
    ),
}


def build_prompt(issue: dict[str, Any]) -> str:
    intro = _CATEGORY_INTRO.get(issue["category"], _CATEGORY_INTRO["unknown"])
    return (
        f"{intro}\n\n"
        f"Repository: {config.github_repo}\n"
        f"Issue #{issue['number']}: {issue['title']}\n\n"
        f"Task:\n{issue['body']}\n\n"
        f"{_SHARED_RULES.format(number=issue['number'])}"
    )
