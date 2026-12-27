#!/usr/bin/env bash
set -euo pipefail

echo "==> Running Alembic migrations..."
alembic upgrade head

if [ "${ENABLE_DEMO_MODE:-false}" = "true" ]; then
  echo "==> Running idempotent international demo seed..."
  python -m app.scripts.seed
fi

echo "==> Starting CommercePilot AI FastAPI on port ${PORT:-8000}..."
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
