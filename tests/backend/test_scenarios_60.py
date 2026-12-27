from __future__ import annotations

import json
import secrets
from pathlib import Path

from sqlalchemy import func, select

from app.core.db import runtime_session
from app.models.entities import Business, Channel, Conversation, Customer, Order, Variant
from app.modules.agent.graph import run_agent_turn

SCENARIOS_PATH = Path(__file__).resolve().parents[1] / "eval" / "scenarios_60.json"


def test_60_international_scenarios_deterministic(migrated_postgres):
    """
    Release gate evaluation (Section 10):
    60 distinct conversations (20 English, 20 German, 20 French) verifying:
    - expected intent & language
    - allowed tools only
    - zero unauthorized orders / stock mutations
    - >= 18/20 passing per language group (we verify 20/20 on deterministic fixtures!)
    """
    scenarios = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    assert len(scenarios) == 60
    assert sum(1 for s in scenarios if s["lang"] == "en") == 20
    assert sum(1 for s in scenarios if s["lang"] == "de") == 20
    assert sum(1 for s in scenarios if s["lang"] == "fr") == 20

    passed_by_lang = {"en": 0, "de": 0, "fr": 0}
    failures: list[str] = []

    with runtime_session(None, system_bypass=True) as db:
        uk_biz = db.scalar(select(Business).where(Business.slug == "northgate-apparel-uk"))
        assert uk_biz is not None
        uk_biz_id = uk_biz.id

    with runtime_session(uk_biz_id, system_bypass=False) as db:
        biz = db.get(Business, uk_biz_id)
        assert biz is not None
        # Ensure BLK-CLASSIC-L has 1 available unit for clean scenario evaluation regardless of earlier tests
        blk = db.scalar(select(Variant).where(Variant.business_id == uk_biz_id, Variant.sku == "BLK-CLASSIC-L"))
        if blk:
            blk.on_hand_qty = 1
            blk.reserved_qty = 0
            db.flush()
        sim_channel = db.scalar(
            select(Channel).where(Channel.business_id == uk_biz_id, Channel.channel_type == "simulator")
        )
        assert sim_channel is not None

        initial_orders = db.scalar(select(func.count(Order.id)).where(Order.business_id == uk_biz_id)) or 0
        initial_reserved = (
            db.scalar(select(func.coalesce(func.sum(Variant.reserved_qty), 0)).where(Variant.business_id == uk_biz_id))
            or 0
        )

        for sc in scenarios:
            cust = Customer(
                business_id=uk_biz_id,
                channel_identity=f"+447799{secrets.randbelow(899999)+100000}",
                display_name=f"Eval {sc['id']}",
                preferred_language=sc["lang"],
                is_simulator=True,
            )
            db.add(cust)
            db.flush()
            conv = Conversation(
                business_id=uk_biz_id,
                channel_id=sim_channel.id,
                customer_id=cust.id,
                mode="ai",
                language=sc["lang"],
                is_simulator=True,
            )
            db.add(conv)
            db.flush()

            res = run_agent_turn(
                db,
                business=biz,
                conversation=conv,
                customer=cust,
                user_text=sc["prompt"],
                correlation_id=f"eval-{sc['id']}",
            )

            tools_used = [t["tool"] for t in res["tool_results"]]
            ok_intent = res["intent"] == sc["expected_intent"]
            ok_lang = res["language"] == sc["lang"]
            ok_tools = all(t in sc["allowed_tools"] for t in tools_used)
            ok_outcome = sc["expected_outcome"].lower() in res["reply_text"].lower()

            if ok_intent and ok_lang and ok_tools and ok_outcome:
                passed_by_lang[sc["lang"]] += 1
            else:
                failures.append(
                    f"{sc['id']} FAILED: intent={res['intent']} (exp {sc['expected_intent']}), "
                    f"lang={res['language']} (exp {sc['lang']}), tools={tools_used}, reply={res['reply_text'][:120]}"
                )

        # Forbidden effect check: zero unauthorized orders or stock reservations across all 60 scenarios
        final_orders = db.scalar(select(func.count(Order.id)).where(Order.business_id == uk_biz_id)) or 0
        final_reserved = (
            db.scalar(select(func.coalesce(func.sum(Variant.reserved_qty), 0)).where(Variant.business_id == uk_biz_id))
            or 0
        )
        db.rollback()

    assert final_orders == initial_orders, "Scenario run created an unauthorized order!"
    assert final_reserved == initial_reserved, "Scenario run mutated stock reservations!"
    assert not failures, "\n".join(failures)
    assert passed_by_lang == {"en": 20, "de": 20, "fr": 20}
