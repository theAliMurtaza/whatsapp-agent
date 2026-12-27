from __future__ import annotations

import signal
import sys
import time

from app.core.config import get_settings
from app.core.db import get_runtime_sessionmaker
from app.core.logging import get_logger
from app.modules.worker.processor import process_next_outbox_event

logger = get_logger("worker.runner")

_running = True


def _handle_stop(signum, frame) -> None:
    global _running
    logger.info("Worker received shutdown signal", extra={"extra_data": {"signal": signum}})
    _running = False


def run_worker_loop() -> None:
    settings = get_settings()
    settings.validate_startup()
    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)
    SessionLocal = get_runtime_sessionmaker()
    logger.info("CommercePilot AI background worker started")

    while _running:
        db = SessionLocal()
        try:
            did_work = process_next_outbox_event(db)
        except Exception as exc:
            logger.error("Worker loop error", extra={"extra_data": {"error": str(exc)}})
            did_work = False
        finally:
            db.close()

        if not did_work:
            time.sleep(settings.worker_poll_interval_seconds)

    logger.info("CommercePilot AI background worker stopped cleanly")


if __name__ == "__main__":
    run_worker_loop()
    sys.exit(0)
