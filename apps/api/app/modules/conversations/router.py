from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db, set_tenant_context
from app.core.money import format_money
from app.core.security import utcnow
from app.models.entities import (
    Cart,
    CartLine,
    Channel,
    ConsentEvent,
    Conversation,
    Customer,
    Message,
    Order,
    Quote,
    User,
    Variant,
)
from app.modules.channel.whatsapp import (
    check_send_eligibility,
    get_channel_adapter,
    is_within_24h_service_window,
)
from app.modules.checkout.service import serialize_order, serialize_quote
from app.modules.identity.deps import (
    AuthContext,
    record_audit,
    require_customer_content_access,
    require_owner,
    require_tenant_member,
)
from app.schemas.api import (
    ConversationDetailOut,
    ConversationSummaryOut,
    MessageOut,
    StaffReplyRequest,
    TransferChatRequest,
)

router = APIRouter(tags=["Inbox, Conversations & Customers"])


def _mask_address(addr: dict[str, Any] | None) -> dict[str, Any] | None:
    """Mask raw street address by default in customer views (Section 6)."""
    if not addr:
        return None
    street = str(addr.get("street_address", ""))
    masked_street = f"{street[:3]}***" if len(street) > 3 else "***"
    pc = str(addr.get("postal_code", ""))
    masked_pc = f"{pc[:2]}***" if len(pc) > 2 else "***"
    return {
        "recipient_name": addr.get("recipient_name"),
        "street_address": masked_street,
        "city": addr.get("city"),
        "postal_code": masked_pc,
        "country": addr.get("country"),
    }


def _build_conv_summary(db: Session, conv: Conversation, assignee_names: dict[str, str]) -> ConversationSummaryOut:
    last_msg = db.scalar(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    return ConversationSummaryOut(
        id=conv.id,
        customer_id=conv.customer_id,
        customer_name=conv.customer.display_name,
        customer_identity=conv.customer.channel_identity,
        mode=conv.mode,
        assignee_user_id=conv.assignee_user_id,
        assignee_name=assignee_names.get(conv.assignee_user_id or ""),
        handover_reason=conv.handover_reason,
        handover_summary=conv.handover_summary,
        linked_order_id=conv.linked_order_id,
        language=conv.language,
        last_inbound_at=conv.last_inbound_at,
        window_open=is_within_24h_service_window(conv),
        opted_out=conv.customer.opted_out,
        is_simulator=conv.is_simulator,
        last_message_preview=(last_msg.body[:90] if last_msg else None),
        updated_at=conv.updated_at,
    )


@router.get("/api/v1/chats", response_model=list[ConversationSummaryOut])
def list_conversations(
    mode: str | None = None,
    language: str | None = None,
    assignee_user_id: str | None = None,
    include_simulator: bool = True,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: AuthContext = Depends(require_customer_content_access),
    db: Session = Depends(get_db),
) -> list[ConversationSummaryOut]:
    assert ctx.business is not None
    stmt = (
        select(Conversation)
        .options(joinedload(Conversation.customer))
        .where(Conversation.business_id == ctx.business.id)
    )
    if mode:
        stmt = stmt.where(Conversation.mode == mode)
    if language:
        stmt = stmt.where(Conversation.language == language)
    if assignee_user_id:
        stmt = stmt.where(Conversation.assignee_user_id == assignee_user_id)
    if not include_simulator:
        stmt = stmt.where(Conversation.is_simulator.is_(False))
    convs = list(db.scalars(stmt.order_by(Conversation.updated_at.desc()).limit(limit).offset(offset)).unique())

    user_ids = {c.assignee_user_id for c in convs if c.assignee_user_id}
    assignee_names: dict[str, str] = {}
    if user_ids:
        set_tenant_context(db, None, system_bypass=True)
        for u in db.scalars(select(User).where(User.id.in_(user_ids))):
            assignee_names[u.id] = u.full_name
        set_tenant_context(db, ctx.business.id, system_bypass=False)

    return [_build_conv_summary(db, c, assignee_names) for c in convs]


@router.get("/api/v1/chats/{chat_id}", response_model=ConversationDetailOut)
def get_conversation_detail(
    chat_id: str,
    ctx: AuthContext = Depends(require_customer_content_access),
    db: Session = Depends(get_db),
) -> ConversationDetailOut:
    assert ctx.business is not None
    conv = db.scalar(
        select(Conversation)
        .options(joinedload(Conversation.customer))
        .where(Conversation.id == chat_id, Conversation.business_id == ctx.business.id)
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    assignee_names: dict[str, str] = {}
    if conv.assignee_user_id:
        set_tenant_context(db, None, system_bypass=True)
        u = db.get(User, conv.assignee_user_id)
        if u:
            assignee_names[u.id] = u.full_name
        set_tenant_context(db, ctx.business.id, system_bypass=False)

    msgs = list(
        db.scalars(
            select(Message)
            .where(Message.business_id == ctx.business.id, Message.conversation_id == conv.id)
            .order_by(Message.created_at.asc())
        )
    )

    cart = db.scalar(
        select(Cart)
        .options(joinedload(Cart.lines).joinedload(CartLine.variant).joinedload(Variant.product))
        .where(Cart.business_id == ctx.business.id, Cart.conversation_id == conv.id, Cart.status == "open")
        .order_by(Cart.updated_at.desc())
    )
    active_cart = None
    if cart:
        active_cart = {
            "id": cart.id,
            "lines": [
                {
                    "sku": ln.variant.sku,
                    "title": ln.variant.product.title,
                    "size": ln.variant.size,
                    "colour": ln.variant.colour,
                    "quantity": ln.quantity,
                    "unit_price_formatted": format_money(ln.variant.price_minor, ln.variant.currency),
                }
                for ln in cart.lines
            ],
        }

    quote = db.scalar(
        select(Quote)
        .where(Quote.business_id == ctx.business.id, Quote.conversation_id == conv.id, Quote.status == "active")
        .order_by(Quote.created_at.desc())
        .limit(1)
    )
    recent_orders = list(
        db.scalars(
            select(Order)
            .options(joinedload(Order.lines), joinedload(Order.shipment))
            .where(Order.business_id == ctx.business.id, Order.customer_id == conv.customer_id)
            .order_by(Order.created_at.desc())
            .limit(5)
        ).unique()
    )

    return ConversationDetailOut(
        conversation=_build_conv_summary(db, conv, assignee_names),
        messages=[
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
            )
            for m in msgs
        ],
        agent_state=conv.agent_state or {},
        active_cart=active_cart,
        active_quote=serialize_quote(quote) if quote else None,
        recent_orders=[serialize_order(o) for o in recent_orders],
    )


@router.post("/chats/{chat_id}/claim")
@router.post("/api/v1/chats/{chat_id}/claim")
def claim_chat(
    chat_id: str,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """SRS Section 8 & FR-20 / T07: Atomically switch chat mode to human and assign current staff member."""
    assert ctx.business is not None
    conv = db.scalar(
        select(Conversation)
        .where(Conversation.id == chat_id, Conversation.business_id == ctx.business.id)
        .with_for_update()
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.mode = "human"
    conv.assignee_user_id = ctx.user.id
    if not conv.handover_reason:
        conv.handover_reason = "Claimed manually by staff"
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="chat.claimed",
        entity_type="conversation",
        entity_id=conv.id,
    )
    db.commit()
    return {
        "conversation_id": conv.id,
        "mode": conv.mode,
        "assignee_user_id": conv.assignee_user_id,
        "assignee_name": ctx.user.full_name,
    }


@router.post("/api/v1/chats/{chat_id}/transfer")
def transfer_chat(
    chat_id: str,
    payload: TransferChatRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    assert ctx.business is not None
    conv = db.scalar(
        select(Conversation)
        .where(Conversation.id == chat_id, Conversation.business_id == ctx.business.id)
        .with_for_update()
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.mode = "human"
    conv.assignee_user_id = payload.assignee_user_id
    if payload.note:
        db.add(
            Message(
                business_id=ctx.business.id,
                conversation_id=conv.id,
                direction="internal_note",
                sender_type="staff",
                sender_user_id=ctx.user.id,
                message_type="text",
                body=f"[Transfer note] {payload.note}",
                delivery_status="received",
                is_substantive=False,
                is_simulator=conv.is_simulator,
            )
        )
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="chat.transferred",
        entity_type="conversation",
        entity_id=conv.id,
        details={"to_user_id": payload.assignee_user_id},
    )
    db.commit()
    return {"conversation_id": conv.id, "mode": conv.mode, "assignee_user_id": conv.assignee_user_id}


@router.post("/api/v1/chats/{chat_id}/resume-ai")
def resume_ai(
    chat_id: str,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """FR-20: Only an authorized staff action can resume AI replies; records who restored automation."""
    assert ctx.business is not None
    conv = db.scalar(
        select(Conversation)
        .where(Conversation.id == chat_id, Conversation.business_id == ctx.business.id)
        .with_for_update()
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.mode = "ai"
    conv.handover_reason = None
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="chat.ai_resumed",
        entity_type="conversation",
        entity_id=conv.id,
    )
    db.commit()
    return {"conversation_id": conv.id, "mode": conv.mode, "resumed_by": ctx.user.id}


@router.post("/api/v1/chats/{chat_id}/reply", response_model=MessageOut)
def staff_reply_or_note(
    chat_id: str,
    payload: StaffReplyRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> MessageOut:
    """FR-19 / T07: Enforce 24h service window & opt-out for outgoing replies; keep private notes separate."""
    assert ctx.business is not None
    conv = db.scalar(
        select(Conversation)
        .options(joinedload(Conversation.customer))
        .where(Conversation.id == chat_id, Conversation.business_id == ctx.business.id)
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if payload.is_internal_note:
        note = Message(
            business_id=ctx.business.id,
            conversation_id=conv.id,
            direction="internal_note",
            sender_type="staff",
            sender_user_id=ctx.user.id,
            message_type="text",
            body=payload.body,
            delivery_status="received",
            is_substantive=False,
            is_simulator=conv.is_simulator,
        )
        db.add(note)
        db.flush()
        out = MessageOut(
            id=note.id,
            conversation_id=note.conversation_id,
            direction=note.direction,
            sender_type=note.sender_type,
            sender_user_id=note.sender_user_id,
            message_type=note.message_type,
            body=note.body,
            interactive_payload=note.interactive_payload,
            provider_message_id=note.provider_message_id,
            delivery_status=note.delivery_status,
            failure_reason=note.failure_reason,
            is_simulator=note.is_simulator,
            created_at=note.created_at,
        )
        db.commit()
        return out

    eligible, reason = check_send_eligibility(
        business=ctx.business,
        conversation=conv,
        customer=conv.customer,
        is_template=bool(payload.template_name),
        is_automated=False,
    )
    if not eligible:
        raise HTTPException(
            status_code=422,
            detail={
                "code": reason,
                "message": (
                    "Blocked by WhatsApp Business Messaging Policy: "
                    + (
                        "Customer has opted out."
                        if reason == "customer_opted_out"
                        else "Outside the 24-hour customer service window; select an approved template."
                        if reason == "outside_24h_service_window_template_required"
                        else str(reason)
                    )
                ),
            },
        )

    channel = db.get(Channel, conv.channel_id)
    adapter = get_channel_adapter(channel.channel_type if channel else "simulator")
    send_res = adapter.send_text(
        phone_number_id=channel.provider_phone_id if channel else "sim",
        to_identity=conv.customer.channel_identity,
        body=payload.body,
        template_name=payload.template_name,
    )

    msg = Message(
        business_id=ctx.business.id,
        conversation_id=conv.id,
        direction="outbound",
        sender_type="staff",
        sender_user_id=ctx.user.id,
        message_type="template" if payload.template_name else "text",
        body=payload.body,
        provider_message_id=send_res.provider_message_id,
        delivery_status="sent" if send_res.ok else "failed",
        delivery_status_updated_at=utcnow(),
        failure_reason=send_res.error,
        is_substantive=True,
        is_simulator=conv.is_simulator,
    )
    db.add(msg)
    if send_res.ok and not conv.first_substantive_reply_at:
        conv.first_substantive_reply_at = utcnow()
    db.flush()
    out = MessageOut(
        id=msg.id,
        conversation_id=msg.conversation_id,
        direction=msg.direction,
        sender_type=msg.sender_type,
        sender_user_id=msg.sender_user_id,
        message_type=msg.message_type,
        body=msg.body,
        interactive_payload=msg.interactive_payload,
        provider_message_id=msg.provider_message_id,
        delivery_status=msg.delivery_status,
        failure_reason=msg.failure_reason,
        is_simulator=msg.is_simulator,
        created_at=msg.created_at,
    )
    db.commit()
    return out


@router.get("/api/v1/customers")
def list_customers(
    search: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    ctx: AuthContext = Depends(require_customer_content_access),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Section 6: Show purchase history, open carts, language, consent history; mask addresses by default."""
    assert ctx.business is not None
    stmt = select(Customer).where(Customer.business_id == ctx.business.id)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where((Customer.display_name.ilike(term)) | (Customer.channel_identity.ilike(term)))
    customers = list(db.scalars(stmt.order_by(Customer.updated_at.desc()).limit(limit)))

    out: list[dict[str, Any]] = []
    for c in customers:
        orders_cnt = (
            db.scalar(select(func.count(Order.id)).where(Order.business_id == ctx.business.id, Order.customer_id == c.id))
            or 0
        )
        open_carts = (
            db.scalar(
                select(func.count(Cart.id)).where(
                    Cart.business_id == ctx.business.id, Cart.customer_id == c.id, Cart.status == "open"
                )
            )
            or 0
        )
        consents = list(
            db.scalars(
                select(ConsentEvent)
                .where(ConsentEvent.business_id == ctx.business.id, ConsentEvent.customer_id == c.id)
                .order_by(ConsentEvent.recorded_at.desc())
                .limit(5)
            )
        )
        out.append(
            {
                "id": c.id,
                "display_name": c.display_name,
                "channel_identity": c.channel_identity,
                "preferred_language": c.preferred_language,
                "opted_out": c.opted_out,
                "is_simulator": c.is_simulator,
                "masked_address": _mask_address(c.saved_address),
                "orders_count": int(orders_cnt),
                "open_carts_count": int(open_carts),
                "consent_history": [
                    {
                        "consent_type": ce.consent_type,
                        "granted": ce.granted,
                        "source": ce.source,
                        "purpose": ce.purpose,
                        "recorded_at": ce.recorded_at.isoformat(),
                    }
                    for ce in consents
                ],
                "created_at": c.created_at.isoformat(),
            }
        )
    return out


@router.get("/api/v1/customers/export.csv")
def export_customers_csv(
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> Response:
    """Section 2 & 6: Sensitive customer export restricted to owners only & strictly audited."""
    assert ctx.business is not None
    customers = list(
        db.scalars(select(Customer).where(Customer.business_id == ctx.business.id).order_by(Customer.created_at.desc()))
    )
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="customers.exported_csv",
        entity_type="customer",
        details={"count": len(customers)},
    )
    db.commit()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["customer_id", "display_name", "channel_identity", "language", "opted_out", "city", "is_simulator"])
    for c in customers:
        city = (c.saved_address or {}).get("city", "")
        writer.writerow([c.id, c.display_name or "", c.channel_identity, c.preferred_language, c.opted_out, city, c.is_simulator])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={ctx.business.slug}-customers.csv"},
    )
