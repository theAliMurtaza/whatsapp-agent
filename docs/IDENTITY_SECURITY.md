# Identity, Access Control & Multi-Tenant Security

## Authentication & Sessions
- **Local Demo Auth (`AUTH_PROVIDER=local`)**: Passwords hashed using PBKDF2-HMAC-SHA256 (310,000 iterations, random 16-byte salt) in `apps/api/app/core/security.py`. Sessions are opaque 256-bit random tokens stored as SHA-256 hashes in `user_sessions` and delivered in `HttpOnly`, `SameSite=Lax` cookies (`Secure=true` enforced in production).
- **Production Managed Sign-In (`AUTH_PROVIDER=oidc`)**: `OIDCAdapter` (`apps/api/app/core/security.py`) generates authorization URLs requesting MFA (`acr_values`) and validates owner MFA claims (`amr` containing `mfa`/`otp`/`webauthn`/`hwk`).
- **Startup Production Guard**: `Settings.validate_startup()` (`apps/api/app/core/config.py`) aborts startup in `APP_ENV=production` if default secrets, `ENABLE_DEMO_MODE=true`, `COOKIE_SECURE=false`, or incomplete OIDC/Gemini credentials are present. Interactive `/docs` and `/redoc` routes are disabled in production.

## CSRF Protection
- Every server-side session carries a cryptographically random `csrf_token` returned via `/api/v1/auth/login` and `/api/v1/auth/me`.
- Cookie-authenticated mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`) must supply a matching `X-CSRF-Token` header (`apps/api/app/modules/identity/deps.py`).

## Role Enforcement & Instant Session Revocation
- **Merchant Owner (`owner`)**: Full control over staff, settings, pricing, CSV imports, policies, orders, customer exports, automations, and global AI pause.
- **Support Agent (`support_agent`)**: Can work inbox conversations, view orders, and record fulfilment updates; blocked (`403`) from exporting customer lists, editing prices/catalog, revoking staff, or changing settings.
- **Provider Operator (`is_provider_operator`)**: Can create workspaces and diagnose health; blocked (`403`) from viewing customer conversations or profiles unless the merchant owner issues an explicit, time-limited `OperatorAccessGrant` (every access is audit-logged).
- **Instant Revocation (FR-01)**: `POST /api/v1/settings/staff/{user_id}/revoke` marks the membership `revoked` and sets `revoked_at` on all active `user_sessions` in the same transaction; the revoked user's next API call fails immediately.

## Database Row Level Security (RLS) & File Isolation
- The runtime API and background worker connect as the non-owner, `NOBYPASSRLS` PostgreSQL role `commercepilot_app` (created in `infra/postgres/init-roles.sql` and `0001_initial_schema.py`).
- Every authenticated request and every worker job executes `set_tenant_context(db, business_id)` inside the transaction, setting transaction-local `app.current_business_id`. PostgreSQL RLS policies deny cross-tenant reads and writes at the database engine level.
- Uploaded files are stored under `storage/<business_id>/<uuid>_<safe_name>` and verified against parent-directory containment in `LocalFileStorage.read_bytes()`.
- Routine structured logs pass through `redact_dict()` (`apps/api/app/core/logging.py`), scrubbing raw addresses, tokens, secrets, and message bodies.
