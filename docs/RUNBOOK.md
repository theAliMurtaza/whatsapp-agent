# CommercePilot AI — Operations, Deployment & Rollback Runbook

## Windows PowerShell Commands (Setup, Launch, Tests, Safe Stop & Restart)

### 1. Initial Setup (Copy `.env`, Start PostgreSQL, Migrate & Seed)
```powershell
cd d:\commerce-pilot
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

# Start PostgreSQL 16 (persistent named volume: commercepilot_pgdata)
docker compose up -d postgres

# Run Alembic migrations & idempotent demo seed (creates .demo-credentials.json)
cd d:\commerce-pilot\apps\api
$env:DATABASE_ADMIN_URL="postgresql+psycopg://commercepilot_admin:commercepilot_admin_dev@localhost:5433/commercepilot"
$env:DATABASE_URL="postgresql+psycopg://commercepilot_app:commercepilot_app_dev@localhost:5433/commercepilot"
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.scripts.seed
```

### 2. Locate Locally Generated Demo Credentials
```powershell
Get-Content d:\commerce-pilot\apps\api\.demo-credentials.json
```

### 3. Launch All Services (API + Worker + Web Dashboard)
Option A — Full Docker Compose stack:
```powershell
cd d:\commerce-pilot
docker compose up -d --build
```
Option B — Local dev processes (hot reload, against Docker PostgreSQL):
```powershell
# Terminal 1: FastAPI backend (http://localhost:8001)
cd d:\commerce-pilot\apps\api
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8001

# Terminal 2: Background PostgreSQL Outbox Worker
cd d:\commerce-pilot\apps\api
.\.venv\Scripts\python.exe -m app.modules.worker.runner

# Terminal 3: Next.js Dashboard (http://localhost:3000)
cd d:\commerce-pilot\apps\web
npm run dev
```

### 4. Open the Application
```powershell
Start-Process "http://localhost:3000/login"
```

### 5. Run Verification Tests, Lint & Typecheck
```powershell
# Backend lint, typecheck & pytest (acceptance T01-T09 + WhatsApp contract + 60 EN/DE/FR scenarios)
cd d:\commerce-pilot\apps\api
.\.venv\Scripts\ruff.exe check app
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\pytest.exe ..\..\tests\backend -v

# Frontend typecheck & production build
cd d:\commerce-pilot\apps\web
npm run typecheck
npm run build
```

### 6. Stop Safely & Restart Without Losing Data
```powershell
# Stop containers cleanly (preserves commercepilot_pgdata and commercepilot_storage volumes!)
cd d:\commerce-pilot
docker compose stop

# Restart later with all orders, inventory & conversations intact
docker compose start
```

> **Note**: Do NOT run `docker compose down -v` during normal operation; `-v` deletes persistent volumes. For an intentional demo-only reset (blocked in production), run:
> `.\.venv\Scripts\python.exe -m app.scripts.reset_demo --confirm`

## Incident Rollback & Recovery Procedure
1. **Pause Automated Replies Immediately**: Click **Pause AI** in the dashboard topbar (or `POST /api/v1/settings/pause-ai?paused=true`). The live staff inbox remains fully operational.
2. **Inspect Failed Jobs**: Review **Settings & Health -> Outbox Jobs & Recovery Queue** for delivery or processing errors. Reconcile any pending orders before replaying failed jobs.
3. **Database Backup & Restore** (Daily encrypted backup target: RPO 24h / RTO 4h):
   ```powershell
   # Encrypted backup snapshot
   docker exec commercepilot-postgres pg_dump -U commercepilot_admin commercepilot | Out-File -Encoding utf8 backup.sql
   ```
4. **Resume Only After Owner Approval**: Re-enable AI replies only after verifying stock consistency and obtaining merchant owner sign-off.
