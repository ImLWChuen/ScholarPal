"""
Scheduler background runner for ScholarPal.
Periodically triggers freshness audits and crawler coordination jobs.
Writes a heartbeat timestamp file for Docker healthcheck monitoring.
"""

import asyncio
import logging
import os
import signal
import time

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.jobs.scheduler import audit_freshness_job, trigger_crawler_sync_job
from app.services.email_notification_service import process_email_outbox_job
from app.services.portal_registry import sync_portal_registry_to_db
from app.services.reassessment_service import reconcile_unreassessed_versions_job
from app.services.reminder_service import process_reminders_job

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (scheduler) %(message)s",
)
logger = logging.getLogger("scheduler")

HEARTBEAT_FILE = os.getenv("SCHEDULER_HEARTBEAT_FILE", "/tmp/scheduler_heartbeat")


class SchedulerRunner:
    def __init__(self, interval_seconds: int = 60):
        self.interval = interval_seconds
        self.running = True
        self._sync_task: asyncio.Task[list[str]] | None = None

    def touch_heartbeat(self) -> None:
        try:
            with open(HEARTBEAT_FILE, "w") as f:
                f.write(str(time.time()))
        except Exception as e:
            logger.warning(f"Could not touch heartbeat file: {e}")

    def _on_sync_done(self, task: asyncio.Task[list[str]]) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(f"Background crawler sync task failed: {exc}", exc_info=exc)

    def _dispatch_crawler_sync(self) -> None:
        """Launch crawler sync without blocking the runner heartbeat if a crawl is active."""
        if self._sync_task is not None and not self._sync_task.done():
            logger.info("Previous crawler sync tick is still running; heartbeat continues.")
            return
        self._sync_task = asyncio.create_task(trigger_crawler_sync_job())
        self._sync_task.add_done_callback(self._on_sync_done)

    async def run(self) -> None:
        logger.info(f"ScholarPal Scheduler daemon started. Interval: {self.interval} seconds.")
        self.touch_heartbeat()

        try:
            async with AsyncSessionLocal() as db:
                sync_summary = await sync_portal_registry_to_db(db)
            logger.info(
                "Portal registry synced to DB (preserving admin overrides): %s", sync_summary
            )
        except Exception:
            logger.exception(
                "Startup portal registry sync failed; continuing with existing DB rows"
            )

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop)
            except (NotImplementedError, RuntimeError):
                # Signals might not be fully hookable on Windows event loops
                pass

        iteration = 0
        while self.running:
            iteration += 1
            logger.info(f"--- Scheduler iteration #{iteration} started ---")
            try:
                # 1. Audit freshness of known scholarships (Rule 4)
                await audit_freshness_job()

                # 2. Repair approved versions whose reassessment marker was not committed.
                try:
                    await reconcile_unreassessed_versions_job()
                except Exception:
                    logger.exception("Approved-version reassessment repair job failed")

                # 3. Generate and deliver due deadline/interview reminders
                try:
                    await process_reminders_job()
                except Exception:
                    logger.exception("Reminder processing job failed")

                # 4. Trigger crawler sync without blocking heartbeat
                self._dispatch_crawler_sync()

                # 5. Deliver queued transactional and digest emails
                try:
                    await process_email_outbox_job()
                except Exception:
                    logger.exception("Email outbox processing job failed")

                self.touch_heartbeat()
                logger.info(f"--- Scheduler iteration #{iteration} completed ---")
            except Exception as e:
                logger.error(f"Error in scheduler iteration #{iteration}: {e}", exc_info=True)

            # Sleep until next execution cycle
            for _ in range(self.interval):
                if not self.running:
                    break
                await asyncio.sleep(1)

        if self._sync_task is not None and not self._sync_task.done():
            await asyncio.gather(self._sync_task, return_exceptions=True)

        logger.info("Scheduler daemon shut down cleanly.")

    def stop(self) -> None:
        logger.info("Received shutdown signal. Stopping scheduler loop...")
        self.running = False


if __name__ == "__main__":
    runner = SchedulerRunner(interval_seconds=settings.SCHEDULER_INTERVAL_SECONDS)
    asyncio.run(runner.run())
