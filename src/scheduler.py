"""The periodic trigger. This is the only thing that drives the pipeline.

A single async loop runs every POLL_INTERVAL seconds and performs one
orchestrator tick (discover -> start -> track). Poller-only by design: no
public endpoint or tunnel required, which makes the demo reliable.
"""

from __future__ import annotations

import asyncio
import logging

from . import orchestrator
from .config import config

log = logging.getLogger("scheduler")

_task: asyncio.Task | None = None


async def _loop() -> None:
    log.info(
        "scheduler started (interval=%ss, devin=%s, github=%s)",
        config.poll_interval,
        config.devin_mode,
        config.github_mode,
    )
    while True:
        try:
            summary = await asyncio.to_thread(orchestrator.tick)
            if summary["discovered"] or summary["started"]:
                log.info("tick: %s", summary)
        except Exception:  # noqa: BLE001 - never let the loop die
            log.exception("tick failed")
        await asyncio.sleep(config.poll_interval)


def start() -> None:
    global _task
    if not config.scheduler_enabled:
        log.info("scheduler disabled — manual trigger mode (Run now / POST /run)")
        return
    if _task is None:
        _task = asyncio.create_task(_loop())


def stop() -> None:
    global _task
    if _task:
        _task.cancel()
        _task = None
