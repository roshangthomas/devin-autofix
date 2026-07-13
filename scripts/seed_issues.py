"""Create the demo remediation issues in your Superset fork.

In GITHUB_MODE=live this opens real issues (labeled `devin-fix` + a category
label) that the poller will then pick up. In mock mode the same issues are
already served in-memory, so this just prints what would be created.

Usage:
    python -m scripts.seed_issues
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import config  # noqa: E402
from src.github_client import _MOCK_ISSUES, get_client  # noqa: E402


def main() -> None:
    gh = get_client()
    if config.github_mode != "live":
        print("GITHUB_MODE=mock — these issues are served in-memory already:")
        for i in _MOCK_ISSUES:
            print(f"  #{i['number']} [{i['category']}] {i['title']}")
        print("\nSet GITHUB_MODE=live (with a GITHUB_TOKEN and GITHUB_REPO) to open real issues.")
        return

    for i in _MOCK_ISSUES:
        created = gh.create_issue(
            title=i["title"],
            body=i["body"],
            labels=[config.label, i["category"]],
        )
        print(f"created #{created['number']} [{i['category']}] -> {created['url']}")


if __name__ == "__main__":
    main()
