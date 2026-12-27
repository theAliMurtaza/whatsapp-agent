from __future__ import annotations

import threading
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import get_runtime_engine, get_runtime_sessionmaker
from app.core.logging import configure_logging, get_logger
from app.modules.catalog.router import router as catalog_router
from app.modules.channel.router import router as channel_router
from app.modules.checkout.router import router as checkout_router
from app.modules.conversations.router import router as conversations_router
from app.modules.identity.router import router as identity_router
from app.modules.knowledge.router import router as knowledge_router
from app.modules.reporting.router import router as reporting_router
from app.modules.worker.processor import process_next_outbox_event

logger = get_logger("api.main")


def _embedded_worker_loop(stop_event: threading.Event, poll_interval: float) -> None:
    """Optional in-process outbox worker for single-process free-tier hosting (e.g. Render Free)."""
    SessionLocal = get_runtime_sessionmaker()
    logger.info("Embedded background outbox worker thread started")
    while not stop_event.is_set():
        db = SessionLocal()
        try:
            did_work = process_next_outbox_event(db, worker_id="embedded-web-worker")
        except Exception as exc:
            logger.error("Embedded worker error", extra={"extra_data": {"error": str(exc)}})
            did_work = False
        finally:
            db.close()
        if not did_work:
            stop_event.wait(timeout=poll_interval)
    logger.info("Embedded background outbox worker thread stopped")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings = get_settings()
    settings.validate_startup()

    stop_event = threading.Event()
    worker_thread: threading.Thread | None = None
    if settings.embedded_worker_enabled:
        worker_thread = threading.Thread(
            target=_embedded_worker_loop,
            args=(stop_event, settings.worker_poll_interval_seconds),
            daemon=True,
            name="commercepilot-embedded-worker",
        )
        worker_thread.start()

    try:
        yield
    finally:
        if worker_thread is not None:
            stop_event.set()
            worker_thread.join(timeout=5.0)
            time.sleep(0.05)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="CommercePilot AI API",
        version="1.0.0",
        description=(
            "International WhatsApp AI Sales Assistant API for UK, USA, Australia, Germany & European merchants."
        ),
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url="/redoc" if settings.app_env != "production" else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response

    @app.get("/health", tags=["Health"])
    def health() -> dict:
        return {
            "status": "ok",
            "app": settings.app_name,
            "env": settings.app_env,
            "llm_provider": settings.llm_provider,
            "demo_mode": settings.enable_demo_mode,
        }

    @app.get("/ready", tags=["Health"])
    def ready() -> JSONResponse:
        try:
            engine = get_runtime_engine()
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return JSONResponse({"status": "ready", "database": "connected"})
        except Exception as exc:
            return JSONResponse(
                {"status": "not_ready", "database": "error", "detail": type(exc).__name__},
                status_code=503,
            )

    app.include_router(identity_router)
    app.include_router(catalog_router)
    app.include_router(checkout_router)
    app.include_router(knowledge_router)
    app.include_router(channel_router)
    app.include_router(conversations_router)
    app.include_router(reporting_router)

    return app


app = create_app()
