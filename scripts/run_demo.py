"""Manually kick off one full remediation run and print a summary.

For demos where you'd rather run a command than wait for the scheduled poller.
Discovers labeled issues, starts Devin sessions, drives them to completion, and
prints the results (including estimated engineering time saved).

Usage:
    python -m scripts.run_demo
    # or inside the container:
    docker compose exec orchestrator python -m scripts.run_demo
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

from src import orchestrator, store, timesaved  # noqa: E402
from src.config import config  # noqa: E402


def main() -> None:
    store.init_db()
    print(f"\n▶ Kicking off remediation on {config.github_repo} "
          f"(devin={config.devin_mode}, github={config.github_mode})\n")

    orchestrator.run_to_completion()

    print("\n=== Results ===")
    for r in sorted(store.all_issues(), key=lambda x: x["issue_number"]):
        saved = timesaved.format_minutes(timesaved.row_minutes(r))
        pr = r["pr_url"] or r.get("error") or "—"
        print(f"  #{r['issue_number']:<4} {r['category']:<12} {r['status']:<10} "
              f"saved {saved:<8} {pr}")

    m = store.metrics()
    print(f"\n  {m['succeeded']} succeeded · {m['failed']} failed · "
          f"success rate {m['success_rate']}% · "
          f"est. time saved {m['time_saved_display']}\n")


if __name__ == "__main__":
    main()
