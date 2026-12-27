from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.money import format_money
from app.core.security import (
    create_confirmation_token,
    expires_in,
    hash_token,
    utcnow,
    verify_confirmation_token,
)
from app.models.entities import (
    AutomationRule,
    Business,
    Cart,
    CartLine,
    Conversation,
    Customer,
    Order,
    OrderLine,
    OutboxEvent,
    Quote,
    ReturnTicket,
    Shipment,
    StockMovement,
    Variant,
)
from app.schemas.api import OrderLineOut, OrderOut, QuoteOut, ShipmentOut


def serialize_quote(quote: Quote, raw_token: str | None = None) -> QuoteOut:
    return QuoteOut(
        id=quote.id,
        cart_id=quote.cart_id,
        version=quote.version,
        status=quote.status,
        currency=quote.currency,
        subtotal_minor=quote.subtotal_minor,
        delivery_fee_minor=quote.delivery_fee_minor,
        total_minor=quote.total_minor,
        subtotal_formatted=format_money(quote.subtotal_minor, quote.currency),
        delivery_fee_formatted=format_money(quote.delivery_fee_minor, quote.currency),
        total_formatted=format_money(quote.total_minor, quote.currency),
        payment_terms=quote.payment_terms,
        lines=quote.line_snapshot,
        address_summary=quote.address_snapshot,
        confirmation_token=raw_token,
        expires_at=quote.expires_at,
        created_at=quote.created_at,
    )


def serialize_order(order: Order) -> OrderOut:
    return OrderOut(
        id=order.id,
        public_reference=order.public_reference,
        status=order.status,
        currency=order.currency,
        subtotal_minor=order.subtotal_minor,
        delivery_fee_minor=order.delivery_fee_minor,
        total_minor=order.total_minor,
        subtotal_formatted=format_money(order.subtotal_minor, order.currency),
        delivery_fee_formatted=format_money(order.delivery_fee_minor, order.currency),
        total_formatted=format_money(order.total_minor, order.currency),
        collected_amount_minor=order.collected_amount_minor,
        collected_amount_formatted=format_money(order.collected_amount_minor, order.currency),
        collected_at=order.collected_at,
        payment_terms=order.payment_terms,
        address_snapshot=order.address_snapshot,
        cancellation_reason=order.cancellation_reason,
        cancelled_at=order.cancelled_at,
        is_simulator=order.is_simulator,
        conversation_id=order.conversation_id,
        customer_id=order.customer_id,
        lines=[
            OrderLineOut(
                id=ln.id,
                sku_snapshot=ln.sku_snapshot,
                title_snapshot=ln.title_snapshot,
                colour_snapshot=ln.colour_snapshot,
                size_snapshot=ln.size_snapshot,
                quantity=ln.quantity,
                unit_price_minor=ln.unit_price_minor,
                line_total_minor=ln.line_total_minor,
                unit_price_formatted=format_money(ln.unit_price_minor, ln.currency),
                line_total_formatted=format_money(ln.line_total_minor, ln.currency),
                currency=ln.currency,
            )
            for ln in order.lines
        ],
        shipment=(
            ShipmentOut(
                id=order.shipment.id,
                carrier=order.shipment.carrier,
                tracking_reference=order.shipment.tracking_reference,
                status=order.shipment.status,
                dispatched_at=order.shipment.dispatched_at,
                outcome_at=order.shipment.outcome_at,
                notes=order.shipment.notes,
            )
            if order.shipment
            else None
        ),
        created_at=order.created_at,
    )


def resolve_delivery_fee(business: Business, city: str) -> tuple[str | None, int | None]:
    """Match a city/zone case-insensitively against the merchant's configured international delivery zones."""
    city_clean = city.strip().lower()
    if not city_clean:
        return None, None
    zones = business.delivery_zones or {}
    for zone_name, fee in zones.items():
        if zone_name.strip().lower() == city_clean:
            return zone_name, int(fee)
    # Match common regional aliases (e.g. "Greater London" -> "London", "München" -> "Munich")
    aliases = {
        "greater london": "london",
        "münchen": "munich",
        "muenchen": "munich",
        "köln": "cologne",
        "nyc": "new york",
        "new york city": "new york",
        "melb": "melbourne",
        "syd": "sydney",
    }
    mapped = aliases.get(city_clean)
    if mapped:
        for zone_name, fee in zones.items():
            if zone_name.strip().lower() == mapped:
                return zone_name, int(fee)
    return None, None


def get_or_create_open_cart(
    db: Session,
    *,
    business_id: str,
    conversation_id: str,
    customer_id: str,
    is_simulator: bool = False,
) -> Cart:
    cart = db.scalar(
        select(Cart)
        .options(joinedload(Cart.lines).joinedload(CartLine.variant).joinedload(Variant.product))
        .where(
            Cart.business_id == business_id,
            Cart.conversation_id == conversation_id,
            Cart.status == "open",
        )
        .order_by(Cart.created_at.desc())
    )
    if cart:
        return cart
    cart = Cart(
        business_id=business_id,
        conversation_id=conversation_id,
        customer_id=customer_id,
        status="open",
        is_simulator=is_simulator,
    )
    db.add(cart)
    db.flush()
    return cart


def supersede_cart_quotes(db: Session, business_id: str, cart_id: str) -> None:
    """FR-16 / T04: Any cart edit invalidates existing active quotes & cancels pending reminders."""
    db.execute(
        update(Quote)
        .where(
            Quote.business_id == business_id,
            Quote.cart_id == cart_id,
            Quote.status == "active",
        )
        .values(status="superseded")
    )
    db.execute(
        update(OutboxEvent)
        .where(
            OutboxEvent.business_id == business_id,
            OutboxEvent.event_type == "checkout_reminder",
            OutboxEvent.status == "pending",
            OutboxEvent.event_key.like(f"checkout_reminder:{cart_id}:%"),
        )
        .values(status="cancelled", last_error="Cart edited")
    )


def update_cart_item(
    db: Session,
    *,
    business: Business,
    conversation: Conversation,
    sku: str,
    quantity: int,
    action: str = "set",  # set | add | remove
) -> Cart:
    """FR-13: Modify cart lines without reserving stock; invalidate active quotes."""
    cart = get_or_create_open_cart(
        db,
        business_id=business.id,
        conversation_id=conversation.id,
        customer_id=conversation.customer_id,
        is_simulator=conversation.is_simulator,
    )
    variant = db.scalar(
        select(Variant)
        .options(joinedload(Variant.product))
        .where(
            Variant.business_id == business.id,
            Variant.sku == sku.strip().upper(),
            Variant.is_active.is_(True),
            Variant.archived_at.is_(None),
        )
    )
    if not variant:
        raise HTTPException(status_code=404, detail=f"Active SKU '{sku}' not found in store catalogue")

    line = db.scalar(select(CartLine).where(CartLine.cart_id == cart.id, CartLine.variant_id == variant.id))

    if action == "remove" or quantity <= 0:
        if line:
            db.delete(line)
    else:
        new_qty = (line.quantity + quantity) if (line and action == "add") else quantity
        if new_qty <= 0:
            if line:
                db.delete(line)
        elif line:
            line.quantity = new_qty
        else:
            db.add(CartLine(business_id=business.id, cart_id=cart.id, variant_id=variant.id, quantity=new_qty))

    supersede_cart_quotes(db, business.id, cart.id)
    db.flush()
    db.expire(cart)
    return db.scalar(
        select(Cart)
        .options(joinedload(Cart.lines).joinedload(CartLine.variant).joinedload(Variant.product))
        .where(Cart.id == cart.id)
    )  # type: ignore[return-value]


def create_quote_for_cart(
    db: Session,
    *,
    business: Business,
    cart_id: str,
    recipient_name: str,
    street_address: str,
    city: str,
    postal_code: str = "",
    country: str = "",
    contact_phone: str | None = None,
) -> tuple[Quote, str]:
    """FR-14 & FR-15: Validate address + delivery zone, compute totals in minor units, issue versioned quote + opaque HMAC token."""
    cart = db.scalar(
        select(Cart)
        .options(joinedload(Cart.lines).joinedload(CartLine.variant).joinedload(Variant.product))
        .where(Cart.id == cart_id, Cart.business_id == business.id, Cart.status == "open")
    )
    if not cart or not cart.lines:
        raise HTTPException(status_code=400, detail="Cart is empty or no longer open")

    conv = db.get(Conversation, cart.conversation_id)
    customer = db.get(Customer, cart.customer_id)
    if not conv or not customer:
        raise HTTPException(status_code=404, detail="Conversation or customer not found")

    # Validate required address fields
    address_data = {
        "recipient_name": recipient_name.strip(),
        "street_address": street_address.strip(),
        "city": city.strip(),
        "postal_code": postal_code.strip(),
        "country": (country.strip() or business.country_code),
        "contact_phone": (contact_phone or customer.channel_identity).strip(),
    }
    missing_fields = [
        f for f in (business.required_address_fields or ["recipient_name", "street_address", "city"])
        if not address_data.get(f)
    ]
    if missing_fields:
        raise HTTPException(
            status_code=422,
            detail={"message": "Missing required delivery address fields", "missing_fields": missing_fields},
        )

    zone_name, delivery_fee_minor = resolve_delivery_fee(business, address_data["city"])
    if zone_name is None or delivery_fee_minor is None:
        supported = list((business.delivery_zones or {}).keys())
        raise HTTPException(
            status_code=422,
            detail={
                "code": "unsupported_delivery_zone",
                "message": f"Delivery to '{address_data['city']}' is not in the configured delivery zones.",
                "supported_zones": supported,
            },
        )
    address_data["delivery_zone"] = zone_name

    line_snapshot: list[dict[str, Any]] = []
    subtotal_minor = 0
    for ln in sorted(cart.lines, key=lambda x: x.variant.sku):
        v = ln.variant
        if not v.is_active or v.archived_at is not None:
            raise HTTPException(status_code=409, detail=f"SKU {v.sku} is no longer active")
        if v.available_qty < ln.quantity:
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient stock for {v.sku}: requested {ln.quantity}, available {v.available_qty}",
            )
        line_total = v.price_minor * ln.quantity
        subtotal_minor += line_total
        line_snapshot.append(
            {
                "variant_id": v.id,
                "sku": v.sku,
                "title": v.product.title,
                "colour": v.colour,
                "size": v.size,
                "quantity": ln.quantity,
                "unit_price_minor": v.price_minor,
                "line_total_minor": line_total,
                "unit_price_formatted": format_money(v.price_minor, business.currency),
                "line_total_formatted": format_money(line_total, business.currency),
                "currency": business.currency,
            }
        )

    total_minor = subtotal_minor + delivery_fee_minor
    if business.cod_limit_minor > 0 and total_minor > business.cod_limit_minor:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "order_limit_exceeded",
                "message": (
                    f"Order total {format_money(total_minor, business.currency)} exceeds the merchant limit "
                    f"of {format_money(business.cod_limit_minor, business.currency)}. Staff approval required."
                ),
            },
        )

    # Supersede older active quotes and increment version
    supersede_cart_quotes(db, business.id, cart.id)
    max_version = db.scalar(select(func.coalesce(func.max(Quote.version), 0)).where(Quote.cart_id == cart.id)) or 0
    new_version = int(max_version) + 1
    expires_at = expires_in(15)

    quote = Quote(
        business_id=business.id,
        cart_id=cart.id,
        conversation_id=conv.id,
        channel_id=conv.channel_id,
        customer_id=customer.id,
        version=new_version,
        status="active",
        currency=business.currency,
        subtotal_minor=subtotal_minor,
        delivery_fee_minor=delivery_fee_minor,
        total_minor=total_minor,
        line_snapshot=line_snapshot,
        address_snapshot=address_data,
        payment_terms=business.payment_terms_label,
        confirmation_token_hash="pending",
        is_simulator=cart.is_simulator,
        expires_at=expires_at,
    )
    db.add(quote)
    db.flush()

    raw_token = create_confirmation_token(
        business_id=business.id,
        channel_id=conv.channel_id,
        customer_id=customer.id,
        quote_id=quote.id,
        quote_version=quote.version,
        expires_at=expires_at,
    )
    quote.confirmation_token_hash = hash_token(raw_token)

    # Persist shopper's latest address for convenience
    customer.saved_address = address_data
    if address_data["recipient_name"] and not customer.display_name:
        customer.display_name = address_data["recipient_name"]

    # Schedule optional unconfirmed checkout reminder ONLY if rule enabled & customer not opted out
    reminder_rule = db.scalar(
        select(AutomationRule).where(
            AutomationRule.business_id == business.id,
            AutomationRule.rule_key == "unconfirmed_checkout_reminder",
        )
    )
    if reminder_rule and reminder_rule.enabled and not customer.opted_out:
        delay_min = int((reminder_rule.config or {}).get("delay_minutes", 10))
        db.add(
            OutboxEvent(
                business_id=business.id,
                conversation_id=conv.id,
                event_type="checkout_reminder",
                event_key=f"checkout_reminder:{cart.id}:v{quote.version}",
                payload={"quote_id": quote.id, "cart_id": cart.id, "conversation_id": conv.id},
                available_at=utcnow() + timedelta(minutes=delay_min),
            )
        )

    db.flush()
    return quote, raw_token


def _generate_public_order_ref(business: Business) -> str:
    prefix = business.country_code.upper()[:2]
    suffix = secrets.token_hex(3).upper()
    return f"CP-{prefix}-{suffix}"


def confirm_quote_order(
    db: Session,
    *,
    business: Business,
    quote_id: str,
    confirmation_token: str,
    idempotency_key: str,
    explicit_confirmation: bool = True,
    expected_customer_id: str | None = None,
    expected_channel_id: str | None = None,
) -> tuple[Order, bool]:
    """
    FR-16 / T04 / T05: Dedicated confirmation handler.
    - Requires explicit confirmation & valid opaque confirmation token bound to tenant/channel/shopper/quote version.
    - Business-scoped idempotency returns the existing order on replay without double reservation or duplicate receipt jobs.
    - Acquires row locks in stable sorted order on variants to prevent overselling & deadlocks.
    - Atomically reserves stock, creates Order + OrderLines, queues 1 receipt + 1 staff alert (+ low stock alert if crossed).
    Returns (order, created_new).
    """
    if not explicit_confirmation:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation is required; ambiguous replies cannot create an order.",
        )

    # 1. Idempotency check scoped to the business
    existing_order = db.scalar(
        select(Order)
        .options(joinedload(Order.lines), joinedload(Order.shipment))
        .where(
            Order.business_id == business.id,
            Order.idempotency_key == idempotency_key,
        )
    )
    if existing_order:
        return existing_order, False

    # 2. Lock quote row FOR UPDATE
    quote = db.scalar(
        select(Quote)
        .where(Quote.id == quote_id, Quote.business_id == business.id)
        .with_for_update()
    )
    if not quote:
        raise HTTPException(status_code=404, detail="Quote not found")

    # If quote already accepted and matches idempotent replay by quote_id
    if quote.status == "accepted":
        prior = db.scalar(
            select(Order)
            .options(joinedload(Order.lines), joinedload(Order.shipment))
            .where(Order.business_id == business.id, Order.quote_id == quote.id)
        )
        if prior:
            return prior, False

    if quote.status != "active":
        raise HTTPException(
            status_code=409,
            detail=f"Quote is no longer active (status: {quote.status}). Please review and approve the updated quote.",
        )

    now = utcnow()
    if quote.expires_at <= now:
        quote.status = "expired"
        db.flush()
        raise HTTPException(
            status_code=409,
            detail="Quote has expired (15-minute validity window). Please request a fresh quote.",
        )

    # 3. Verify opaque confirmation token binding
    ok, reason = verify_confirmation_token(
        confirmation_token,
        expected_business_id=business.id,
        expected_channel_id=expected_channel_id or quote.channel_id,
        expected_customer_id=expected_customer_id or quote.customer_id,
        expected_quote_id=quote.id,
        expected_quote_version=quote.version,
    )
    if not ok or hash_token(confirmation_token) != quote.confirmation_token_hash:
        raise HTTPException(
            status_code=409,
            detail=f"Invalid or superseded confirmation token ({reason}). Please approve the latest quote.",
        )

    # 4. Re-verify delivery fee hasn't changed since quote
    city = (quote.address_snapshot or {}).get("city", "")
    _, current_delivery_fee = resolve_delivery_fee(business, city)
    if current_delivery_fee is None or current_delivery_fee != quote.delivery_fee_minor:
        quote.status = "superseded"
        db.flush()
        raise HTTPException(
            status_code=409,
            detail="Delivery fee has changed since this quote was prepared. Please review a fresh quote.",
        )

    # 5. Lock all referenced variants in STABLE SORTED ORDER by variant_id (deadlock-free)
    line_items = quote.line_snapshot or []
    variant_ids = sorted({ln["variant_id"] for ln in line_items})
    locked_variants = {
        v.id: v
        for v in db.scalars(
            select(Variant)
            .where(Variant.business_id == business.id, Variant.id.in_(variant_ids))
            .order_by(Variant.id)
            .with_for_update()
        )
    }

    # 6. Validate active flag, unchanged price, and sufficient available stock
    for ln in line_items:
        vid = ln["variant_id"]
        qty = int(ln["quantity"])
        v = locked_variants.get(vid)
        if not v or not v.is_active or v.archived_at is not None:
            raise HTTPException(status_code=409, detail=f"SKU {ln['sku']} is no longer available")
        if v.price_minor != int(ln["unit_price_minor"]):
            quote.status = "superseded"
            db.flush()
            raise HTTPException(
                status_code=409,
                detail=f"Price changed for {v.sku}. Please review the revised quote.",
            )
        if v.available_qty < qty:
            # Find in-stock alternatives in same store for shopper UX
            alts = list(
                db.scalars(
                    select(Variant)
                    .options(joinedload(Variant.product))
                    .where(
                        Variant.business_id == business.id,
                        Variant.is_active.is_(True),
                        Variant.archived_at.is_(None),
                        (Variant.on_hand_qty - Variant.reserved_qty) > 0,
                    )
                    .limit(3)
                )
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "insufficient_stock",
                    "message": f"Sorry, {v.sku} just sold out (available: {v.available_qty}, requested: {qty}).",
                    "alternatives": [
                        {
                            "sku": a.sku,
                            "title": a.product.title,
                            "size": a.size,
                            "price_formatted": format_money(a.price_minor, a.currency),
                        }
                        for a in alts
                    ],
                },
            )

    # 7. Reserve stock and create Order + OrderLines in ONE transaction
    order = Order(
        business_id=business.id,
        quote_id=quote.id,
        cart_id=quote.cart_id,
        conversation_id=quote.conversation_id,
        customer_id=quote.customer_id,
        public_reference=_generate_public_order_ref(business),
        idempotency_key=idempotency_key,
        status="confirmed",
        currency=quote.currency,
        subtotal_minor=quote.subtotal_minor,
        delivery_fee_minor=quote.delivery_fee_minor,
        total_minor=quote.total_minor,
        payment_terms=quote.payment_terms,
        address_snapshot=quote.address_snapshot,
        is_simulator=quote.is_simulator,
    )
    db.add(order)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Order)
            .options(joinedload(Order.lines), joinedload(Order.shipment))
            .where(Order.business_id == business.id, Order.idempotency_key == idempotency_key)
        )
        if existing:
            return existing, False
        raise HTTPException(status_code=409, detail="Order already confirmed for this quote") from None

    low_stock_triggers: list[Variant] = []
    for ln in line_items:
        v = locked_variants[ln["variant_id"]]
        qty = int(ln["quantity"])
        v.reserved_qty += qty
        db.add(
            OrderLine(
                business_id=business.id,
                order_id=order.id,
                variant_id=v.id,
                sku_snapshot=ln["sku"],
                title_snapshot=ln["title"],
                colour_snapshot=ln["colour"],
                size_snapshot=ln["size"],
                quantity=qty,
                unit_price_minor=int(ln["unit_price_minor"]),
                line_total_minor=int(ln["line_total_minor"]),
                currency=quote.currency,
            )
        )
        db.add(
            StockMovement(
                business_id=business.id,
                variant_id=v.id,
                movement_type="reserve",
                delta_on_hand=0,
                delta_reserved=qty,
                reason=f"Reserved for order {order.public_reference}",
                reference_id=order.id,
            )
        )
        if v.available_qty <= v.low_stock_threshold and not v.low_stock_alerted:
            v.low_stock_alerted = True
            low_stock_triggers.append(v)

    quote.status = "accepted"
    db.execute(update(Cart).where(Cart.id == quote.cart_id).values(status="converted"))

    # Cancel any pending checkout reminder for this cart
    db.execute(
        update(OutboxEvent)
        .where(
            OutboxEvent.business_id == business.id,
            OutboxEvent.event_type == "checkout_reminder",
            OutboxEvent.status == "pending",
            OutboxEvent.event_key.like(f"checkout_reminder:{quote.cart_id}:%"),
        )
        .values(status="cancelled", last_error="Order confirmed")
    )

    # Queue exactly ONE receipt and ONE staff alert per order (unique event keys!)
    db.add(
        OutboxEvent(
            business_id=business.id,
            conversation_id=order.conversation_id,
            event_type="order_receipt",
            event_key=f"order_receipt:{order.id}",
            payload={
                "order_id": order.id,
                "public_reference": order.public_reference,
                "conversation_id": order.conversation_id,
                "total_formatted": format_money(order.total_minor, order.currency),
            },
        )
    )
    db.add(
        OutboxEvent(
            business_id=business.id,
            conversation_id=order.conversation_id,
            event_type="staff_alert",
            event_key=f"staff_alert:{order.id}",
            payload={
                "order_id": order.id,
                "public_reference": order.public_reference,
                "total_formatted": format_money(order.total_minor, order.currency),
                "recipient": business.escalation_recipient,
            },
        )
    )

    for v in low_stock_triggers:
        db.add(
            OutboxEvent(
                business_id=business.id,
                event_type="low_stock_alert",
                event_key=f"low_stock:{v.id}:{v.available_qty}:{order.id}",
                payload={
                    "variant_id": v.id,
                    "sku": v.sku,
                    "available_qty": v.available_qty,
                    "threshold": v.low_stock_threshold,
                    "business_slug": business.slug,
                },
            )
        )

    if quote.is_simulator and not business.sandbox_test_order_passed:
        business.sandbox_test_order_passed = True

    db.flush()
    reloaded = db.scalar(
        select(Order)
        .options(joinedload(Order.lines), joinedload(Order.shipment))
        .where(Order.id == order.id)
    )
    return reloaded, True  # type: ignore[return-value]


def dispatch_order(
    db: Session,
    *,
    business: Business,
    order_id: str,
    carrier: str,
    tracking_reference: str | None,
    actor_user_id: str,
) -> Order:
    """Confirmed -> Dispatched: reduce on_hand and reserved together. Block dispatch of cancelled orders."""
    order = db.scalar(
        select(Order)
        .options(joinedload(Order.lines), joinedload(Order.shipment))
        .where(Order.id == order_id, Order.business_id == business.id)
        .with_for_update(of=Order)
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "cancelled":
        raise HTTPException(status_code=409, detail="Cannot dispatch a cancelled order")
    if order.status != "confirmed":
        raise HTTPException(status_code=409, detail=f"Order cannot be dispatched from status '{order.status}'")

    vids = sorted({ln.variant_id for ln in order.lines if ln.variant_id})
    locked = {
        v.id: v
        for v in db.scalars(
            select(Variant)
            .where(Variant.business_id == business.id, Variant.id.in_(vids))
            .order_by(Variant.id)
            .with_for_update()
        )
    }

    for ln in order.lines:
        if ln.variant_id and ln.variant_id in locked:
            v = locked[ln.variant_id]
            v.on_hand_qty -= ln.quantity
            v.reserved_qty -= ln.quantity
            db.add(
                StockMovement(
                    business_id=business.id,
                    variant_id=v.id,
                    movement_type="dispatch",
                    delta_on_hand=-ln.quantity,
                    delta_reserved=-ln.quantity,
                    reason=f"Dispatched order {order.public_reference} via {carrier}",
                    actor_user_id=actor_user_id,
                    reference_id=order.id,
                )
            )

    order.status = "dispatched"
    shipment = Shipment(
        business_id=business.id,
        order_id=order.id,
        carrier=carrier.strip(),
        tracking_reference=tracking_reference.strip() if tracking_reference else None,
        status="dispatched",
    )
    db.add(shipment)
    db.add(
        OutboxEvent(
            business_id=business.id,
            conversation_id=order.conversation_id,
            event_type="shipment_update",
            event_key=f"shipment_update:{order.id}:dispatched",
            payload={
                "order_id": order.id,
                "public_reference": order.public_reference,
                "state": "dispatched",
                "carrier": shipment.carrier,
                "tracking_reference": shipment.tracking_reference,
            },
        )
    )
    db.flush()
    return db.scalar(
        select(Order).options(joinedload(Order.lines), joinedload(Order.shipment)).where(Order.id == order.id)
    )  # type: ignore[return-value]


def cancel_order(
    db: Session,
    *,
    business: Business,
    order_id: str,
    reason: str,
    actor_user_id: str,
) -> tuple[Order, bool]:
    """
    Confirmed -> Cancelled (FR-17 / T06):
    - Releases reservation EXACTLY ONCE.
    - Calling cancel a second time on a cancelled order is idempotent and does NOT release stock again.
    - After dispatch, blocks direct cancellation and requires staff handling.
    """
    order = db.scalar(
        select(Order)
        .options(joinedload(Order.lines), joinedload(Order.shipment))
        .where(Order.id == order_id, Order.business_id == business.id)
        .with_for_update(of=Order)
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "cancelled":
        return order, False
    if order.status != "confirmed":
        raise HTTPException(
            status_code=409,
            detail=f"Order in status '{order.status}' cannot be cancelled directly after dispatch; route to staff.",
        )

    vids = sorted({ln.variant_id for ln in order.lines if ln.variant_id})
    locked = {
        v.id: v
        for v in db.scalars(
            select(Variant)
            .where(Variant.business_id == business.id, Variant.id.in_(vids))
            .order_by(Variant.id)
            .with_for_update()
        )
    }

    for ln in order.lines:
        if ln.variant_id and ln.variant_id in locked:
            v = locked[ln.variant_id]
            v.reserved_qty = max(0, v.reserved_qty - ln.quantity)
            if v.available_qty > v.low_stock_threshold:
                v.low_stock_alerted = False
            db.add(
                StockMovement(
                    business_id=business.id,
                    variant_id=v.id,
                    movement_type="release",
                    delta_on_hand=0,
                    delta_reserved=-ln.quantity,
                    reason=f"Cancelled order {order.public_reference}: {reason}",
                    actor_user_id=actor_user_id,
                    reference_id=order.id,
                )
            )

    order.status = "cancelled"
    order.cancellation_reason = reason.strip()
    order.cancelled_at = utcnow()
    db.flush()
    return order, True


def record_delivery_outcome(
    db: Session,
    *,
    business: Business,
    order_id: str,
    outcome: str,
    notes: str | None,
    restock_resellable_units: bool,
    actor_user_id: str,
) -> Order:
    """Dispatched -> Delivered or Returned. Only inspected, resellable returned units go back into stock."""
    order = db.scalar(
        select(Order)
        .options(joinedload(Order.lines), joinedload(Order.shipment))
        .where(Order.id == order_id, Order.business_id == business.id)
        .with_for_update(of=Order)
    )
    if not order or not order.shipment:
        raise HTTPException(status_code=404, detail="Dispatched order or shipment not found")
    if order.status != "dispatched":
        raise HTTPException(status_code=409, detail=f"Order must be dispatched to record outcome (current: {order.status})")

    order.status = outcome
    order.shipment.status = outcome
    order.shipment.outcome_at = utcnow()
    if notes:
        order.shipment.notes = notes.strip()

    if outcome == "returned" and restock_resellable_units:
        vids = sorted({ln.variant_id for ln in order.lines if ln.variant_id})
        locked = {
            v.id: v
            for v in db.scalars(
                select(Variant)
                .where(Variant.business_id == business.id, Variant.id.in_(vids))
                .order_by(Variant.id)
                .with_for_update()
            )
        }
        for ln in order.lines:
            if ln.variant_id and ln.variant_id in locked:
                v = locked[ln.variant_id]
                v.on_hand_qty += ln.quantity
                if v.available_qty > v.low_stock_threshold:
                    v.low_stock_alerted = False
                db.add(
                    StockMovement(
                        business_id=business.id,
                        variant_id=v.id,
                        movement_type="return_restock",
                        delta_on_hand=ln.quantity,
                        delta_reserved=0,
                        reason=f"Inspected resellable return restocked for {order.public_reference}",
                        actor_user_id=actor_user_id,
                        reference_id=order.id,
                    )
                )

    db.add(
        OutboxEvent(
            business_id=business.id,
            conversation_id=order.conversation_id,
            event_type="shipment_update",
            event_key=f"shipment_update:{order.id}:{outcome}",
            payload={
                "order_id": order.id,
                "public_reference": order.public_reference,
                "state": outcome,
            },
        )
    )
    db.flush()
    return order


def record_payment_collection(
    db: Session,
    *,
    business: Business,
    order_id: str,
    amount_minor: int,
    actor_user_id: str,
) -> Order:
    """Track COD / invoice payment collection separately from delivery status."""
    order = db.scalar(
        select(Order)
        .options(joinedload(Order.lines), joinedload(Order.shipment))
        .where(Order.id == order_id, Order.business_id == business.id)
        .with_for_update(of=Order)
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "cancelled":
        raise HTTPException(status_code=409, detail="Cannot record payment collection on a cancelled order")
    order.collected_amount_minor = amount_minor
    order.collected_at = utcnow()
    db.flush()
    return order


def open_return_ticket(
    db: Session,
    *,
    business: Business,
    order_id: str,
    reason: str,
    conversation_id: str | None = None,
) -> ReturnTicket:
    """FR-17 / T06: Open a return ticket WITHOUT refunding money or increasing stock."""
    order = db.scalar(select(Order).where(Order.id == order_id, Order.business_id == business.id))
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    ticket = ReturnTicket(
        business_id=business.id,
        order_id=order.id,
        conversation_id=conversation_id or order.conversation_id,
        reason=reason.strip(),
        status="open",
        resellable_units_restocked=0,
    )
    db.add(ticket)
    db.flush()
    return ticket
