# CommercePilot AI — Build Status & Verification Record

**Target Scope**: International WhatsApp AI Sales Assistant for clothing & retail merchants across **UK, USA, Australia, Germany, and European countries** (multi-currency GBP/USD/AUD/EUR, multi-timezone, international delivery zones & postcodes, English / German / French + RTL-safe UI).

## Milestone Checklist

| Milestone | Scope / Requirements | Status | Verification Evidence |
| --- | --- | --- | --- |
| M1. Monorepo & Demo Infrastructure | Docker Compose, PostgreSQL 16 + non-owner RLS role (`commercepilot_app`), `.env.example`, pinned deps & lockfiles, health/ready, idempotent seed (UK & Berlin stores), guarded demo reset | Verified | Alembic `0001_initial_schema` upgraded cleanly; `seed.py` ran twice idempotently; `docker compose stop/start` persistence verified |
| M2. Core Schema, RLS & Transactional Checkout | FR-06..FR-08, FR-13..FR-17, integer minor units + ISO currency, CSV preview/commit with digest & reservation safety, quotes with 15m TTL & HMAC confirmation token, sorted `FOR UPDATE` row locks & business-scoped idempotency | Verified | `test_t02`, `test_t04`, `test_t05`, `test_t06`, `test_rls_and_wrong_store_file_isolation` passed on PostgreSQL 16 |
| M3. Identity, Onboarding & Security | FR-01..FR-05, PBKDF2-HMAC-SHA256 auth + server sessions + CSRF + OIDC adapter + owner MFA check, role enforcement, instant session revocation, suspension/offboarding, provider operator expiring approval | Verified | `test_t01_onboarding_block_and_session_revocation` passed; startup prod guard implemented |
| M4. LangGraph Agent, Knowledge & Worker | FR-09..FR-12, AI-01..AI-03, FR-22, LangGraph bounded workflow (max 4 tools, 1 repair), Gemini + deterministic offline provider, FAQ/PDF chunked retrieval + conflict escalation, durable PG outbox worker with leases/retries/per-chat lock, optional n8n workflow | Verified | `test_t03`, `test_t07`, `test_t09`, `test_worker_crash_lease_recovery`, `test_60_international_scenarios_deterministic` (60/60 EN/DE/FR) passed |
| M5. WhatsApp Cloud API & Channel Rules | FR-18..FR-21, Meta Graph API v25.0 (configurable), raw-bytes `X-Hub-Signature-256`, 24h service window, opt-outs, templates, unsupported media, simulator adapter | Verified (mocked contract); Live Meta pending | 4/4 `test_whatsapp_contract.py` tests passed; external sends disabled by default (`WHATSAPP_EXTERNAL_SENDS_ENABLED=false`) |
| M6. International Merchant Dashboard & Simulator | Section 6 screens (Overview, 3-pane Inbox, Products, Orders, Customers, Knowledge & Testing, Settings & Health, Onboarding, Isolated Simulator), OpenAPI typed client (`src/lib/api-types.ts`), deep green + light neutral UI, `dir="auto"` | Verified (build & typecheck) | `openapi-typescript`, `tsc --noEmit` (0 errors), `next build` (12/12 routes built cleanly) |
| M7. Verification, 60 Scenarios & E2E | T01–T09, worker crash recovery, wrong-store file retrieval, delayed event after handover, offline no-internet demo, 60 EN/DE/FR scenarios, 10-chat load check, Playwright E2E spec | Backend 17/17 Verified; Playwright E2E spec written (unrun against live browser) | `pytest tests/backend -v`: 17/17 passed (22.82s); 10-chat load check: median 156ms, p95 359ms, max 360ms; `ruff` 0 errors; `mypy` 0 errors |
| M8. Documentation & Handover | `docs/REQUIREMENTS.md`, `docs/ARCHITECTURE.md`, `docs/WHATSAPP_SETUP.md`, `docs/IDENTITY_SECURITY.md`, `docs/RUNBOOK.md`, `docs/DEMO_SCRIPT.md`, `README.md` | Verified | All documentation files delivered |

## Pending Production & External Checks (Not Claimed Live)
- Live Meta WhatsApp Business Account (WABA), phone number registration, and approved message templates (`WHATSAPP_EXTERNAL_SENDS_ENABLED=false` by default).
- Live Google Gemini API evaluation & human merchant review of the 60 scenarios (deterministic offline fixture pass rate: 60/60; live Gemini model evaluation requires a production `GEMINI_API_KEY`).
- Running `tests/e2e/merchant_shopper.spec.ts` with Playwright against live running `web` + `api` containers across 360/768/1440px viewports (Playwright npm browser binaries are not installed in this environment).
- Production OIDC IdP connection with owner MFA, TLS termination, secrets manager, and encrypted daily PostgreSQL backups.
