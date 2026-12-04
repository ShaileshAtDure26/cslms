"""Background worker: ``python -m app.worker``.

Loop (each step in its own SYSTEM-context transaction, so a failure in one
never blocks the others; multiple workers are safe thanks to SKIP LOCKED):
  1. outbox events  -> notifications + webhook deliveries
  2. pending e-mails -> SMTP
  3. pending webhooks -> HTTPS (signed)
  4. every ``sla_tick_seconds``: SLA threshold escalations
  5. hourly: data retention (Phase 8.4)
"""

from __future__ import annotations

import asyncio
import logging
import signal
import time

from app.core.audit import seal as audit_seal
from app.core.config import get_settings
from app.core.db import SYSTEM_CONTEXT, dispose_engine, unit_of_work
from app.modules.notifications.delivery import deliver_emails, deliver_webhooks
from app.modules.notifications.dispatcher import process_outbox, utcnow
from app.modules.sla import service as sla

RETENTION_EVERY = 3600.0

log = logging.getLogger("cslms.worker")
BATCH = 50   # matches process_outbox / deliver_emails default batch size


async def run_once(*, with_sla: bool = True, with_retention: bool = False) -> dict[str, int]:
    from app.modules.admin.privacy import apply_retention
    stats: dict[str, int] = {}
    steps = [("audit_seal", audit_seal), ("outbox", process_outbox), ("email", deliver_emails),
             ("webhook", deliver_webhooks)]
    if with_retention:
        steps.append(("retention", apply_retention))
    if with_sla:
        steps.insert(0, ("sla", lambda db: sla.tick(db, utcnow())))
    for name, step in steps:
        try:
            async with unit_of_work(SYSTEM_CONTEXT) as db:
                stats[name] = await step(db)
        except Exception:  # noqa: BLE001
            log.exception("worker step %s failed", name)
            stats[name] = -1
    # Outbox created by the SLA tick is dispatched in the same cycle.
    if with_sla and stats.get("sla", 0) > 0:
        async with unit_of_work(SYSTEM_CONTEXT) as db:
            stats["outbox"] += await process_outbox(db)
    return stats


async def main() -> None:
    s = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass
    last_tick = 0.0
    last_retention = 0.0
    log.info("worker started")
    try:
        while not stop.is_set():
            due = time.monotonic() - last_tick >= s.sla_tick_seconds
            retention_due = time.monotonic() - last_retention >= RETENTION_EVERY
            stats = await run_once(with_sla=due, with_retention=retention_due)
            if due:
                last_tick = time.monotonic()
            if retention_due:
                last_retention = time.monotonic()
            if any(v > 0 for v in stats.values()):
                log.info("cycle %s", stats)
            if stats.get("outbox", 0) >= BATCH or stats.get("email", 0) >= BATCH:
                continue          # backlog: keep draining without sleeping
            try:
                await asyncio.wait_for(stop.wait(), timeout=s.worker_poll_seconds)
            except TimeoutError:
                pass
    finally:
        await dispose_engine()
        log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
