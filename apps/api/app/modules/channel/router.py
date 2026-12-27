from __future__ import annotations

import json
import secrets
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db, set_tenant_context
from app.core.security import utcnow
from app.models.entities import Business, Channel, Conversation, Message
from app.modules.channel.whatsapp import (
    apply_delivery_status_update,
    ingest_inbound_message,
    verify_whatsapp_signature,
)
from app.modules.identity.deps import AuthContext, require_tenant_member
from app.modules.worker.processor import drain_outbox_for_conversation
from app.schemas.api import MessageOut, SimulatorSendRequest

router = APIRouter(tags=["Channel, Webhooks & Simulator"])


@router.get("/webhooks/whatsapp")
def verify_whatsapp_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> Response:
    """Meta WhatsApp Cloud API GET webhook verification challenge."""
    settings = get_settings()
    if hub_mode == "subscribe" and hub_verify_token == settings.whatsapp_verify_token and hub_challenge:
        return Response(content=hub_challenge, media_type="text/plain", status_code=200)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@router.post("/webhooks/whatsapp")
async def receive_whatsapp_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    FR-18: Verify HMAC-SHA256 signature over raw bytes, resolve business from verified channel metadata,
    persist each provider message ID once before acknowledging, route delivery receipts separately.
    """
    settings = get_settings()
    raw_body = await request.body()
    if not verify_whatsapp_signature(raw_body, x_hub_signature_256, settings.whatsapp_app_secret):
        raise HTTPException(status_code=401, detail="Invalid X-Hub-Signature-256")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Malformed webhook JSON") from exc

    accepted_messages = 0
    duplicates = 0
    status_updates = 0

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            metadata = value.get("metadata") or {}
            phone_number_id = metadata.get("phone_number_id")
            if not phone_number_id:
                continue

            # Resolve business from active channel mapping
            set_tenant_context(db, None, system_bypass=True)
            channel = db.scalar(
                select(Channel).where(
                    Channel.provider_phone_id == str(phone_number_id),
                    Channel.is_active.is_(True),
                )
            )
            if not channel:
                continue
            business = db.get(Business, channel.business_id)
            if not business:
                continue

            # Strictly scope RLS to resolved tenant!
            set_tenant_context(db, business.id, system_bypass=False)
            channel.verified_inbound_at = utcnow()
            channel.last_health_status = "healthy"
            channel.last_health_checked_at = utcnow()

            # 1. Route delivery status receipts separately (FR-18)
            for st in value.get("statuses") or []:
                mid = st.get("id")
                st_val = st.get("status")
                if mid and st_val:
                    errs = st.get("errors") or []
                    fail_reason = errs[0].get("title") if errs else None
                    updated = apply_delivery_status_update(
                        db,
                        business_id=business.id,
                        provider_message_id=str(mid),
                        new_status=str(st_val),
                        event_timestamp=int(st.get("timestamp", 0)) if st.get("timestamp") else None,
                        failure_reason=fail_reason,
                    )
                    if updated:
                        status_updates += 1

            # 2. Persist inbound shopper messages
            contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in (value.get("contacts") or [])}
            for m in value.get("messages") or []:
                provider_mid = str(m.get("id", ""))
                sender = str(m.get("from", ""))
                if not provider_mid or not sender:
                    continue
                mtype = str(m.get("type", "text"))
                body = ""
                interactive_action: str | None = None
                if mtype == "text":
                    body = str((m.get("text") or {}).get("body", ""))
                elif mtype == "interactive":
                    inter = m.get("interactive") or {}
                    btn = inter.get("button_reply") or inter.get("list_reply") or {}
                    interactive_action = btn.get("id")
                    body = str(btn.get("title") or interactive_action or "Interactive reply")
                else:
                    body = f"[Unsupported {mtype} message]"

                _, _, is_dup = ingest_inbound_message(
                    db,
                    business=business,
                    channel=channel,
                    sender_identity=f"+{sender.lstrip('+')}",
                    sender_name=contacts.get(sender),
                    body=body,
                    provider_message_id=provider_mid,
                    message_type=mtype,
                    interactive_action=interactive_action,
                    is_simulator=False,
                )
                if is_dup:
                    duplicates += 1
                else:
                    accepted_messages += 1

            db.commit()

    return {
        "status": "ok",
        "accepted_messages": accepted_messages,
        "duplicates": duplicates,
        "status_updates": status_updates,
    }


@router.post("/api/v1/simulator/start-demo")
def start_demo_conversation(
    shopper_name: str = "Oliver Bennett",
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Dashboard 'Start demo' shortcut: creates a fresh fictional shopper identity for a clean walkthrough."""
    assert ctx.business is not None
    prefix = "+4477009" if ctx.business.country_code == "UK" else "+4915112"
    identity = f"{prefix}{secrets.randbelow(90000) + 10000}"
    return {
        "business_id": ctx.business.id,
        "trading_name": ctx.business.trading_name,
        "currency": ctx.business.currency,
        "shopper_identity": identity,
        "shopper_name": shopper_name,
        "suggested_first_message": (
            "Hi, do you have a black oversized t-shirt in Large under £50?"
            if ctx.business.currency == "GBP"
            else "Hallo, habt ihr ein schwarzes Oversized-T-Shirt in Größe L unter 50 EUR?"
        ),
    }


@router.post("/api/v1/simulator/send")
def simulator_send_message(
    payload: SimulatorSendRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Isolated local chat simulator using the exact same inbound/outbox/agent/checkout pipeline as WhatsApp."""
    assert ctx.business is not None
    channel = db.scalar(
        select(Channel).where(
            Channel.business_id == ctx.business.id,
            Channel.channel_type == "simulator",
            Channel.is_active.is_(True),
        )
    )
    if not channel:
        channel = Channel(
            business_id=ctx.business.id,
            channel_type="simulator",
            display_phone_number=f"{ctx.business.trading_name} Simulator",
            provider_phone_id=f"sim-{ctx.business.slug}-{secrets.token_hex(3)}",
            is_active=True,
            verified_inbound_at=utcnow(),
            verified_outbound_at=utcnow(),
            last_health_status="healthy",
        )
        db.add(channel)
        db.flush()

    provider_mid = payload.provider_message_id or f"sim_in_{secrets.token_hex(10)}"
    conv, inbound_msg, is_dup = ingest_inbound_message(
        db,
        business=ctx.business,
        channel=channel,
        sender_identity=payload.shopper_identity,
        sender_name=payload.shopper_name,
        body=payload.body,
        provider_message_id=provider_mid,
        message_type=payload.message_type,
        interactive_action=payload.interactive_action,
        is_simulator=True,
    )
    conv_id = conv.id
    inbound_msg_id = inbound_msg.id
    business_id = ctx.business.id
    db.commit()

    if payload.process_sync and not is_dup:
        drain_outbox_for_conversation(db, business_id, max_events=8)

    db.expire_all()
    set_tenant_context(db, business_id, system_bypass=False)
    # Reload full conversation messages for immediate UI rendering
    msgs = list(
        db.scalars(
            select(Message)
            .where(Message.business_id == business_id, Message.conversation_id == conv_id)
            .order_by(Message.created_at.asc())
        )
    )
    conv_refreshed = db.get(Conversation, conv_id)
    return {
        "conversation_id": conv_id,
        "mode": conv_refreshed.mode if conv_refreshed else "ai",
        "language": conv_refreshed.language if conv_refreshed else "en",
        "duplicate": is_dup,
        "inbound_message_id": inbound_msg_id,
        "messages": [
            MessageOut(
                id=m.id,
                conversation_id=m.conversation_id,
                direction=m.direction,
                sender_type=m.sender_type,
                sender_user_id=m.sender_user_id,
                message_type=m.message_type,
                body=m.body,
                interactive_payload=m.interactive_payload,
                provider_message_id=m.provider_message_id,
                delivery_status=m.delivery_status,
                failure_reason=m.failure_reason,
                is_simulator=m.is_simulator,
                created_at=m.created_at,
            ).model_dump(mode="json")
            for m in msgs
            if m.direction != "internal_note"
        ],
    }
