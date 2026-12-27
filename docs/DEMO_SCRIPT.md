# Two-Minute International Client Demo Script

**Target Audience**: Clothing & lifestyle retailers in the **UK, USA, Australia, Germany, and European countries**.

### 0:00 – 0:20 | Sign In & International Setup
1. Open `http://localhost:3000/login` and sign in as **Northgate Apparel UK** (`owner@northgate-uk.demo`).
2. Point out the unmistakable **Demo / Simulator Banner**, active **LLM Provider** badge (`offline_deterministic` — zero paid keys needed for the demo; switchable to Gemini), and the **Store Switcher** showing **Northgate Apparel UK (GBP / Europe/London)** alongside an isolated **Atelier Nord Berlin (EUR / Europe/Berlin)** workspace.
3. Briefly open **Settings & Health** to show one-click international market presets (**United Kingdom GBP**, **United States USD**, **Australia AUD**, **Germany EUR**, **EU General EUR**) and delivery zone rates.

### 0:20 – 1:10 | End-to-End Sale in the Chat Simulator
1. Click **Start demo** in the topbar to open `/simulator` with a fresh shopper.
2. Send: `"Hi, do you have a black oversized t-shirt in Large under £50?"`
   - Highlight that **only** `BLK-CLASSIC-L` (£35.00, 1 available) appears — sold-out `BLK-PREMIUM-L` (£45.00) and over-budget `BLK-STUDIO-L` (£65.00) are excluded, and delivery is stated separately.
3. Send: `"I'll take the first one."` -> Assistant resolves the ordinal reference to `BLK-CLASSIC-L` and asks one focused question at a time.
4. Send: `"Oliver Bennett, 24 Baker Street, London, W1U 3BW"` -> Backend returns a versioned 15-minute quote: **£35.00 subtotal + £5.00 London delivery = £40.00 due**, with **Confirm Order / Edit / Cancel** buttons.
5. Type `"OK"` -> Show that an ambiguous reply **never** creates an order.
6. Click **Confirm Order** -> Instant public order reference (`CP-UK-...`), stock reserved atomically (0 available), order receipt queued.

### 1:10 – 1:35 | Concurrency Stock Protection & Multi-Language Proof
1. Click **Switch to Shopper 2**, try buying the same last unit -> blocked cleanly with in-stock alternatives (protected by PostgreSQL `SELECT ... FOR UPDATE` row locks).
2. Click the **German** or **French** quick-prompt chip to show native multi-language support for European clients.

### 1:35 – 2:00 | Merchant Fulfilment & Human Takeover
1. Open **Orders**: click **Dispatch**, **Delivered**, and **Collect Payment** separately.
2. Back in **Simulator**, click **Complaint / Exchange -> Handover** -> AI immediately pauses and transfers to staff.
3. Open **Live Inbox** (3-pane view): show the handover summary, add a private **Internal Note** (amber), reply to the shopper, and show that **Resume AI** requires an explicit staff click.
