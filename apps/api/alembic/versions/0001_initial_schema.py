"""Initial schema with multi-tenant integrity constraints and PostgreSQL RLS.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-26
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text

from app.core.db import Base
from app.models import entities  # noqa: F401

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

TENANT_SCOPED_TABLES = [
    "channels",
    "customers",
    "consent_events",
    "conversations",
    "messages",
    "products",
    "variants",
    "stock_movements",
    "carts",
    "cart_lines",
    "quotes",
    "orders",
    "order_lines",
    "shipments",
    "return_tickets",
    "knowledge_documents",
    "knowledge_chunks",
    "tool_runs",
    "outbox_events",
    "delivery_attempts",
    "automation_rules",
    "automation_runs",
    "operator_access_grants",
    "invite_tokens",
]


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    # Full-text search GIN index on knowledge chunks (tenant-scoped queries)
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_knowledge_chunks_fts "
            "ON knowledge_chunks USING GIN (to_tsvector('simple', section_title || ' ' || content))"
        )
    )

    # Ensure non-owner runtime role exists and has table permissions (graceful on managed DBs like Neon/Supabase)
    op.execute(
        text(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'commercepilot_app') THEN
                    CREATE ROLE commercepilot_app LOGIN PASSWORD 'commercepilot_app_dev'
                        NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
                END IF;
                GRANT USAGE ON SCHEMA public TO commercepilot_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO commercepilot_app;
                GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO commercepilot_app;
            EXCEPTION
                WHEN insufficient_privilege THEN
                    RAISE NOTICE 'Skipping role creation/grants on managed PostgreSQL (configure non-owner role in provider console).';
            END
            $$;
            """
        )
    )

    # Enable PostgreSQL Row Level Security on every tenant-scoped table
    for table in TENANT_SCOPED_TABLES:
        op.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        op.execute(text(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}"))
        op.execute(
            text(
                f"""
                CREATE POLICY tenant_isolation_{table} ON {table}
                USING (
                    current_setting('app.system_bypass', true) = 'true'
                    OR business_id = NULLIF(current_setting('app.current_business_id', true), '')
                )
                WITH CHECK (
                    current_setting('app.system_bypass', true) = 'true'
                    OR business_id = NULLIF(current_setting('app.current_business_id', true), '')
                )
                """
            )
        )


def downgrade() -> None:
    for table in TENANT_SCOPED_TABLES:
        op.execute(text(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}"))
        op.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
