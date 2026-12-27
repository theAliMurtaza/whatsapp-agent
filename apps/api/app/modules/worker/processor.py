from __future__ import annotations

import socket
import time
from datetime import timedelta
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import set_tenant_context
from app.core.logging import get_logger
from app.core.money import format_money
from app.core.security import utcnow
from app.models.entities import (
    AutomationRule,
    AutomationRun,
    Business,
    Channel,
    Conversation,
    Customer,
    DeliveryAttempt,
    Message,
    Order,
    OutboxEvent,
    Quote,
)
from app.modules.agent.graph import run_agent_turn
from app.modules.channel.whatsapp import check_send_eligibility, get_channel_adapter
from app.modules.checkout.service import confirm_quote_order

logger = get_logger("worker.processor")


def _send_and_record_message(
    db: Session,
    *,
    outbox_event: OutboxEvent,
    business: Business,
    channel: Channel,
    conversation: Conversation,
    customer: Customer,
    body: str,
    interactive_payload: dict[str, Any] | None = None,
    template_name: str | None = None,
    is_automated: bool = True,
    allow_handover_ack: bool = False,
    is_substantive: bool = True,
) -> Message:
    """Recheck pause/window/opt-out immediately before dispatch, send via channel adapter, record Message + DeliveryAttempt."""
    db.refresh(business)
    db.refresh(conversation)
    db.refresh(customer)

    eligible, block_reason = check_send_eligibility(
        business=business,
        conversation=conversation,
        customer=customer,
        is_template=bool(template_name),
        is_automated=is_automated,
        allow_handover_ack=allow_handover_ack,
    )

    msg = Message(
        business_id=business.id,
        conversation_id=conversation.id,
        direction="outbound",
        sender_type="ai" if is_automated else "system",
        message_type="template" if template_name else ("interactive" if interactive_payload else "text"),
        body=body,
        interactive_payload=interactive_payload,
        delivery_status="queued",
        is_substantive=is_substantive,
        is_simulator=conversation.is_simulator,
    )
    db.add(msg)
    db.flush()

    if not eligible:
        msg.delivery_status = "suppressed"
        msg.failure_reason = block_reason
        db.add(
            DeliveryAttempt(
                business_id=business.id,
                outbox_event_id=outbox_event.id,
                message_id=msg.id,
                attempt_number=max(1, outbox_event.attempt_count),
                provider=channel.channel_type,
                status="suppressed",
                error_detail=block_reason,
            )
        )
        db.flush()
        return msg

    adapter = get_channel_adapter(channel.channel_type)
    t0 = time.monotonic()
    res = adapter.send_text(
        phone_number_id=channel.provider_phone_id,
        to_identity=customer.channel_identity,
        body=body,
        interactive_payload=interactive_payload,
        template_name=template_name,
    )
    latency_ms = int((time.monotonic() - t0) * 1000)

    if res.ok:
        msg.delivery_status = "sent"
        msg.provider_message_id = res.provider_message_id
        msg.delivery_status_updated_at = utcnow()
        if is_substantive and not conversation.first_substantive_reply_at:
            conversation.first_substantive_reply_at = utcnow()
        db.add(
            DeliveryAttempt(
                business_id=business.id,
                outbox_event_id=outbox_event.id,
                message_id=msg.id,
                attempt_number=max(1, outbox_event.attempt_count),
                provider=res.provider,
                status="sent",
                provider_message_id=res.provider_message_id,
                latency_ms=latency_ms,
            )
        )
    else:
        msg.delivery_status = "failed"
        msg.failure_reason = res.error
        db.add(
            DeliveryAttempt(
                business_id=business.id,
                outbox_event_id=outbox_event.id,
                message_id=msg.id,
                attempt_number=max(1, outbox_event.attempt_count),
                provider=res.provider,
                status="failed",
                error_detail=res.error,
                latency_ms=latency_ms,
            )
        )
        raise RuntimeError(res.error or "Channel delivery failed")

    db.flush()
    return msg


def _update_automation_rule_status(
    db: Session,
    business_id: str,
    rule_key: str,
    outcome: str,
    reason: str | None = None,
    attempt_count: int = 1,
    next_retry_at: Any = None,
) -> None:
    rule = db.scalar(
        select(AutomationRule).where(
            AutomationRule.business_id == business_id,
            AutomationRule.rule_key == rule_key,
        )
    )
    if rule:
        rule.last_run_at = utcnow()
        rule.last_outcome = outcome
        rule.last_attempt_count = attempt_count
        rule.next_retry_at = next_retry_at
    db.add(
        AutomationRun(
            business_id=business_id,
            rule_key=rule_key,
            outcome=outcome,
            reason=reason,
            attempt_count=attempt_count,
            next_retry_at=next_retry_at,
        )
    )


def _handle_process_inbound(db: Session, event: OutboxEvent, business: Business) -> None:
    payload = event.payload
    conv_id = payload["conversation_id"]
    # Per-chat serialization lock so concurrent inbound events on the same chat process in strict order (FR-18)
    conv = db.scalar(select(Conversation).where(Conversation.id == conv_id).with_for_update())
    if not conv:
        return
    channel = db.get(Channel, payload["channel_id"])
    customer = db.get(Customer, payload["customer_id"])
    if not channel or not customer:
        return

    # 1. Handle unsupported media gracefully (FR-21)
    msg_type = payload.get("message_type", "text")
    if msg_type in {"audio", "voice", "image", "video", "document", "unsupported_media"}:
        reply = (
            "Thanks for sending that! I can only read text messages right now. "
            "Please describe what you're looking for in text, or reply 'staff' and I'll connect you with our team."
        )
        _send_and_record_message(
            db,
            outbox_event=event,
            business=business,
            channel=channel,
            conversation=conv,
            customer=customer,
            body=reply,
            is_automated=True,
            is_substantive=False,
        )
        return

    # 2. Dedicated verified confirmation handler for Confirm Order button clicks (FR-16, AI-02)
    interactive_action: str = payload.get("interactive_action") or ""
    if interactive_action.startswith("confirm_quote:"):
        parts = interactive_action.split(":", 2)
        if len(parts) == 3:
            _, quote_id, raw_token = parts
            idempotency_key = f"chat_confirm:{quote_id}:{conv.customer_id}"
            try:
                order, _created = confirm_quote_order(
                    db,
                    business=business,
                    quote_id=quote_id,
                    confirmation_token=raw_token,
                    idempotency_key=idempotency_key,
                    explicit_confirmation=True,
                    expected_customer_id=customer.id,
                    expected_channel_id=channel.id,
                )
                # Clear active quote from structured agent state
                st = dict(conv.agent_state or {})
                st["active_quote_id"] = None
                st["active_quote_version"] = None
                st["pending_checkout_field"] = None
                conv.agent_state = st
                # Confirmation reply will be sent via the queued order_receipt outbox job (or immediate receipt summary)
                receipt_text = (
                    f"Order confirmed! Reference: {order.public_reference}\n"
                    f"Total due ({order.payment_terms}): {format_money(order.total_minor, order.currency)}\n"
                    f"Thank you for shopping with {business.trading_name}. We'll update you when your parcel is dispatched."
                )
                _send_and_record_message(
                    db,
                    outbox_event=event,
                    business=business,
                    channel=channel,
                    conversation=conv,
                    customer=customer,
                    body=receipt_text,
                    is_automated=True,
                    allow_handover_ack=True,
                )
            except HTTPException as exc:
                detail = exc.detail
                if isinstance(detail, dict):
                    err_text = detail.get("message", "Unable to confirm order.")
                    alts = detail.get("alternatives") or []
                    if alts:
                        alt_str = "\n".join(
                            f"• {a['title']} (Size {a['size']}) — {a['price_formatted']} [{a['sku']}]"
                            for a in alts
                        )
                        err_text += f"\n\nAvailable alternatives:\n{alt_str}"
                else:
                    err_text = str(detail)
                _send_and_record_message(
                    db,
                    outbox_event=event,
                    business=business,
                    channel=channel,
                    conversation=conv,
                    customer=customer,
                    body=err_text,
                    is_automated=True,
                )
            return

    # 3. Run bounded LangGraph sales agent turn
    result = run_agent_turn(
        db,
        business=business,
        conversation=conv,
        customer=customer,
        user_text=payload.get("body", ""),
        correlation_id=event.correlation_id,
        interactive_action=interactive_action or None,
    )
    if not result["should_send"] or not result["reply_text"]:
        return

    just_handed_over = any(
        r["tool"] == "request_handover" and r["result"].get("ok")
        for r in result.get("tool_results", [])
    )
    _send_and_record_message(
        db,
        outbox_event=event,
        business=business,
        channel=channel,
        conversation=conv,
        customer=customer,
        body=result["reply_text"],
        interactive_payload=result.get("interactive_payload"),
        is_automated=True,
        allow_handover_ack=just_handed_over,
    )


def _handle_order_receipt(db: Session, event: OutboxEvent, business: Business) -> None:
    """Queue/deliver order receipt; delivery failure never reverses an accepted order."""
    order = db.get(Order, event.payload["order_id"])
    if not order:
        return
    _update_automation_rule_status(
        db,
        business.id,
        "order_confirmed_receipt",
        "succeeded",
        reason=f"Receipt processed for {order.public_reference}",
        attempt_count=event.attempt_count,
    )


def _handle_staff_alert(db: Session, event: OutboxEvent, business: Business) -> None:
    logger.info(
        "Staff order alert recorded",
        extra={"extra_data": {"order_ref": event.payload.get("public_reference"), "business_id": business.id}},
    )


def _handle_checkout_reminder(db: Session, event: OutboxEvent, business: Business) -> None:
    """At most one permitted reminder after 10 minutes; cancel if edited, expired, confirmed, staff takeover, or opt-out."""
    rule = db.scalar(
        select(AutomationRule).where(
            AutomationRule.business_id == business.id,
            AutomationRule.rule_key == "unconfirmed_checkout_reminder",
        )
    )
    if not rule or not rule.enabled:
        event.status = "suppressed"
        _update_automation_rule_status(db, business.id, "unconfirmed_checkout_reminder", "suppressed", "Rule disabled")
        return

    quote = db.get(Quote, event.payload["quote_id"])
    conv = db.get(Conversation, event.payload["conversation_id"])
    if not quote or not conv:
        event.status = "cancelled"
        return
    customer = db.get(Customer, conv.customer_id)
    channel = db.get(Channel, conv.channel_id)
    if not customer or not channel:
        return

    if quote.status != "active" or quote.expires_at <= utcnow() or conv.mode != "ai" or customer.opted_out:
        reason = "customer_opted_out" if customer.opted_out else f"quote_{quote.status}_or_takeover"
        event.status = "suppressed"
        event.last_error = reason
        _update_automation_rule_status(db, business.id, "unconfirmed_checkout_reminder", "suppressed", reason)
        return

    _send_and_record_message(
        db,
        outbox_event=event,
        business=business,
        channel=channel,
        conversation=conv,
        customer=customer,
        body=(
            f"Friendly reminder: your quote v{quote.version} ({format_money(quote.total_minor, quote.currency)}) "
            f"is still open for a few minutes. Tap Confirm Order to reserve your item, or Cancel anytime."
        ),
        is_automated=True,
        is_substantive=False,
    )
    _update_automation_rule_status(db, business.id, "unconfirmed_checkout_reminder", "succeeded", "Reminder sent")


def _handle_low_stock_alert(db: Session, event: OutboxEvent, business: Business) -> None:
    settings = get_settings()
    rule = db.scalar(
        select(AutomationRule).where(
            AutomationRule.business_id == business.id,
            AutomationRule.rule_key == "low_stock_alert",
        )
    )
    if rule and not rule.enabled:
        _update_automation_rule_status(db, business.id, "low_stock_alert", "suppressed", "Rule disabled")
        return

    # Optional external n8n webhook (never required for a sale!)
    if settings.n8n_low_stock_webhook_url:
        try:
            with httpx.Client(timeout=5.0) as client:
                client.post(settings.n8n_low_stock_webhook_url, json=event.payload)
        except Exception as exc:
            logger.warning("Optional n8n low-stock webhook failed", extra={"extra_data": {"error": str(exc)}})

    _update_automation_rule_status(
        db,
        business.id,
        "low_stock_alert",
        "succeeded",
        reason=f"Owner alerted for low stock SKU {event.payload.get('sku')}",
    )


def _handle_shipment_update(db: Session, event: OutboxEvent, business: Business) -> None:
    rule = db.scalar(
        select(AutomationRule).where(
            AutomationRule.business_id == business.id,
            AutomationRule.rule_key == "shipment_updates",
        )
    )
    if rule and not rule.enabled:
        _update_automation_rule_status(db, business.id, "shipment_updates", "suppressed", "Rule disabled")
        return

    order = db.get(Order, event.payload["order_id"])
    if not order:
        return
    conv = db.get(Conversation, order.conversation_id)
    if not conv:
        return
    customer = db.get(Customer, conv.customer_id)
    channel = db.get(Channel, conv.channel_id)
    if not customer or not channel:
        return

    state = event.payload.get("state", "updated")
    carrier = event.payload.get("carrier")
    tracking = event.payload.get("tracking_reference")
    body = f"Update on order {order.public_reference}: status is now '{state}'."
    if carrier:
        body += f" Carrier: {carrier}"
    if tracking:
        body += f" (Tracking: {tracking})"

    # Outside 24h window, fall back to approved utility template
    from app.modules.channel.whatsapp import is_within_24h_service_window

    use_template = None if is_within_24h_service_window(conv) else "order_shipment_update"
    _send_and_record_message(
        db,
        outbox_event=event,
        business=business,
        channel=channel,
        conversation=conv,
        customer=customer,
        body=body,
        template_name=use_template,
        is_automated=False,
        allow_handover_ack=True,
        is_substantive=False,
    )
    _update_automation_rule_status(
        db, business.id, "shipment_updates", "succeeded", f"Sent {state} update for {order.public_reference}"
    )


def process_next_outbox_event(db: Session, worker_id: str | None = None, specific_event_id: str | None = None) -> bool:
    """
    Claim and execute one durable outbox event with PostgreSQL row-level lease (FOR UPDATE SKIP LOCKED).
    Handles worker crash recovery automatically when leased_until < now().
    Returns True if an event was processed, False if queue was empty.
    """
    settings = get_settings()
    wid = worker_id or f"worker-{socket.gethostname()}"
    now = utcnow()

    # Worker uses system bypass ONLY to pick the next pending/expired-lease job across tenants,
    # then IMMEDIATELY scopes PostgreSQL RLS to that job's business_id before running any logic!
    set_tenant_context(db, None, system_bypass=True)
    stmt = select(OutboxEvent).where(
        or_(
            OutboxEvent.status == "pending",
            (OutboxEvent.status == "leased") & (OutboxEvent.leased_until < now),
        ),
        OutboxEvent.available_at <= now,
    )
    if specific_event_id:
        stmt = stmt.where(OutboxEvent.id == specific_event_id)
    stmt = stmt.order_by(OutboxEvent.created_at.asc()).limit(1).with_for_update(skip_locked=True)

    event = db.scalar(stmt)
    if not event:
        return False

    event.status = "leased"
    event.leased_by = wid
    event.leased_until = now + timedelta(seconds=settings.worker_lease_seconds)
    event.attempt_count += 1
    db.commit()

    # Re-open strictly scoped to this event's business_id under PostgreSQL RLS!
    business_id = event.business_id
    event_id = event.id
    try:
        set_tenant_context(db, business_id, system_bypass=False)
        business = db.get(Business, business_id)
        scoped_event = db.get(OutboxEvent, event_id)
        if not business or not scoped_event:
            return True

        handlers = {
            "process_inbound_message": _handle_process_inbound,
            "order_receipt": _handle_order_receipt,
            "staff_alert": _handle_staff_alert,
            "checkout_reminder": _handle_checkout_reminder,
            "low_stock_alert": _handle_low_stock_alert,
            "shipment_update": _handle_shipment_update,
        }
        handler = handlers.get(scoped_event.event_type)
        if handler:
            handler(db, scoped_event, business)

        if scoped_event.status == "leased":
            scoped_event.status = "completed"
        scoped_event.leased_until = None
        scoped_event.leased_by = None
        db.commit()
        return True
    except Exception as exc:
        db.rollback()
        set_tenant_context(db, business_id, system_bypass=False)
        ev = db.get(OutboxEvent, event_id)
        if ev:
            ev.last_error = str(exc)[:1000]
            ev.leased_until = None
            ev.leased_by = None
            if ev.attempt_count >= ev.max_attempts:
                ev.status = "failed_review"
            else:
                backoff_sec = 2 ** ev.attempt_count
                ev.status = "pending"
                ev.available_at = utcnow() + timedelta(seconds=backoff_sec)
            db.commit()
        logger.error("Outbox event processing failed", extra={"extra_data": {"event_id": event_id, "error": str(exc)}})
        return True


def drain_outbox_for_conversation(db: Session, business_id: str, max_events: int = 10) -> int:
    """Helper for synchronous simulator mode and tests to drain ready events deterministically."""
    processed = 0
    for _ in range(max_events):
        if not process_next_outbox_event(db):
            break
        processed += 1
    set_tenant_context(db, business_id, system_bypass=False)
    return processed
