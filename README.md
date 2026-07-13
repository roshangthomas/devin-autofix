# Devin Autofix — Event-Driven Remediation for Apache Superset

An event-driven automation that turns tagged GitHub issues into verified pull
requests **autonomously**, using the [Devin API](https://docs.devin.ai/api-reference/overview)
as the core primitive. Built as a take-home demo against a fork of
[apache/superset](https://github.com/apache/superset).

> **The pitch:** engineering backlogs are full of low-glory but valuable work —
> TypeScript migrations, dependency bumps, audit findings — that never gets done
> because no engineer wants to pick it up. This system watches for such issues,
> dispatches an autonomous Devin engineer to fix each one, and gives leadership a
> live dashboard proving throughput and success rate.

---

## How it works

> **Full diagrams:** see [ARCHITECTURE.md](ARCHITECTURE.md) for the rendered
> system diagram and the issue-lifecycle sequence (Mermaid + PNGs in `docs/`).

![Architecture](docs/architecture.png)

```
Issue labeled `devin-fix`  (in the Superset fork)
        │
        ▼   poller (every POLL_INTERVAL s — the only trigger)
┌─────────────────────────────────────────────────────────┐
│ Orchestrator (one container)                             │
│   discover  → register new labeled issues as QUEUED      │
│   start     → POST /sessions to Devin (per-category      │
│               prompt), respecting a concurrency cap      │
│   track     → poll GET /sessions/{id}: status +          │
│               pull_request + structured_output           │
│   persist   → SQLite (single source of truth)            │
└─────────────────────────────────────────────────────────┘
        │
        ▼
  Devin (cloud) fixes the issue on the fork → opens a PR
        │
        ▼
  Dashboard at :8000 — live status, PR links, success rate, throughput
```

**Design decisions worth calling out**
- **Poller, not webhook.** No public endpoint / tunnel to break on camera; still
  fully event-driven per the brief ("scheduled/periodic trigger"). The core
  logic (`orchestrator.py`) is trigger-agnostic, so a webhook is a drop-in later.
- **Session polling is the source of truth**, not a "Devin posts a comment"
  callback — because polling also surfaces **failures** (`blocked`/`expired`/
  finished-without-PR), which is exactly what an eng leader needs to see.
- **Idempotency + concurrency cap** instead of heavyweight infra (no load
  balancer / queue needed at this scale): each issue starts at most one session,
  and a semaphore bounds concurrent Devin sessions to stay within quota.
- **Mock mode** for Devin *and* GitHub so the entire pipeline runs end-to-end
  with zero credentials — flip to `live` with no code changes.

---

## Quick start (mock mode — no credentials needed)

```bash
cp .env.example .env          # defaults are DEVIN_MODE=mock, GITHUB_MODE=mock
docker compose up --build
```

Open **http://localhost:8000**. Within one poll interval you'll see three issues
get discovered, move to `RUNNING`, then settle: two `SUCCEEDED` (with PR links)
and one `FAILED` (a security finding with no safe patch) — demonstrating the
failure path. Set `MOCK_DURATION` lower for a snappier demo.

Run locally without Docker:

```bash
pip install -r requirements.txt
DEVIN_MODE=mock GITHUB_MODE=mock uvicorn src.main:app --reload
```

---

## Going live

1. Get Devin **API access** (Team/Enterprise plan) and create a service-user API
   key + note your `org_id`. Connect your GitHub to Devin so it can open PRs.
2. Fork `apache/superset`, create a `devin-fix` label, and make a GitHub PAT
   (`repo` scope).
3. Fill `.env`:
   ```
   DEVIN_MODE=live
   GITHUB_MODE=live
   DEVIN_API_KEY=cog_...
   DEVIN_ORG_ID=...
   GITHUB_TOKEN=ghp_...
   GITHUB_REPO=your-org/superset
   ```
4. Seed the issues, then run:
   ```bash
   python -m scripts.seed_issues     # opens the 3 demo issues in your fork
   docker compose up --build
   ```

---

## Observability

- **Dashboard** (`/`): KPI header (total, in-flight, succeeded, failed, needs
  input, success rate, avg time-to-PR) + a live per-issue table with session and
  PR links. Auto-refreshes every 5s.
- **JSON**: `GET /api/metrics`, `GET /api/issues` for scraping/alerting.
- **Health**: `GET /healthz`.
- **Logs**: structured stdout for every discover/start/track transition.

*"If I were an engineering leader, how would I know this is working?"* → open the
dashboard: it shows what's in flight, what shipped (with PR links), what failed
and why, and how fast issues turn into PRs.

---

## Layout

```
src/
  config.py         env-driven config (all knobs + secrets)
  store.py          SQLite + metric queries (source of truth)
  devin_client.py   Devin API client + mock lifecycle
  github_client.py  GitHub client + mock seed issues
  prompts.py        per-category Devin prompt templates
  orchestrator.py   discover → start → track (trigger-agnostic core)
  scheduler.py      the periodic poller (the trigger)
  main.py           FastAPI app + dashboard
  dashboard/templates/dashboard.html
scripts/seed_issues.py   create the demo issues in your fork
```

## Next steps (for a real engagement)
- Swap the poller for a GitHub webhook (logic already decoupled).
- Add a scanner tick that files issues from `pip-audit`/`npm audit` findings.
- Gate "success" on CI-green, not just PR-opened.
- Move state to Postgres + a queue and add horizontal workers behind a load
  balancer once volume justifies it.
