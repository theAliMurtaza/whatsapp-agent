# CommercePilot AI — International WhatsApp Sales Assistant

CommercePilot AI is a multi-tenant WhatsApp AI sales assistant and merchant operations dashboard built for retail & apparel clients across the **United Kingdom, United States, Australia, Germany, and European countries**.

## Key Capabilities
- **Multi-Region & Multi-Currency**: Native integer minor-unit pricing and formatting for **GBP, USD, AUD, EUR** (and configurable ISO currencies), store-local time zones (`Europe/London`, `America/New_York`, `Australia/Sydney`, `Europe/Berlin`, `Europe/Paris`), regional postcodes/ZIPs, and zone-based delivery fees.
- **Multilingual Sales Agent**: Bounded **LangGraph** workflow (`apps/api/app/modules/agent`) supporting **English, German, and French** (plus `dir="auto"` RTL-safe chat UI), backed by a replaceable **Gemini** function-calling adapter and a zero-key **Deterministic Offline** provider.
- **Transactional Checkout & Inventory Integrity**: PostgreSQL 16 with **Row Level Security (RLS)** on a non-owner runtime role, sorted `SELECT ... FOR UPDATE` row locks preventing last-unit overselling, short-lived HMAC-signed confirmation tokens, business-scoped idempotency, and a durable leased outbox worker.
- **Merchant Dashboard**: Responsive Next.js App Router + Tailwind + TanStack Query UI with Overview KPIs, 3-pane Live Inbox, Products & CSV Preview/Commit, Orders & Fulfilment, GDPR-masked Customers, Knowledge Base & Sandbox Tester, Settings & Health, and an isolated Chat Simulator.
- **Meta WhatsApp Cloud API Ready**: Configurable Graph API `v25.0`, raw-bytes `X-Hub-Signature-256` verification, 24-hour customer service window & opt-out enforcement, and approved template support (external sends **disabled by default**).

## Documentation
- [Architecture & Order Flow Trace](docs/ARCHITECTURE.md)
- [Requirements Traceability Matrix](docs/REQUIREMENTS.md)
- [Operations, PowerShell Commands & Rollback Runbook](docs/RUNBOOK.md)
- [Two-Minute International Client Demo Script](docs/DEMO_SCRIPT.md)
- [Identity, OIDC, CSRF & RLS Security](docs/IDENTITY_SECURITY.md)
- [Meta WhatsApp Cloud API Setup](docs/WHATSAPP_SETUP.md)
- [Build Status](docs/BUILD_STATUS.md)
