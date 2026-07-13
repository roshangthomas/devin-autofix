"""FastAPI app: serves the dashboard, a JSON metrics endpoint, and health.

On startup it initializes the DB and launches the poller. The dashboard is the
Part 3 deliverable — the answer to "how would a leader know this is working?"
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from . import orchestrator, scheduler, store, timesaved
from .config import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

_TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "dashboard" / "templates"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.init_db()
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title="Devin Autofix Orchestrator", lifespan=lifespan)


def _status_badge(status: str) -> str:
    return {
        store.QUEUED: "secondary",
        store.STARTING: "info",
        store.RUNNING: "info",
        store.SUCCEEDED: "success",
        store.FAILED: "danger",
        store.NEEDS_INPUT: "warning",
    }.get(status, "secondary")


def _fmt_duration(row: dict) -> str:
    start, end = row.get("started_at"), row.get("finished_at")
    if not start:
        return "—"
    end = end or time.time()
    secs = int(end - start)
    return f"{secs // 60}m {secs % 60}s" if secs >= 60 else f"{secs}s"


@app.get("/", response_class=HTMLResponse)
@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    rows = store.all_issues()
    for r in rows:
        r["badge"] = _status_badge(r["status"])
        r["duration"] = _fmt_duration(r)
        r["time_saved"] = timesaved.format_minutes(timesaved.row_minutes(r))
    return _TEMPLATES.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "metrics": store.metrics(),
            "rows": rows,
            "config": config,
            "run_active": orchestrator.run_active(),
        },
    )


@app.post("/run")
async def run_now() -> RedirectResponse:
    """Manually kick off a full remediation run in the background."""
    asyncio.create_task(asyncio.to_thread(orchestrator.run_to_completion))
    # ?fast=3 does a few quick (3s) refreshes right after the click to show the
    # pickup, then the page settles to a slower 30s refresh while the run is active.
    return RedirectResponse(url="/dashboard?fast=3", status_code=303)


@app.get("/issues/{number}", response_class=HTMLResponse)
def issue_detail(request: Request, number: int) -> HTMLResponse:
    issue = store.get_issue(number)
    if issue is None:
        return HTMLResponse("Issue not found", status_code=404)
    issue["badge"] = _status_badge(issue["status"])
    issue["duration"] = _fmt_duration(issue)
    issue["time_saved"] = timesaved.format_minutes(timesaved.row_minutes(issue))
    return _TEMPLATES.TemplateResponse(
        "issue_detail.html",
        {"request": request, "issue": issue, "config": config},
    )


@app.get("/rules", response_class=HTMLResponse)
def rules_page(request: Request) -> HTMLResponse:
    return _TEMPLATES.TemplateResponse(
        "rules.html",
        {"request": request, "rules": store.all_rules(), "config": config},
    )


@app.post("/rules/add")
def rules_add(text: str = Form(...)) -> RedirectResponse:
    store.add_rule(text)
    return RedirectResponse(url="/rules", status_code=303)


@app.post("/rules/{rule_id}/delete")
def rules_delete(rule_id: int) -> RedirectResponse:
    store.delete_rule(rule_id)
    return RedirectResponse(url="/rules", status_code=303)


@app.get("/api/rules")
def api_rules() -> JSONResponse:
    return JSONResponse(store.all_rules())


@app.get("/api/metrics")
def api_metrics() -> JSONResponse:
    return JSONResponse(store.metrics())


@app.get("/api/issues")
def api_issues() -> JSONResponse:
    return JSONResponse(store.all_issues())


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
