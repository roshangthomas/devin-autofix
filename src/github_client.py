"""Client for GitHub, with a drop-in mock backend.

Responsibilities: discover open issues carrying the work label, and (live only)
create seed issues / add labels / post status comments. The mock backend serves
a fixed set of realistic issues so the whole pipeline runs with no GitHub token.

An "issue" is a dict: {number, title, body, url, category}.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from .config import config

# Category labels the orchestrator understands. Each seed issue carries exactly
# one of these alongside the work label.
CATEGORY_LABELS = ("js2ts", "dep-upgrade", "security")


# --- Mock seed issues (used when GITHUB_MODE=mock) ---------------------------
_MOCK_ISSUES: list[dict[str, Any]] = [
    {
        "number": 101,
        "title": "Convert spec fixture mockReportState.js to TypeScript",
        "category": "js2ts",
        "body": (
            "Convert `superset-frontend/spec/fixtures/mockReportState.js` to "
            "TypeScript. Rename to `.ts`, keep the exported object identical, add "
            "types only where trivial (no `any`), keep the import in "
            "`mockStateWithoutUser.tsx` resolving, and ensure tsc/eslint pass."
        ),
    },
    {
        "number": 102,
        "title": "Upgrade @types/js-levenshtein devDependency",
        "category": "dep-upgrade",
        "body": (
            "Bump the type-only devDependency `@types/js-levenshtein` in "
            "`superset-frontend/package.json` from `^1.1.3` to the latest version "
            "and update the lockfile. No runtime impact; tsc and lint must pass."
        ),
    },
    {
        "number": 103,
        "title": "Remediate non-breaking npm audit advisories",
        "category": "security",
        "body": (
            "Run `npm audit` in `superset-frontend` and apply only non-breaking "
            "fixes via `npm audit fix` (no `--force`). Limit changes to the "
            "lockfile; no source changes. Report findings if nothing is safely "
            "fixable."
        ),
    },
]


def _category_from_labels(labels: list[str]) -> str:
    for name in labels:
        if name in CATEGORY_LABELS:
            return name
    return "unknown"


class LiveGitHubClient:
    def __init__(self) -> None:
        self._repo = config.github_repo
        self._headers = {
            "Authorization": f"Bearer {config.github_token}",
            "Accept": "application/vnd.github+json",
        }

    def list_labeled_issues(self) -> list[dict[str, Any]]:
        resp = httpx.get(
            f"{config.github_api}/repos/{self._repo}/issues",
            headers=self._headers,
            params={"labels": config.label, "state": "open", "per_page": 100},
            timeout=30,
        )
        resp.raise_for_status()
        issues = []
        for it in resp.json():
            if "pull_request" in it:  # the issues endpoint also returns PRs
                continue
            labels = [lbl["name"] for lbl in it.get("labels", [])]
            issues.append(
                {
                    "number": it["number"],
                    "title": it["title"],
                    "body": it.get("body") or "",
                    "url": it["html_url"],
                    "category": _category_from_labels(labels),
                }
            )
        return issues

    def add_label(self, number: int, label: str) -> None:
        httpx.post(
            f"{config.github_api}/repos/{self._repo}/issues/{number}/labels",
            headers=self._headers,
            json={"labels": [label]},
            timeout=30,
        )

    def comment(self, number: int, body: str) -> None:
        httpx.post(
            f"{config.github_api}/repos/{self._repo}/issues/{number}/comments",
            headers=self._headers,
            json={"body": body},
            timeout=30,
        )

    def create_issue(
        self, title: str, body: str, labels: list[str]
    ) -> dict[str, Any]:
        resp = httpx.post(
            f"{config.github_api}/repos/{self._repo}/issues",
            headers=self._headers,
            json={"title": title, "body": body, "labels": labels},
            timeout=30,
        )
        resp.raise_for_status()
        it = resp.json()
        return {"number": it["number"], "url": it["html_url"]}

    def get_pr_stats(self, pr_url: str, category: str) -> tuple[int, int]:
        """Return (changed_files, changed_lines) for a PR from its URL."""
        pr_number = pr_url.rstrip("/").rsplit("/", 1)[-1]
        resp = httpx.get(
            f"{config.github_api}/repos/{self._repo}/pulls/{pr_number}",
            headers=self._headers,
            timeout=30,
        )
        resp.raise_for_status()
        pr = resp.json()
        return pr.get("changed_files", 0), pr.get("additions", 0) + pr.get(
            "deletions", 0
        )


class MockGitHubClient:
    def __init__(self) -> None:
        self._repo = config.github_repo

    def list_labeled_issues(self) -> list[dict[str, Any]]:
        return [
            {
                "number": i["number"],
                "title": i["title"],
                "body": i["body"],
                "url": f"https://github.com/{self._repo}/issues/{i['number']}",
                "category": i["category"],
            }
            for i in _MOCK_ISSUES
        ]

    def add_label(self, number: int, label: str) -> None:  # no-op in mock
        pass

    def comment(self, number: int, body: str) -> None:  # no-op in mock
        pass

    def create_issue(
        self, title: str, body: str, labels: list[str]
    ) -> dict[str, Any]:
        return {"number": 0, "url": ""}

    def get_pr_stats(self, pr_url: str, category: str) -> tuple[int, int]:
        # Fabricated but believable per-category sizes for the demo.
        from .timesaved import default_size

        return default_size(category)


_client: LiveGitHubClient | MockGitHubClient | None = None


def get_client() -> LiveGitHubClient | MockGitHubClient:
    global _client
    if _client is None:
        _client = (
            LiveGitHubClient() if config.github_mode == "live" else MockGitHubClient()
        )
    return _client
