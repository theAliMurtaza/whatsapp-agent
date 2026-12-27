# CommercePilot AI — Architecture & Order Execution Trace

## System Architecture (International Edition: UK, USA, Australia, Germany & Europe)

```mermaid
flowchart LR
    Shopper["International Shopper\n(WhatsApp / Simulator)\nEN · DE · FR"] --> Channel["Channel Adapter\nMeta Cloud API v25.0\nor Local Simulator"]
    Channel --> API["FastAPI Modular Backend\n(apps/api)"]
    Dashboard["Merchant Dashboard\nNext.js App Router\n(apps/web)"] --> API
    API --> PG["PostgreSQL 16\n(RLS + Row Locks +\nOutbox + FTS)"]
    Worker["Python Outbox Worker\n(apps/api/app/modules/worker)"] --> PG
    Worker --> Agent["LangGraph Bounded Agent\n(max 4 tools, 1 repair)"]
    Agent --> LLM["Replaceable LLM Adapter\nGemini API or\nOffline Deterministic"]
    Agent --> Checkout["Transactional Checkout\n(Minor Units + ISO Currency +\nHMAC Confirmation Token)"]
    Checkout --> PG
    Worker -. "Optional Alert Only" .-> N8N["Client-Managed n8n\nLow-Stock Webhook"]
    API --> Storage["Tenant-Scoped Storage\n(PDFs / Policy Files)"]
```

## How One Inbound Message Becomes a Confirmed Order

Read these exact files in order to follow the full lifecycle of a single sale:

1. **Channel Ingestion & Deduplication** — `apps/api/app/modules/channel/router.py` & `apps/api/app/modules/channel/whatsapp.py`
   - Meta webhooks hit `POST /webhooks/whatsapp` (verifying `X-Hub-Signature-256` over raw request bytes) or local demo chats hit `POST /api/v1/simulator/send`.
   - `ingest_inbound_message()` resolves the active merchant workspace, enforces unique `(business_id, provider_message_id)`, updates `last_inbound_at` (opening the 24-hour WhatsApp service window), handles `STOP` opt-outs, and writes a durable `OutboxEvent(event_type="process_inbound_message")` in PostgreSQL before acknowledging.
2. **Durable Outbox Worker & Per-Chat Serialization** — `apps/api/app/modules/worker/processor.py` & `apps/api/app/modules/worker/runner.py`
   - `process_next_outbox_event()` claims one job via `SELECT ... FOR UPDATE SKIP LOCKED` with a timed lease (`leased_until`), immediately scopes PostgreSQL Row Level Security (`set_tenant_context(db, business_id)`), and locks the conversation row (`FOR UPDATE`) so turns for the same shopper never race.
3. **Bounded LangGraph Sales Assistant** — `apps/api/app/modules/agent/graph.py`, `providers.py`, `tools.py`, `prompts.py`
   - `run_agent_turn()` executes `load_context -> check_pause -> route_and_plan -> execute_tools -> compose_response -> recheck_before_send`.
   - Typed Pydantic tools (`search_products`, `update_cart`, `prepare_quote`, `get_policy`, `get_order_status`, `request_handover`) inject `business_id` and `customer_id` exclusively from trusted backend context.
   - `search_products` queries active in-stock variants within the shopper's stated budget and persists `ordered_result_ids` in `conversations.agent_state` so ordinal replies ("the first one" / "das erste" / "le premier") resolve deterministically.
   - `update_cart` updates `cart_lines` without reserving stock and supersedes any active quote.
4. **Versioned Quote & Opaque Confirmation Token** — `apps/api/app/modules/checkout/service.py` & `apps/api/app/core/security.py`
   - `create_quote_for_cart()` validates required international address fields and delivery zone fees (`business.delivery_zones`), computes integer minor-unit totals (`subtotal_minor + delivery_fee_minor = total_minor`), saves a 15-minute versioned `Quote`, and signs an opaque HMAC confirmation token (`create_confirmation_token`) bound to `(business_id, channel_id, customer_id, quote_id, quote_version, expires_at)`.
   - Ambiguous free-form replies like `"OK"` are intercepted by the agent and never invoke the confirmation handler.
5. **Atomic Transactional Order Confirmation** — `apps/api/app/modules/checkout/service.py` (`confirm_quote_order`)
   - When the shopper clicks **Confirm Order**, the verified confirmation handler checks business-scoped idempotency (`(business_id, idempotency_key)`), verifies the HMAC token & quote expiry, re-checks delivery fees & item prices, and acquires sorted `SELECT ... FOR UPDATE` row locks on all `variants` rows.
   - In a single PostgreSQL transaction it increments `reserved_qty`, writes `StockMovement(movement_type="reserve")`, inserts `Order` + `OrderLine` snapshots, marks the quote `accepted`, and queues exactly one `order_receipt`, one `staff_alert`, and (if threshold crossed) one `low_stock_alert` outbox job.
6. **Pre-Send Recheck & Outbound Delivery** — `apps/api/app/modules/worker/processor.py` (`_send_and_record_message`)
   - Immediately before sending, the worker re-checks `business.ai_paused`, `conversation.mode`, `customer.opted_out`, and the 24-hour service window, dispatches through the active `ChannelAdapter`, and records a `DeliveryAttempt`.
7. **Merchant Fulfilment & Reporting** — `apps/api/app/modules/checkout/router.py` & `apps/api/app/modules/reporting/router.py`
   - Staff manage dispatch (`on_hand` & `reserved` reduced together), cancellations (releasing reservation exactly once), delivery/return outcomes, and separate payment collection in the Next.js dashboard (`apps/web/src/app/(dashboard)/orders/page.tsx`).
