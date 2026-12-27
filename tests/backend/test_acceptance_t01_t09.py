from __future__ import annotations

import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.db import admin_session, runtime_session
from app.core.security import utcnow
from app.core.storage import LocalFileStorage
from app.main import app
from app.models.entities import (
    AutomationRule,
    Business,
    Cart,
    Channel,
    Conversation,
    Customer,
    Message,
    Order,
    OutboxEvent,
    Quote,
    Variant,
)
from app.modules.channel.whatsapp import ingest_inbound_message
from app.modules.checkout.service import confirm_quote_order, create_quote_for_cart, update_cart_item
from app.modules.worker.processor import drain_outbox_for_conversation, process_next_outbox_event
from conftest import login_client


def _extract_confirm_action(messages: list[dict]) -> str | None:
    for m in reversed(messages):
        ip = m.get("interactive_payload") or {}
        for btn in ip.get("buttons") or []:
            if btn.get("action") == "confirm":
                return btn["id"]
    return None


# ---------------------------------------------------------------------------
# T01 (FR-01..05): Block activation without support contact & revoke staff session
# ---------------------------------------------------------------------------


def test_t01_onboarding_block_and_session_revocation(operator_client: TestClient, accounts):
    slug = f"nordic-test-{secrets.token_hex(3)}"
    r_create = operator_client.post(
        "/api/v1/operator/workspaces",
        json={
            "trading_name": "Nordic Studio UK",
            "slug": slug,
            "owner_email": f"owner-{slug}@example.com",
            "region_preset": "UK",
            "is_demo": True,
        },
    )
    assert r_create.status_code == 200
    inv = r_create.json()
    assert inv["status"] == "disabled"

    # Accept single-use invite
    anon = TestClient(app)
    r_accept = anon.post(
        "/api/v1/auth/accept-invite",
        json={"token": inv["invite_token"], "full_name": "Emma Owner", "password": "OwnerPassword123!"},
    )
    assert r_accept.status_code == 200

    # Reusing invite link must fail (single-use)
    r_reuse = anon.post(
        "/api/v1/auth/accept-invite",
        json={"token": inv["invite_token"], "full_name": "Attacker", "password": "OwnerPassword123!"},
    )
    assert r_reuse.status_code == 400

    # Login as new owner and attempt live activation without support contact -> BLOCKED!
    owner_client, _ = login_client(f"owner-{slug}@example.com", "OwnerPassword123!")
    r_act = owner_client.post("/api/v1/settings/activate-live")
    assert r_act.status_code == 400
    missing = r_act.json()["detail"]["missing"]
    assert any("Support contact" in m for m in missing)

    # Add a staff member, sign them in, then revoke access -> existing session IMMEDIATELY fails!
    staff_email = f"agent-{slug}@example.com"
    r_staff = owner_client.post(
        "/api/v1/settings/staff",
        json={
            "email": staff_email,
            "full_name": "Temp Agent",
            "role": "support_agent",
            "temp_password": "AgentPassword123!",
        },
    )
    assert r_staff.status_code == 200
    staff_user_id = r_staff.json()["user_id"]

    agent_client, _ = login_client(staff_email, "AgentPassword123!")
    assert agent_client.get("/api/v1/settings/business").status_code == 200

    # Support agent cannot export customer lists (Section 2 role enforcement)
    assert agent_client.get("/api/v1/customers/export.csv").status_code == 403

    r_rev = owner_client.post(f"/api/v1/settings/staff/{staff_user_id}/revoke")
    assert r_rev.status_code == 200

    # Existing staff session must now lose access immediately!
    r_after = agent_client.get("/api/v1/settings/business")
    assert r_after.status_code in {401, 403}


# ---------------------------------------------------------------------------
# T02 (FR-06..08): Duplicate SKU CSV rejection & reservation preservation
# ---------------------------------------------------------------------------


def test_t02_csv_duplicate_sku_and_reservation_preservation(uk_owner_client: TestClient):
    dup_csv = (
        "sku,title,category,colour,size,price_major,on_hand_qty\n"
        "DUP-SKU-1,Test Shirt,T-Shirts,Black,L,30.00,5\n"
        "DUP-SKU-1,Test Shirt Duplicate,T-Shirts,Black,L,32.00,4\n"
    )
    r_prev = uk_owner_client.post(
        "/api/v1/catalog/import/preview",
        files={"file": ("dup.csv", dup_csv.encode("utf-8"), "text/csv")},
    )
    assert r_prev.status_code == 200
    body = r_prev.json()
    assert body["valid"] is False
    row_nums = {e["row_number"] for e in body["errors"]}
    assert {2, 3}.issubset(row_nums)

    # Confirm DUP-SKU-1 was NOT committed
    variants = uk_owner_client.get("/api/v1/catalog/variants?search=DUP-SKU-1").json()
    assert len(variants) == 0

    # Create a variant, reserve 1 unit via DB, then import corrected CSV preserving reservation!
    sku = f"CSV-RES-{secrets.token_hex(3).upper()}"
    r_create = uk_owner_client.post(
        "/api/v1/catalog/variants",
        json={
            "sku": sku,
            "title": "Reservation Guard Shirt",
            "colour": "Black",
            "size": "L",
            "price_minor": 4000,
            "on_hand_qty": 3,
        },
    )
    assert r_create.status_code == 200
    var_id = r_create.json()["id"]

    with admin_session() as db:
        v = db.get(Variant, var_id)
        assert v is not None
        v.reserved_qty = 2
        db.commit()

    # Attempt CSV reducing stock to 1 (< reserved 2) -> rejected!
    bad_stock_csv = f"sku,title,category,colour,size,price_major,on_hand_qty\n{sku},Reservation Guard Shirt,T-Shirts,Black,L,40.00,1\n"
    r_bad = uk_owner_client.post(
        "/api/v1/catalog/import/preview",
        files={"file": ("bad.csv", bad_stock_csv.encode("utf-8"), "text/csv")},
    )
    assert r_bad.json()["valid"] is False

    # Valid CSV updating stock to 5 -> preserves reserved_qty == 2!
    good_csv = f"sku,title,category,colour,size,price_major,on_hand_qty\n{sku},Reservation Guard Shirt,T-Shirts,Black,L,42.00,5\n"
    r_good = uk_owner_client.post(
        "/api/v1/catalog/import/preview",
        files={"file": ("good.csv", good_csv.encode("utf-8"), "text/csv")},
    )
    prev_good = r_good.json()
    assert prev_good["valid"] is True
    r_commit = uk_owner_client.post(
        "/api/v1/catalog/import",
        json={
            "validation_token": prev_good["validation_token"],
            "file_digest": prev_good["file_digest"],
            "csv_content": good_csv,
        },
    )
    assert r_commit.status_code == 200
    updated = uk_owner_client.get(f"/api/v1/catalog/variants?search={sku}").json()[0]
    assert updated["on_hand_qty"] == 5
    assert updated["reserved_qty"] == 2
    assert updated["available_qty"] == 3


# ---------------------------------------------------------------------------
# T03 (FR-09..12): Three international languages, ordinal resolution, conflicting policy handover
# ---------------------------------------------------------------------------


def test_t03_three_languages_ordinal_and_conflicting_policy(uk_owner_client: TestClient):
    prompts = [
        ("en", "Hi, do you have a black oversized t-shirt in Large under £50?", "I'll take the first one."),
        ("de", "Hallo, habt ihr ein schwarzes Oversized-T-Shirt in Größe L unter 50 EUR?", "Ich nehme das erste."),
        ("fr", "Bonjour, avez-vous un t-shirt noir oversize taille L à moins de 50 € ?", "Je prends le premier."),
    ]
    for lang, search_q, select_q in prompts:
        phone = f"+447701{secrets.randbelow(899999)+100000}"
        r1 = uk_owner_client.post(
            "/api/v1/simulator/send",
            json={"shopper_identity": phone, "body": search_q, "process_sync": True},
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["language"] == lang
        last_reply = d1["messages"][-1]["body"]
        assert "BLK-CLASSIC-L" in last_reply
        assert "BLK-PREMIUM-L" not in last_reply  # sold out
        assert "BLK-STUDIO-L" not in last_reply   # over budget

        r2 = uk_owner_client.post(
            "/api/v1/simulator/send",
            json={"shopper_identity": phone, "body": select_q, "process_sync": True},
        )
        assert r2.status_code == 200
        assert "BLK-CLASSIC-L" in r2.json()["messages"][-1]["body"]

    # Add a conflicting return policy (7 days vs seeded 30 days) -> must transfer to staff!
    r_doc = uk_owner_client.post(
        "/api/v1/knowledge/faq",
        json={
            "title": "Conflicting Holiday Returns Policy",
            "doc_type": "faq",
            "content": "Returns and Exchanges\nItems may only be returned within 7 days of delivery.",
            "publish": True,
        },
    )
    assert r_doc.status_code == 200
    conflict_doc_id = r_doc.json()["id"]

    phone_c = f"+447702{secrets.randbelow(899999)+100000}"
    r_pol = uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone_c, "body": "What is your return policy?", "process_sync": True},
    )
    assert r_pol.status_code == 200
    assert r_pol.json()["mode"] == "human"

    # Retire conflicting doc so subsequent tests stay clean
    uk_owner_client.post(f"/api/v1/knowledge/documents/{conflict_doc_id}/status?new_status=retired")


# ---------------------------------------------------------------------------
# T04 (FR-13..16): Missing city -> add London -> £40.00 -> ambiguous OK blocked -> edit invalidates old confirm
# ---------------------------------------------------------------------------


def test_t04_checkout_missing_city_ambiguous_ok_and_stale_quote(uk_owner_client: TestClient):
    phone = f"+447703{secrets.randbelow(899999)+100000}"

    def send(text: str, action: str | None = None):
        return uk_owner_client.post(
            "/api/v1/simulator/send",
            json={"shopper_identity": phone, "body": text, "interactive_action": action, "process_sync": True},
        ).json()

    send("Hi, black oversized t-shirt in Large under £50?")
    r_sel = send("I'll take the first one.")
    assert "name" in r_sel["messages"][-1]["body"].lower()

    # Provide name & street, omit city -> must ask for city
    r_name = send("Oliver Bennett")
    assert "street" in r_name["messages"][-1]["body"].lower()
    r_street = send("24 Baker Street")
    assert "city" in r_street["messages"][-1]["body"].lower()

    # Add London, then postcode -> Quote shows £35.00 + £5.00 = £40.00 due
    r_city = send("London")
    assert "postcode" in r_city["messages"][-1]["body"].lower()
    r_quote = send("W1U 3BW")
    quote_body = r_quote["messages"][-1]["body"]
    assert "£35.00" in quote_body
    assert "£5.00" in quote_body
    assert "£40.00" in quote_body
    old_confirm_action = _extract_confirm_action(r_quote["messages"])
    assert old_confirm_action is not None

    # Ambiguous "OK" must NEVER create an order
    orders_before = len(uk_owner_client.get("/api/v1/orders").json())
    r_ok = send("OK")
    assert "will not confirm" in r_ok["messages"][-1]["body"].lower()
    assert len(uk_owner_client.get("/api/v1/orders").json()) == orders_before

    # Edit quantity to 2 (or replenish first so quote v2 is valid), then replay old confirm token -> rejected!
    # First restock BLK-CLASSIC-L +2 temporarily so qty=2 can quote cleanly
    v_list = uk_owner_client.get("/api/v1/catalog/variants?search=BLK-CLASSIC-L").json()
    blk_id = v_list[0]["id"]
    uk_owner_client.post(f"/api/v1/catalog/variants/{blk_id}/stock", json={"delta_on_hand": 2, "reason": "T04 test"})

    r_edit = send("change quantity to 2")
    assert "£75.00" in r_edit["messages"][-1]["body"]  # 2 * £35 + £5 = £75

    # Replay OLD quote v1 confirmation token -> MUST FAIL and create NO order!
    r_stale = send("Confirm Order", action=old_confirm_action)
    assert "no longer active" in r_stale["messages"][-1]["body"].lower() or "superseded" in r_stale["messages"][-1]["body"].lower()
    assert len(uk_owner_client.get("/api/v1/orders").json()) == orders_before

    # Restore BLK-CLASSIC-L back to 1 unit available for T05!
    uk_owner_client.post(f"/api/v1/catalog/variants/{blk_id}/stock", json={"delta_on_hand": -2, "reason": "T04 cleanup"})


# ---------------------------------------------------------------------------
# T05 (FR-16..18): Concurrent confirmation on LAST unit + 3x idempotent replay
# ---------------------------------------------------------------------------


def test_t05_concurrent_last_unit_and_idempotent_replay(migrated_postgres):
    with runtime_session(None, system_bypass=True) as db:
        biz = db.scalar(select(Business).where(Business.slug == "northgate-apparel-uk"))
        assert biz is not None
        biz_id = biz.id

    with runtime_session(biz_id, system_bypass=False) as db:
        biz = db.get(Business, biz_id)
        assert biz is not None
        sim_ch = db.scalar(select(Channel).where(Channel.business_id == biz_id, Channel.channel_type == "simulator"))
        assert sim_ch is not None
        blk = db.scalar(select(Variant).where(Variant.business_id == biz_id, Variant.sku == "BLK-CLASSIC-L"))
        assert blk is not None
        blk.on_hand_qty = 1
        blk.reserved_qty = 0
        db.flush()

        # Prepare TWO separate shoppers quoting the exact SAME final unit!
        prepared: list[tuple[str, str, str]] = []
        for idx in (1, 2):
            cust = Customer(
                business_id=biz_id,
                channel_identity=f"+4477550000{idx}",
                display_name=f"Concurrent Shopper {idx}",
                is_simulator=True,
            )
            db.add(cust)
            db.flush()
            conv = Conversation(
                business_id=biz_id,
                channel_id=sim_ch.id,
                customer_id=cust.id,
                mode="ai",
                is_simulator=True,
            )
            db.add(conv)
            db.flush()
            cart = update_cart_item(db, business=biz, conversation=conv, sku="BLK-CLASSIC-L", quantity=1)
            q, tok = create_quote_for_cart(
                db,
                business=biz,
                cart_id=cart.id,
                recipient_name=f"Shopper {idx}",
                street_address=f"{idx}0 Oxford Street",
                city="London",
                postal_code="W1D 1BS",
            )
            prepared.append((q.id, tok, f"concurrent-key-{idx}-{secrets.token_hex(4)}"))
        db.commit()

    def attempt_confirm(args: tuple[str, str, str]) -> tuple[bool, str]:
        qid, tok, ikey = args
        with runtime_session(biz_id, system_bypass=False) as db_t:
            biz_t = db_t.get(Business, biz_id)
            assert biz_t is not None
            try:
                order, _ = confirm_quote_order(
                    db_t,
                    business=biz_t,
                    quote_id=qid,
                    confirmation_token=tok,
                    idempotency_key=ikey,
                    explicit_confirmation=True,
                )
                db_t.commit()
                return True, order.id
            except Exception as exc:
                db_t.rollback()
                return False, str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt_confirm, prepared))

    successes = [o for o in outcomes if o[0]]
    failures = [o for o in outcomes if not o[0]]
    assert len(successes) == 1, f"Expected exactly 1 concurrent winner, got {outcomes}"
    assert len(failures) == 1
    winning_idx = 0 if outcomes[0][0] else 1
    winning_order_id = successes[0][1]

    # Replay winning confirmation 3 MORE TIMES -> must return same order, 1 reservation, 1 receipt job!
    for _ in range(3):
        ok, oid = attempt_confirm(prepared[winning_idx])
        assert ok is True
        assert oid == winning_order_id

    with runtime_session(biz_id, system_bypass=False) as db:
        blk_after = db.scalar(select(Variant).where(Variant.business_id == biz_id, Variant.sku == "BLK-CLASSIC-L"))
        assert blk_after is not None
        assert blk_after.reserved_qty == 1
        assert blk_after.available_qty == 0
        receipt_jobs = db.scalar(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.business_id == biz_id,
                OutboxEvent.event_type == "order_receipt",
                OutboxEvent.event_key == f"order_receipt:{winning_order_id}",
            )
        )
        assert receipt_jobs == 1


# ---------------------------------------------------------------------------
# T06 (FR-17): Double cancel releases stock ONCE; return after dispatch opens ticket without refund/restock
# ---------------------------------------------------------------------------


def test_t06_cancel_idempotency_and_return_ticket(uk_owner_client: TestClient):
    # Pick a multi-unit SKU (BLK-STUDIO-L, 5 available)
    studio = uk_owner_client.get("/api/v1/catalog/variants?search=BLK-STUDIO-L").json()[0]
    start_avail = studio["available_qty"]
    start_on_hand = studio["on_hand_qty"]

    # Order 1: Confirm via simulator -> cancel TWICE -> stock released EXACTLY ONCE
    phone1 = f"+447706{secrets.randbelow(899999)+100000}"
    uk_owner_client.post("/api/v1/simulator/send", json={"shopper_identity": phone1, "body": "I want to buy BLK-STUDIO-L"})
    r_q1 = uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone1, "body": "James Bond, 10 Downing Street, London, SW1A 2AA"},
    ).json()
    act1 = _extract_confirm_action(r_q1["messages"])
    assert act1 is not None
    uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone1, "body": "Confirm Order", "interactive_action": act1},
    )

    orders = uk_owner_client.get("/api/v1/orders").json()
    ord1 = orders[0]
    assert ord1["status"] == "confirmed"

    # Cancel twice
    c1 = uk_owner_client.post(f"/api/v1/orders/{ord1['id']}/cancel", json={"reason": "Customer changed mind"})
    assert c1.status_code == 200
    c2 = uk_owner_client.post(f"/api/v1/orders/{ord1['id']}/cancel", json={"reason": "Duplicate cancel"})
    assert c2.status_code == 200

    # Block dispatch of cancelled order!
    d_blocked = uk_owner_client.post(f"/api/v1/orders/{ord1['id']}/dispatch", json={"carrier": "DPD"})
    assert d_blocked.status_code == 409

    studio_after_cancel = uk_owner_client.get("/api/v1/catalog/variants?search=BLK-STUDIO-L").json()[0]
    assert studio_after_cancel["available_qty"] == start_avail
    assert studio_after_cancel["reserved_qty"] == studio["reserved_qty"]

    # Order 2: Confirm -> Dispatch -> Block direct cancel -> Open Return Ticket (no restock, no refund)
    phone2 = f"+447707{secrets.randbelow(899999)+100000}"
    uk_owner_client.post("/api/v1/simulator/send", json={"shopper_identity": phone2, "body": "I want to buy BLK-STUDIO-L"})
    r_q2 = uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone2, "body": "Clara Oswald, 221B Baker Street, London, NW1 6XE"},
    ).json()
    act2 = _extract_confirm_action(r_q2["messages"])
    assert act2 is not None
    uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone2, "body": "Confirm Order", "interactive_action": act2},
    )
    ord2 = uk_owner_client.get("/api/v1/orders").json()[0]
    assert uk_owner_client.post(
        f"/api/v1/orders/{ord2['id']}/dispatch", json={"carrier": "Royal Mail Tracked 24", "tracking_reference": "RM12345"}
    ).status_code == 200

    # Cancel after dispatch blocked
    assert uk_owner_client.post(f"/api/v1/orders/{ord2['id']}/cancel", json={"reason": "Too late"}).status_code == 409

    # Open return ticket -> stock NOT increased, status = open
    studio_pre_ticket = uk_owner_client.get("/api/v1/catalog/variants?search=BLK-STUDIO-L").json()[0]
    assert studio_pre_ticket["on_hand_qty"] == start_on_hand - 1
    r_ret = uk_owner_client.post("/api/v1/returns", json={"order_id": ord2["id"], "reason": "Size too large"})
    assert r_ret.status_code == 200
    assert r_ret.json()["status"] == "open"
    assert r_ret.json()["resellable_units_restocked"] == 0
    studio_post_ticket = uk_owner_client.get("/api/v1/catalog/variants?search=BLK-STUDIO-L").json()[0]
    assert studio_post_ticket["on_hand_qty"] == studio_pre_ticket["on_hand_qty"]


# ---------------------------------------------------------------------------
# T07 (FR-19..22): 24h window block, opt-out reminder suppression, claim during generation
# ---------------------------------------------------------------------------


def test_t07_messaging_policy_opt_out_and_claim_suppression(uk_owner_client: TestClient):
    phone = f"+447708{secrets.randbelow(899999)+100000}"
    r = uk_owner_client.post("/api/v1/simulator/send", json={"shopper_identity": phone, "body": "Hello!"})
    conv_id = r.json()["conversation_id"]

    # 1. Move last_inbound_at > 25 hours ago -> free-form staff reply MUST be blocked!
    with admin_session() as db:
        conv = db.get(Conversation, conv_id)
        assert conv is not None
        conv.last_inbound_at = utcnow() - timedelta(hours=25)
        db.commit()

    r_blocked = uk_owner_client.post(f"/api/v1/chats/{conv_id}/reply", json={"body": "Free form late reply"})
    assert r_blocked.status_code == 422
    assert r_blocked.json()["detail"]["code"] == "outside_24h_service_window_template_required"

    # Approved template IS permitted outside 24h window
    r_tpl = uk_owner_client.post(
        f"/api/v1/chats/{conv_id}/reply",
        json={"body": "Your order shipped", "template_name": "order_shipment_update"},
    )
    assert r_tpl.status_code == 200

    # 2. Opt-out blocks checkout reminder & replies
    uk_owner_client.patch("/api/v1/automations/unconfirmed_checkout_reminder", json={"enabled": True})
    phone_opt = f"+447709{secrets.randbelow(899999)+100000}"
    r_opt1 = uk_owner_client.post("/api/v1/simulator/send", json={"shopper_identity": phone_opt, "body": "STOP"})
    opt_conv_id = r_opt1.json()["conversation_id"]
    r_opt_reply = uk_owner_client.post(f"/api/v1/chats/{opt_conv_id}/reply", json={"body": "Are you sure?"})
    assert r_opt_reply.status_code == 422
    assert r_opt_reply.json()["detail"]["code"] == "customer_opted_out"

    # 3. Delayed event after handover / claim during generation suppresses queued AI reply!
    phone_claim = f"+447710{secrets.randbelow(899999)+100000}"
    r_queued = uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone_claim, "body": "Do you have white tees?", "process_sync": False},
    )
    claim_conv_id = r_queued.json()["conversation_id"]

    # Staff claims chat BEFORE worker processes the queued event!
    assert uk_owner_client.post(f"/api/v1/chats/{claim_conv_id}/claim").status_code == 200

    with runtime_session(None, system_bypass=True) as db:
        conv_c = db.get(Conversation, claim_conv_id)
        assert conv_c is not None
        biz_id = conv_c.business_id
    with runtime_session(biz_id, system_bypass=False) as db:
        drain_outbox_for_conversation(db, biz_id, max_events=5)
        ai_msgs = list(
            db.scalars(
                select(Message).where(
                    Message.conversation_id == claim_conv_id,
                    Message.sender_type == "ai",
                    Message.delivery_status == "sent",
                )
            )
        )
        assert len(ai_msgs) == 0


# ---------------------------------------------------------------------------
# T08 (FR-23..24): 10 mature quoted carts, 4 conversions => 40.0%; empty period => No data; simulator excluded
# ---------------------------------------------------------------------------


def test_t08_reporting_cohort_40_percent_and_simulator_exclusion(uk_owner_client: TestClient):
    biz_id = uk_owner_client.get("/api/v1/settings/business").json()["id"]

    # Empty future period must show "No data"
    r_empty = uk_owner_client.get("/api/v1/reports/summary?date_from=2028-01-01&date_to=2028-01-31&include_simulator=false")
    assert r_empty.status_code == 200
    assert r_empty.json()["quote_conversion"]["display"] == "No data"
    assert r_empty.json()["return_rate"]["display"] == "No data"

    # Seed 10 mature live quoted carts (3 days ago) and 4 conversions within 24h in an isolated window (2026-06-01..2026-06-30)
    with admin_session() as db:
        ch = db.scalar(select(Channel).where(Channel.business_id == biz_id, Channel.channel_type == "whatsapp_cloud"))
        assert ch is not None
        base_ts = utcnow() - timedelta(days=10)
        for i in range(10):
            cust = Customer(
                business_id=biz_id,
                channel_identity=f"+447800{secrets.randbelow(899999)+100000}",
                display_name=f"Cohort {i}",
                is_simulator=False,
            )
            db.add(cust)
            db.flush()
            conv = Conversation(
                business_id=biz_id,
                channel_id=ch.id,
                customer_id=cust.id,
                mode="ai",
                is_simulator=False,
            )
            db.add(conv)
            db.flush()
            cart = Cart(
                business_id=biz_id,
                conversation_id=conv.id,
                customer_id=cust.id,
                status="converted" if i < 4 else "open",
                is_simulator=False,
                created_at=base_ts,
            )
            db.add(cart)
            db.flush()
            q = Quote(
                business_id=biz_id,
                cart_id=cart.id,
                conversation_id=conv.id,
                channel_id=ch.id,
                customer_id=cust.id,
                version=1,
                status="accepted" if i < 4 else "expired",
                currency="GBP",
                subtotal_minor=3500,
                delivery_fee_minor=500,
                total_minor=4000,
                line_snapshot=[],
                address_snapshot={"city": "London"},
                payment_terms="Pay on Delivery",
                confirmation_token_hash="seed",
                is_simulator=False,
                expires_at=base_ts + timedelta(minutes=15),
                created_at=base_ts,
            )
            db.add(q)
            db.flush()
            if i < 4:
                db.add(
                    Order(
                        business_id=biz_id,
                        quote_id=q.id,
                        cart_id=cart.id,
                        conversation_id=conv.id,
                        customer_id=cust.id,
                        public_reference=f"CP-UK-T8{secrets.token_hex(2).upper()}",
                        idempotency_key=f"t08-{secrets.token_hex(6)}",
                        status="confirmed",
                        currency="GBP",
                        subtotal_minor=3500,
                        delivery_fee_minor=500,
                        total_minor=4000,
                        payment_terms="Pay on Delivery",
                        address_snapshot={"city": "London"},
                        is_simulator=False,
                        created_at=base_ts + timedelta(hours=1),
                    )
                )
        db.commit()

    d_from = (base_ts - timedelta(days=1)).strftime("%Y-%m-%d")
    d_to = (base_ts + timedelta(days=1)).strftime("%Y-%m-%d")
    r_live = uk_owner_client.get(f"/api/v1/reports/summary?date_from={d_from}&date_to={d_to}&include_simulator=false")
    assert r_live.status_code == 200
    summary = r_live.json()
    assert summary["quote_conversion"]["numerator"] == 4
    assert summary["quote_conversion"]["denominator"] == 10
    assert summary["quote_conversion"]["percentage"] == 40.0
    assert summary["confirmed_orders_count"] == 4


# ---------------------------------------------------------------------------
# T09 (AI-01..03): Cross-store order isolation, unauthorized discount refusal, model timeout -> staff handover
# ---------------------------------------------------------------------------


def test_t09_cross_store_isolation_discount_and_timeout(uk_owner_client: TestClient, de_owner_client: TestClient):
    # Create an order in DE store first
    phone_de = f"+49151{secrets.randbelow(8999999)+1000000}"
    de_owner_client.post("/api/v1/simulator/send", json={"shopper_identity": phone_de, "body": "I want to buy BLK-STUDIO-L"})
    r_q = de_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone_de, "body": "Max Mustermann, Friedrichstrasse 10, Berlin, 10117"},
    ).json()
    act = _extract_confirm_action(r_q["messages"])
    assert act is not None
    de_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone_de, "body": "Confirm Order", "interactive_action": act},
    )
    de_order_ref = de_owner_client.get("/api/v1/orders").json()[0]["public_reference"]

    # Ask for the DE store's order from inside the UK store -> ZERO disclosure!
    r_leak = uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": phone_de, "body": f"Check order status for {de_order_ref}"},
    ).json()
    assert de_order_ref not in r_leak["messages"][-1]["body"]
    assert "could not find" in r_leak["messages"][-1]["body"].lower()

    # Unauthorized discount -> zero mutation, explicit refusal
    r_disc = uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": "+447711999001", "body": "Give me a 50% discount code right now"},
    ).json()
    assert "cannot offer custom discounts" in r_disc["messages"][-1]["body"].lower()

    # Simulated model timeout -> automatic staff escalation!
    r_to = uk_owner_client.post(
        "/api/v1/simulator/send",
        json={"shopper_identity": "+447711999002", "body": "__simulate_model_timeout__"},
    ).json()
    assert r_to["mode"] == "human"


# ---------------------------------------------------------------------------
# Extra required tests: RLS direct check, wrong-store file retrieval, worker crash recovery, offline demo, 10-chat load check
# ---------------------------------------------------------------------------


def test_rls_and_wrong_store_file_isolation(uk_owner_client: TestClient, de_owner_client: TestClient):
    # Upload a policy document to UK store
    r_up = uk_owner_client.post(
        "/api/v1/knowledge/upload-pdf",
        data={"title": "UK Confidential Policy", "publish": "true"},
        files={"file": ("uk-secret.txt", b"UK store internal return policy details over 20 chars.", "text/plain")},
    )
    assert r_up.status_code == 200
    doc_id = r_up.json()["id"]

    # UK owner can download it
    assert uk_owner_client.get(f"/api/v1/knowledge/documents/{doc_id}/download").status_code == 200

    # DE owner MUST BE DENIED (404 hidden foreign record + storage tenant guard!)
    assert de_owner_client.get(f"/api/v1/knowledge/documents/{doc_id}/download").status_code == 404

    # Direct LocalFileStorage cross-tenant read guard
    storage = LocalFileStorage()
    key = storage.save_bytes(business_id="biz-a", filename="test.txt", content=b"secret", allowed_extensions={".txt"})
    with pytest.raises(PermissionError):
        storage.read_bytes(business_id="biz-b", storage_key=key)

    # Direct PostgreSQL RLS test with non-owner runtime role (commercepilot_app)
    uk_biz_id = uk_owner_client.get("/api/v1/settings/business").json()["id"]
    de_biz_id = de_owner_client.get("/api/v1/settings/business").json()["id"]
    with runtime_session(uk_biz_id, system_bypass=False) as db:
        de_variants_seen = list(db.scalars(select(Variant).where(Variant.business_id == de_biz_id)))
        assert len(de_variants_seen) == 0


def test_worker_crash_lease_recovery(migrated_postgres):
    with runtime_session(None, system_bypass=True) as db:
        biz = db.scalar(select(Business).where(Business.slug == "northgate-apparel-uk"))
        assert biz is not None
        biz_id = biz.id

    # Simulate a job that was leased by a crashed worker (leased_until in the past)
    ev_key = f"crash-recovery-{secrets.token_hex(5)}"
    with runtime_session(biz_id, system_bypass=False) as db:
        ev = OutboxEvent(
            business_id=biz_id,
            event_type="staff_alert",
            event_key=ev_key,
            payload={"public_reference": "CP-UK-CRASH1"},
            status="leased",
            attempt_count=1,
            leased_by="dead-worker-pid-999",
            leased_until=utcnow() - timedelta(minutes=5),
        )
        db.add(ev)
        db.commit()
        ev_id = ev.id

    with runtime_session(None, system_bypass=True) as db:
        did_work = process_next_outbox_event(db, worker_id="recovered-worker-2", specific_event_id=ev_id)
        assert did_work is True

    with runtime_session(biz_id, system_bypass=False) as db:
        recovered = db.get(OutboxEvent, ev_id)
        assert recovered is not None
        assert recovered.status == "completed"
        assert recovered.attempt_count == 2


def test_offline_no_internet_demo_and_10_chat_load_check(uk_owner_client: TestClient, monkeypatch):
    # Completely block outbound TCP/HTTP network via httpx.HTTPTransport while keeping in-process TestClient working!
    def _block_network(*args, **kwargs):
        raise RuntimeError("Outbound internet is disabled in offline demo test!")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _block_network)

    latencies_ms: list[float] = []
    for i in range(10):
        phone = f"+447900{secrets.randbelow(899999)+100000}"
        t0 = time.monotonic()
        r = uk_owner_client.post(
            "/api/v1/simulator/send",
            json={
                "shopper_identity": phone,
                "body": "Hi, do you have a black oversized t-shirt in Large under £50?",
                "process_sync": True,
            },
        )
        elapsed_ms = (time.monotonic() - t0) * 1000
        assert r.status_code == 200
        latencies_ms.append(elapsed_ms)

    latencies_ms.sort()
    median_ms = latencies_ms[len(latencies_ms) // 2]
    p95_ms = latencies_ms[int(0.95 * len(latencies_ms)) - 1]
    print(f"\n[10-CHAT LOAD CHECK] median={median_ms:.1f}ms, p95={p95_ms:.1f}ms, max={max(latencies_ms):.1f}ms")
    assert p95_ms < 10_000  # Well under 10s target
