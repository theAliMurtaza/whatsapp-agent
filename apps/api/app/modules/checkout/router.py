from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models.entities import Order, Quote, ReturnTicket
from app.modules.checkout.service import (
    cancel_order,
    confirm_quote_order,
    create_quote_for_cart,
    dispatch_order,
    open_return_ticket,
    record_delivery_outcome,
    record_payment_collection,
    serialize_order,
    serialize_quote,
)
from app.modules.identity.deps import AuthContext, record_audit, require_tenant_member
from app.schemas.api import (
    OrderCancelRequest,
    OrderCollectionRequest,
    OrderConfirmRequest,
    OrderDeliveryOutcomeRequest,
    OrderDispatchRequest,
    OrderOut,
    QuoteCreateRequest,
    QuoteOut,
    ReturnTicketCreateRequest,
    ReturnTicketOut,
)

router = APIRouter(tags=["Checkout, Quotes & Orders"])


@router.post("/api/v1/quotes", response_model=QuoteOut)
def create_quote_endpoint(
    payload: QuoteCreateRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> QuoteOut:
    assert ctx.business is not None
    quote, raw_token = create_quote_for_cart(
        db,
        business=ctx.business,
        cart_id=payload.cart_id,
        recipient_name=payload.recipient_name,
        street_address=payload.street_address,
        city=payload.city,
        postal_code=payload.postal_code,
        country=payload.country,
        contact_phone=payload.contact_phone,
    )
    db.commit()
    return serialize_quote(quote, raw_token=raw_token)


@router.get("/api/v1/quotes", response_model=list[QuoteOut])
def list_quotes(
    status_filter: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[QuoteOut]:
    assert ctx.business is not None
    stmt = select(Quote).where(Quote.business_id == ctx.business.id)
    if status_filter:
        stmt = stmt.where(Quote.status == status_filter)
    rows = list(db.scalars(stmt.order_by(Quote.created_at.desc()).limit(limit)))
    return [serialize_quote(q) for q in rows]


@router.post("/api/v1/orders/confirm", response_model=OrderOut)
def confirm_order_endpoint(
    payload: OrderConfirmRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> OrderOut:
    assert ctx.business is not None
    order, created = confirm_quote_order(
        db,
        business=ctx.business,
        quote_id=payload.quote_id,
        confirmation_token=payload.confirmation_token,
        idempotency_key=payload.idempotency_key,
        explicit_confirmation=payload.explicit_confirmation,
    )
    if created:
        record_audit(
            db,
            business_id=ctx.business.id,
            actor_user_id=ctx.user.id,
            action="order.confirmed",
            entity_type="order",
            entity_id=order.id,
            details={"public_reference": order.public_reference},
        )
    db.commit()
    return serialize_order(order)


@router.get("/api/v1/orders", response_model=list[OrderOut])
def list_orders(
    search: str | None = Query(default=None, max_length=100),
    status_filter: str | None = None,
    include_simulator: bool = True,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[OrderOut]:
    assert ctx.business is not None
    stmt = (
        select(Order)
        .options(joinedload(Order.lines), joinedload(Order.shipment))
        .where(Order.business_id == ctx.business.id)
    )
    if not include_simulator:
        stmt = stmt.where(Order.is_simulator.is_(False))
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(or_(Order.public_reference.ilike(term), Order.id.ilike(term)))
    rows = list(db.scalars(stmt.order_by(Order.created_at.desc()).limit(limit).offset(offset)).unique())
    return [serialize_order(o) for o in rows]


@router.get("/api/v1/orders/{order_id}", response_model=OrderOut)
def get_order(
    order_id: str,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> OrderOut:
    assert ctx.business is not None
    order = db.scalar(
        select(Order)
        .options(joinedload(Order.lines), joinedload(Order.shipment))
        .where(Order.id == order_id, Order.business_id == ctx.business.id)
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return serialize_order(order)


@router.post("/api/v1/orders/{order_id}/dispatch", response_model=OrderOut)
def dispatch_order_endpoint(
    order_id: str,
    payload: OrderDispatchRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> OrderOut:
    assert ctx.business is not None
    order = dispatch_order(
        db,
        business=ctx.business,
        order_id=order_id,
        carrier=payload.carrier,
        tracking_reference=payload.tracking_reference,
        actor_user_id=ctx.user.id,
    )
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="order.dispatched",
        entity_type="order",
        entity_id=order.id,
        details={"carrier": payload.carrier},
    )
    db.commit()
    return serialize_order(order)


@router.post("/api/v1/orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order_endpoint(
    order_id: str,
    payload: OrderCancelRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> OrderOut:
    assert ctx.business is not None
    order, changed = cancel_order(
        db,
        business=ctx.business,
        order_id=order_id,
        reason=payload.reason,
        actor_user_id=ctx.user.id,
    )
    if changed:
        record_audit(
            db,
            business_id=ctx.business.id,
            actor_user_id=ctx.user.id,
            action="order.cancelled",
            entity_type="order",
            entity_id=order.id,
            details={"reason": payload.reason},
        )
    db.commit()
    return serialize_order(order)


@router.post("/api/v1/orders/{order_id}/delivery-outcome", response_model=OrderOut)
def delivery_outcome_endpoint(
    order_id: str,
    payload: OrderDeliveryOutcomeRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> OrderOut:
    assert ctx.business is not None
    order = record_delivery_outcome(
        db,
        business=ctx.business,
        order_id=order_id,
        outcome=payload.outcome,
        notes=payload.notes,
        restock_resellable_units=payload.restock_resellable_units,
        actor_user_id=ctx.user.id,
    )
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action=f"order.{payload.outcome}",
        entity_type="order",
        entity_id=order.id,
        details={"restocked": payload.restock_resellable_units},
    )
    db.commit()
    return serialize_order(order)


@router.post("/api/v1/orders/{order_id}/collection", response_model=OrderOut)
def payment_collection_endpoint(
    order_id: str,
    payload: OrderCollectionRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> OrderOut:
    assert ctx.business is not None
    order = record_payment_collection(
        db,
        business=ctx.business,
        order_id=order_id,
        amount_minor=payload.amount_minor,
        actor_user_id=ctx.user.id,
    )
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="order.payment_collected",
        entity_type="order",
        entity_id=order.id,
        details={"amount_minor": payload.amount_minor},
    )
    db.commit()
    return serialize_order(order)


@router.post("/api/v1/returns", response_model=ReturnTicketOut)
def create_return_ticket_endpoint(
    payload: ReturnTicketCreateRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> ReturnTicketOut:
    assert ctx.business is not None
    ticket = open_return_ticket(
        db,
        business=ctx.business,
        order_id=payload.order_id,
        reason=payload.reason,
    )
    db.commit()
    return ReturnTicketOut.model_validate(ticket)


@router.get("/api/v1/returns", response_model=list[ReturnTicketOut])
def list_return_tickets(
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[ReturnTicketOut]:
    assert ctx.business is not None
    rows = list(
        db.scalars(
            select(ReturnTicket)
            .where(ReturnTicket.business_id == ctx.business.id)
            .order_by(ReturnTicket.created_at.desc())
        )
    )
    return [ReturnTicketOut.model_validate(r) for r in rows]
