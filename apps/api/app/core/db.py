from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_runtime_engine = None
_admin_engine = None


def get_runtime_engine():
    global _runtime_engine
    if _runtime_engine is None:
        settings = get_settings()
        _runtime_engine = create_engine(
            settings.database_url,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
            future=True,
        )
    return _runtime_engine


def get_admin_engine():
    global _admin_engine
    if _admin_engine is None:
        settings = get_settings()
        _admin_engine = create_engine(
            settings.database_admin_url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=10,
            future=True,
        )
    return _admin_engine


def reset_engines() -> None:
    """Dispose cached engines (used in test suites when switching DB URLs)."""
    global _runtime_engine, _admin_engine
    if _runtime_engine is not None:
        _runtime_engine.dispose()
        _runtime_engine = None
    if _admin_engine is not None:
        _admin_engine.dispose()
        _admin_engine = None


def get_runtime_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_runtime_engine(), autoflush=False, autocommit=False, expire_on_commit=False)


def get_admin_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_admin_engine(), autoflush=False, autocommit=False, expire_on_commit=False)


def set_tenant_context(db: Session, business_id: str | None, *, system_bypass: bool = False) -> None:
    """Set transaction-local PostgreSQL GUC variables enforced by Row Level Security policies."""
    db.execute(
        text("SELECT set_config('app.current_business_id', :bid, true)"),
        {"bid": business_id or ""},
    )
    db.execute(
        text("SELECT set_config('app.system_bypass', :bypass, true)"),
        {"bypass": "true" if system_bypass else "false"},
    )


def get_db() -> Generator[Session, None, None]:
    SessionLocal = get_runtime_sessionmaker()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def runtime_session(business_id: str | None = None, *, system_bypass: bool = False) -> Generator[Session, None, None]:
    SessionLocal = get_runtime_sessionmaker()
    db = SessionLocal()
    try:
        set_tenant_context(db, business_id, system_bypass=system_bypass)
        yield db
    finally:
        db.close()


@contextmanager
def admin_session() -> Generator[Session, None, None]:
    SessionLocal = get_admin_sessionmaker()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
