from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

API_ROOT = Path(__file__).resolve().parents[2] / "apps" / "api"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

# Configure test environment before importing app modules
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_ADMIN_URL",
    "postgresql+psycopg://commercepilot_admin:commercepilot_admin_dev@localhost:5433/commercepilot",
)
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://commercepilot_app:commercepilot_app_dev@localhost:5433/commercepilot",
)
os.environ.setdefault("LLM_PROVIDER", "offline_deterministic")
os.environ.setdefault("WHATSAPP_EXTERNAL_SENDS_ENABLED", "false")
os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "dev-whatsapp-verify-token")
os.environ.setdefault("WHATSAPP_APP_SECRET", "dev-whatsapp-app-secret")

from app.core.config import get_settings  # noqa: E402
from app.core.db import admin_session, get_admin_engine, reset_engines  # noqa: E402
from app.main import app  # noqa: E402
from app.scripts.seed import seed_demo_data  # noqa: E402


def _postgres_available() -> bool:
    try:
        with get_admin_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def migrated_postgres(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Run Alembic migrations from a clean PostgreSQL schema and seed demo stores idempotently."""
    get_settings.cache_clear()
    reset_engines()
    if not _postgres_available():
        pytest.skip("PostgreSQL is not reachable at DATABASE_ADMIN_URL; start Docker Postgres to run DB tests.")

    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    alembic_dir = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(alembic_dir))

    # Clean public schema for disposable test run
    with admin_session() as db:
        db.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        db.execute(text("GRANT USAGE ON SCHEMA public TO commercepilot_app;"))
        db.commit()

    command.upgrade(cfg, "head")
    creds_file = tmp_path_factory.mktemp("creds") / "demo-creds.json"
    summary = seed_demo_data(creds_output_path=creds_file)
    # Run seed a second time to verify idempotency
    seed_demo_data(creds_output_path=creds_file)
    return json.loads(creds_file.read_text(encoding="utf-8"))


def login_client(email: str, password: str) -> tuple[TestClient, dict[str, Any]]:
    client = TestClient(app)
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, f"Login failed for {email}: {resp.text}"
    data = resp.json()
    client.headers.update({"X-CSRF-Token": data["csrf_token"]})
    return client, data


@pytest.fixture()
def accounts(migrated_postgres: dict[str, Any]) -> dict[str, dict[str, str]]:
    return {a["email"]: a for a in migrated_postgres["accounts"]}


@pytest.fixture()
def uk_owner_client(accounts: dict[str, dict[str, str]]) -> TestClient:
    acc = accounts["owner@northgate-uk.demo"]
    client, _ = login_client(acc["email"], acc["password"])
    return client


@pytest.fixture()
def uk_agent_client(accounts: dict[str, dict[str, str]]) -> TestClient:
    acc = accounts["support@northgate-uk.demo"]
    client, _ = login_client(acc["email"], acc["password"])
    return client


@pytest.fixture()
def de_owner_client(accounts: dict[str, dict[str, str]]) -> TestClient:
    acc = accounts["owner@atelier-berlin.demo"]
    client, _ = login_client(acc["email"], acc["password"])
    return client


@pytest.fixture()
def operator_client(accounts: dict[str, dict[str, str]]) -> TestClient:
    acc = accounts["operator@commercepilot.demo"]
    client, _ = login_client(acc["email"], acc["password"])
    return client
