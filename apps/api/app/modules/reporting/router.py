from __future__ import annotations

import csv
import io
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.money import format_money
from app.core.security import utcnow
from app.models.entities import (
    AutomationRule,
    AutomationRun,
    Conversation,
    Message,
    Order,
    OutboxEvent,
    Quote,
    Shipment,
    Variant,
)
from app.modules.identity.deps import AuthContext, require_owner, require_tenant_member
from app.modules.worker.processor import process_next_outbox_event
from app.schemas.api import (
    AutomationRuleOut,
    AutomationRuleToggleRequest,
    RateMetric,
    ReportingSummaryOut,
)

router = APIRouter(tags=["Reporting, Operations & Automations"])


def _rate_metric(numerator: int, denominator: int) -> RateMetric:
    if denominator <= 0:
        return RateMetric(numerator=0, denominator=0, percentage=None, display="No data")
    pct = round((numerator / denominator) * 100.0, 1)
    return RateMetric(
        numerator=numerator,
        denominator=denominator,
        percentage=pct,
        display=f"{pct:.1f}% ({numerator}/{denominator})",
    )


def _compute_summary(
    db: Session,
    *,
    ctx: AuthContext,
    date_from_str: str | None,
    date_to_str: str | None,
    tz_override: str | None,
    include_simulator: bool,
) -> ReportingSummaryOut:
    assert ctx.business is not None
    settings = get_settings()
    tz_name = tz_override or ctx.business.timezone or "Europe/London"
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
        tz_name = "UTC"

    now_local = datetime.now(tz)
    if date_from_str:
        start_local = datetime.strptime(date_from_str, "%Y-%m-%d").replace(tzinfo=tz)
    else:
        start_local = (now_local - timedelta(days=30)).replace(hour=0, minute=0, second=0, microsecond=0)
    if date_to_str:
        end_local = datetime.strptime(date_to_str, "%Y-%m-%d").replace(hour=23, minute=59, second=59, tzinfo=tz)
    else:
        end_local = now_local.replace(hour=23, minute=59, second=59, microsecond=999999)

    start_utc = start_local.astimezone(UTC)
    end_utc = end_local.astimezone(UTC)
    now_utc = utcnow()

    # Orders in date range (FR-23: exclude simulator traffic by default!)
    order_stmt = select(Order).where(
        Order.business_id == ctx.business.id,
        Order.created_at >= start_utc,
        Order.created_at <= end_utc,
    )
    if not include_simulator:
        order_stmt = order_stmt.where(Order.is_simulator.is_(False))
    orders = list(db.scalars(order_stmt))

    confirmed_orders = [o for o in orders if o.status != "cancelled"]
    cancelled_orders = [o for o in orders if o.status == "cancelled"]
    booked_value_minor = sum(o.total_minor for o in confirmed_orders)
    collected_cash_minor = sum(o.collected_amount_minor for o in confirmed_orders)

    # Quote conversion (FR-23 / T08):
    # Distinct carts confirmed within 24 hours of their FIRST quote / distinct mature quoted carts.
    # Exclude cohorts still inside the 24h observation window!
    quote_stmt = select(Quote).where(
        Quote.business_id == ctx.business.id,
        Quote.created_at >= start_utc,
        Quote.created_at <= end_utc,
    )
    if not include_simulator:
        quote_stmt = quote_stmt.where(Quote.is_simulator.is_(False))
    quotes = list(db.scalars(quote_stmt))

    first_quote_by_cart: dict[str, datetime] = {}
    for q in quotes:
        prev = first_quote_by_cart.get(q.cart_id)
        if prev is None or q.created_at < prev:
            first_quote_by_cart[q.cart_id] = q.created_at

    mature_cutoff = now_utc - timedelta(hours=24)
    mature_cart_ids = {cid: ts for cid, ts in first_quote_by_cart.items() if ts <= mature_cutoff}

    converted_mature = 0
    if mature_cart_ids:
        cart_orders = list(
            db.scalars(
                select(Order).where(
                    Order.business_id == ctx.business.id,
                    Order.cart_id.in_(list(mature_cart_ids.keys())),
                    Order.status != "cancelled",
                )
            )
        )
        for o in cart_orders:
            first_ts = mature_cart_ids.get(o.cart_id)
            if first_ts and (o.created_at - first_ts) <= timedelta(hours=24):
                converted_mature += 1

    quote_conversion = _rate_metric(converted_mature, len(mature_cart_ids))

    # Return rate: returned / (delivered + returned) in same dispatch cohort; unresolved shown separately
    ship_stmt = (
        select(Shipment)
        .join(Order, Order.id == Shipment.order_id)
        .where(
            Shipment.business_id == ctx.business.id,
            Shipment.dispatched_at >= start_utc,
            Shipment.dispatched_at <= end_utc,
        )
    )
    if not include_simulator:
        ship_stmt = ship_stmt.where(Order.is_simulator.is_(False))
    shipments = list(db.scalars(ship_stmt))
    delivered_cnt = sum(1 for s in shipments if s.status == "delivered")
    returned_cnt = sum(1 for s in shipments if s.status == "returned")
    unresolved_cnt = sum(1 for s in shipments if s.status == "dispatched")
    return_rate = _rate_metric(returned_cnt, delivered_cnt + returned_cnt)

    # Response time: median and p95 from first_inbound_at to first_substantive_reply_at
    conv_stmt = select(Conversation).where(
        Conversation.business_id == ctx.business.id,
        Conversation.first_inbound_at.is_not(None),
        Conversation.first_substantive_reply_at.is_not(None),
        Conversation.first_inbound_at >= start_utc,
        Conversation.first_inbound_at <= end_utc,
    )
    if not include_simulator:
        conv_stmt = conv_stmt.where(Conversation.is_simulator.is_(False))
    convs = list(db.scalars(conv_stmt))
    latencies = sorted(
        max(0.0, (c.first_substantive_reply_at - c.first_inbound_at).total_seconds())
        for c in convs
        if c.first_inbound_at and c.first_substantive_reply_at
    )
    median_s: float | None = round(statistics.median(latencies), 2) if latencies else None
    p95_s: float | None = (
        round(latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))], 2) if latencies else None
    )

    # Live operational counts
    open_handovers = (
        db.scalar(
            select(func.count(Conversation.id)).where(
                Conversation.business_id == ctx.business.id,
                Conversation.mode == "human",
            )
        )
        or 0
    )
    low_stock = (
        db.scalar(
            select(func.count(Variant.id)).where(
                Variant.business_id == ctx.business.id,
                Variant.is_active.is_(True),
                Variant.archived_at.is_(None),
                (Variant.on_hand_qty - Variant.reserved_qty) <= Variant.low_stock_threshold,
            )
        )
        or 0
    )
    failed_sends = (
        db.scalar(
            select(func.count(Message.id)).where(
                Message.business_id == ctx.business.id,
                Message.delivery_status == "failed",
            )
        )
        or 0
    )

    return ReportingSummaryOut(
        business_id=ctx.business.id,
        timezone=tz_name,
        currency=ctx.business.currency,
        date_from=start_local.strftime("%Y-%m-%d"),
        date_to=end_local.strftime("%Y-%m-%d"),
        calculated_at=now_utc,
        include_simulator=include_simulator,
        confirmed_orders_count=len(confirmed_orders),
        cancelled_orders_count=len(cancelled_orders),
        booked_value_minor=booked_value_minor,
        booked_value_formatted=format_money(booked_value_minor, ctx.business.currency),
        collected_cash_minor=collected_cash_minor,
        collected_cash_formatted=format_money(collected_cash_minor, ctx.business.currency),
        open_handovers_count=int(open_handovers),
        low_stock_variants_count=int(low_stock),
        failed_sends_count=int(failed_sends),
        quote_conversion=quote_conversion,
        return_rate=return_rate,
        unresolved_shipments_count=unresolved_cnt,
        response_time_median_seconds=median_s,
        response_time_p95_seconds=p95_s,
        llm_provider=settings.llm_provider,
    )


@router.get("/reports/summary", response_model=ReportingSummaryOut)
@router.get("/api/v1/reports/summary", response_model=ReportingSummaryOut)
def get_reporting_summary(
    date_from: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    timezone: str | None = None,
    include_simulator: bool = False,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> ReportingSummaryOut:
    return _compute_summary(
        db,
        ctx=ctx,
        date_from_str=date_from,
        date_to_str=date_to,
        tz_override=timezone,
        include_simulator=include_simulator,
    )


@router.get("/api/v1/reports/summary.csv")
def export_reporting_summary_csv(
    date_from: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    timezone: str | None = None,
    include_simulator: bool = False,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> Response:
    """FR-24: Export aggregate pilot results as CSV."""
    summary = _compute_summary(
        db,
        ctx=ctx,
        date_from_str=date_from,
        date_to_str=date_to,
        tz_override=timezone,
        include_simulator=include_simulator,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["metric", "value"])
    writer.writerow(["business_id", summary.business_id])
    writer.writerow(["timezone", summary.timezone])
    writer.writerow(["currency", summary.currency])
    writer.writerow(["date_from", summary.date_from])
    writer.writerow(["date_to", summary.date_to])
    writer.writerow(["include_simulator", summary.include_simulator])
    writer.writerow(["confirmed_orders_count", summary.confirmed_orders_count])
    writer.writerow(["cancelled_orders_count", summary.cancelled_orders_count])
    writer.writerow(["booked_value", summary.booked_value_formatted])
    writer.writerow(["collected_payments", summary.collected_cash_formatted])
    writer.writerow(["quote_conversion", summary.quote_conversion.display])
    writer.writerow(["return_rate", summary.return_rate.display])
    writer.writerow(["unresolved_shipments_count", summary.unresolved_shipments_count])
    writer.writerow(["response_time_median_seconds", summary.response_time_median_seconds or "No data"])
    writer.writerow(["response_time_p95_seconds", summary.response_time_p95_seconds or "No data"])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=pilot-report-{summary.date_from}.csv"},
    )


# ---------------------------------------------------------------------------
# Automations & Failed Outbox Job Review Queue (FR-22)
# ---------------------------------------------------------------------------


@router.get("/api/v1/automations", response_model=list[AutomationRuleOut])
def list_automations(
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[AutomationRuleOut]:
    assert ctx.business is not None
    rows = list(
        db.scalars(
            select(AutomationRule)
            .where(AutomationRule.business_id == ctx.business.id)
            .order_by(AutomationRule.rule_key)
        )
    )
    return [AutomationRuleOut.model_validate(r) for r in rows]


@router.patch("/api/v1/automations/{rule_key}", response_model=AutomationRuleOut)
def toggle_automation(
    rule_key: str,
    payload: AutomationRuleToggleRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> AutomationRuleOut:
    assert ctx.business is not None
    rule = db.scalar(
        select(AutomationRule).where(
            AutomationRule.business_id == ctx.business.id,
            AutomationRule.rule_key == rule_key,
        )
    )
    if not rule:
        raise HTTPException(status_code=404, detail="Automation rule not found")
    rule.enabled = payload.enabled
    if payload.config is not None:
        rule.config = payload.config
    db.commit()
    return AutomationRuleOut.model_validate(rule)


@router.get("/api/v1/automations/runs")
def list_automation_runs(
    limit: int = Query(default=30, ge=1, le=100),
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    assert ctx.business is not None
    rows = list(
        db.scalars(
            select(AutomationRun)
            .where(AutomationRun.business_id == ctx.business.id)
            .order_by(AutomationRun.created_at.desc())
            .limit(limit)
        )
    )
    return [
        {
            "id": r.id,
            "rule_key": r.rule_key,
            "outcome": r.outcome,
            "reason": r.reason,
            "attempt_count": r.attempt_count,
            "next_retry_at": r.next_retry_at.isoformat() if r.next_retry_at else None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/api/v1/ops/outbox-jobs")
def list_outbox_jobs(
    status_filter: str | None = None,
    limit: int = Query(default=40, ge=1, le=100),
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    assert ctx.business is not None
    stmt = select(OutboxEvent).where(OutboxEvent.business_id == ctx.business.id)
    if status_filter:
        stmt = stmt.where(OutboxEvent.status == status_filter)
    rows = list(db.scalars(stmt.order_by(OutboxEvent.created_at.desc()).limit(limit)))
    return [
        {
            "id": ev.id,
            "event_type": ev.event_type,
            "event_key": ev.event_key,
            "status": ev.status,
            "attempt_count": ev.attempt_count,
            "max_attempts": ev.max_attempts,
            "last_error": ev.last_error,
            "available_at": ev.available_at.isoformat(),
            "created_at": ev.created_at.isoformat(),
        }
        for ev in rows
    ]


@router.post("/api/v1/ops/outbox-jobs/{job_id}/replay")
def replay_outbox_job(
    job_id: str,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Safe replay of a failed_review outbox job."""
    assert ctx.business is not None
    ev = db.scalar(
        select(OutboxEvent).where(OutboxEvent.id == job_id, OutboxEvent.business_id == ctx.business.id)
    )
    if not ev:
        raise HTTPException(status_code=404, detail="Job not found")
    ev.status = "pending"
    ev.attempt_count = 0
    ev.available_at = utcnow()
    ev.last_error = None
    db.commit()
    process_next_outbox_event(db, specific_event_id=ev.id)
    return {"status": "replayed", "job_id": ev.id}
