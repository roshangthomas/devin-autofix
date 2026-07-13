# Architecture

Devin Autofix is an event-driven automation that turns labeled GitHub issues
into verified pull requests, using the Devin API as the autonomous worker. The
orchestrator is thin, deterministic glue; Devin does the judgment-heavy
engineering.

## System diagram

```mermaid
flowchart LR
    subgraph TRIG["Triggers (event-driven)"]
        T1["Run now button"]
        T2["POST /run"]
        T3["CLI: run_demo"]
        T4["Scheduled poller (cron, optional)"]
    end

    subgraph ORCH["Orchestrator — one Docker container (FastAPI)"]
        O1["scheduler / run_to_completion"]
        O2["orchestrator.tick()<br/>discover → start → track"]
        O3["idempotency + concurrency cap"]
        O4["devin_client (live | mock)"]
        O5["github_client (live | mock)"]
        O6["timesaved (heuristic)"]
        DB[("SQLite<br/>issues · rules · logs")]
        O7["Dashboard / Control Tower<br/>KPIs · issues · logs · rules · time saved"]
    end

    subgraph GH["GitHub fork: roshangthomas/superset"]
        G1["Issues labeled devin-fix"]
        G2["Pull Requests"]
    end

    subgraph DEV["Devin Cloud"]
        D1["Devin API (v3 sessions)"]
        D2["Autonomous agent<br/>clones fork · edits · runs scoped checks"]
    end

    T1 --> O1
    T2 --> O1
    T3 --> O2
    T4 --> O1
    O1 --> O2
    O2 --> O3

    O2 -->|"list issues labeled devin-fix"| O5
    O5 -->|read| G1
    O2 -->|"POST create session (scoped prompt + rules)"| O4
    O4 -->|create| D1
    D1 --> D2
    D2 -->|"opens PR"| G2

    O2 -.->|"poll GET session"| O4
    O4 -.->|read| D1
    D1 -.->|"status_detail · pull_requests · structured_output"| O4

    O2 -->|"labels + status comments"| O5
    O5 -->|write| G1
    O5 -->|"GET PR stats (files/lines)"| G2
    O6 --> DB
    O2 --> DB
    DB --> O7

    classDef ext fill:#eef,stroke:#88a;
    class GH,DEV ext;
```

## Issue lifecycle (sequence)

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Orch as Orchestrator
    participant GH as GitHub (fork)
    participant Devin as Devin API / Agent
    participant DB as SQLite
    participant Dash as Dashboard

    User->>Orch: Trigger run (button / POST /run / CLI)
    Orch->>GH: list issues labeled "devin-fix"
    GH-->>Orch: issues #1..n (with category label)
    Orch->>DB: upsert QUEUED (skip if already tracked)
    Note over Orch: concurrency cap + idempotency

    Orch->>Devin: POST /sessions (category prompt + project rules)
    Devin-->>Orch: session_id
    Orch->>DB: mark RUNNING
    Orch->>GH: add "devin-working" label

    loop every POLL_INTERVAL until terminal
        Orch->>Devin: GET /sessions/{id}
        Devin-->>Orch: status_detail, pull_requests, structured_output
        Orch->>DB: update status + activity log
    end

    Devin->>GH: opens pull request
    Orch->>GH: GET PR stats (changed files / lines)
    Orch->>DB: SUCCEEDED + PR url + est. time saved
    Orch->>GH: comment PR link on the issue

    Dash->>DB: read (auto-refresh)
    Dash-->>User: live status · PR links · success rate · time saved
```

## Key design decisions

| Decision | Why |
| --- | --- |
| **Poller / manual trigger, not inbound webhook** | No public endpoint or tunnel to break on demo day; still event-driven per the brief. `orchestrator.tick()` is trigger-agnostic, so a webhook is a drop-in later. |
| **Session polling is the source of truth** | `GET /sessions/{id}` returns `status_detail`, `pull_requests`, and `structured_output` — so we detect PRs *and* failures. A "Devin posts a comment" callback can't report failures. |
| **live \| mock behind one interface** | The whole pipeline runs with zero credentials/ACUs in mock; flipping `DEVIN_MODE`/`GITHUB_MODE` to `live` changes nothing else. |
| **Idempotency + concurrency cap, no heavy infra** | At this scale, `issue → session_id` dedupe and a semaphore beat a load balancer / queue. Documented as the scale-up path, not built. |
| **Scoped, self-verifying prompts** | Devin is told to stay in the issue's blast radius, verify only the files it changed, and ignore pre-existing/unrelated repo failures. |
| **Time saved = auditable heuristic** | `BASE[category] + files·15m + lines·0.5m` from real PR stats — an estimate of human effort, not Devin's runtime. |

## Components

| File | Responsibility |
| --- | --- |
| `src/scheduler.py` | The periodic trigger (poller); disabled in manual mode |
| `src/orchestrator.py` | `discover → start → track`; idempotency, concurrency, `run_to_completion` |
| `src/devin_client.py` | Devin API client + mock session lifecycle |
| `src/github_client.py` | GitHub client (issues, labels, comments, PR stats) + mock |
| `src/prompts.py` | Per-category, scoped, self-verifying prompt templates |
| `src/timesaved.py` | Engineering-time-saved heuristic |
| `src/store.py` | SQLite persistence + metrics (source of truth) |
| `src/main.py` | FastAPI app: dashboard, `/run`, issue detail, rules, JSON APIs |
