from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.logging import redact_dict
from app.core.money import format_money
from app.models.entities import (
    Business,
    Cart,
    Conversation,
    Customer,
    Order,
    OutboxEvent,
    Product,
    ToolRun,
    Variant,
)
from app.modules.checkout.service import (
    create_quote_for_cart,
    open_return_ticket,
    serialize_quote,
    update_cart_item,
)
from app.modules.knowledge.service import search_approved_policies

# ---------------------------------------------------------------------------
# Strict Pydantic tool input schemas (AI-02, AI-03)
# ---------------------------------------------------------------------------


class SearchProductsArgs(BaseModel):
    query: str | None = Field(default=None, max_length=200)
    colour: str | None = Field(default=None, max_length=50)
    size: str | None = Field(default=None, max_length=20)
    fit: str | None = Field(default=None, max_length=50)
    category: str | None = Field(default=None, max_length=60)
    max_price_minor: int | None = Field(default=None, ge=0)
    include_out_of_stock: bool = False


class GetProductDetailsArgs(BaseModel):
    sku: str = Field(min_length=2, max_length=80)


class GetPolicyArgs(BaseModel):
    query: str = Field(min_length=2, max_length=300)


class UpdateCartArgs(BaseModel):
    sku: str = Field(min_length=2, max_length=80)
    quantity: int = Field(ge=0, le=50)
    action: str = Field(default="set", pattern=r"^(set|add|remove)$")


class PrepareQuoteArgs(BaseModel):
    recipient_name: str = Field(min_length=1, max_length=160)
    street_address: str = Field(min_length=3, max_length=300)
    city: str = Field(min_length=1, max_length=120)
    postal_code: str = Field(default="", max_length=40)
    country: str = Field(default="", max_length=80)


class GetOrderStatusArgs(BaseModel):
    public_reference: str | None = Field(default=None, max_length=60)


class RequestHandoverArgs(BaseModel):
    reason: str = Field(min_length=3, max_length=255)
    summary: str = Field(min_length=3, max_length=1000)
    linked_order_reference: str | None = Field(default=None, max_length=60)
    open_return_for_order: bool = False


# ---------------------------------------------------------------------------
# Tenant-bound tool executor with redacted ToolRun audit logging
# ---------------------------------------------------------------------------


def _normalize_colour(val: str) -> set[str]:
    v = val.strip().lower()
    mapping = {
        "black": {"black", "schwarz", "schwarzes", "noir", "noire"},
        "white": {"white", "weiss", "weiß", "weisses", "blanc", "blanche"},
        "navy": {"navy", "marine", "dunkelblau", "bleu marine", "blue"},
        "olive": {"olive", "oliv", "green", "grün", "vert"},
        "sand": {"sand", "beige"},
    }
    for canon, syns in mapping.items():
        if v in syns or v == canon:
            return syns | {canon}
    return {v}


def _normalize_size(val: str) -> str:
    v = val.strip().lower()
    mapping = {"large": "L", "gross": "L", "groß": "L", "grand": "L", "medium": "M", "small": "S", "extra large": "XL"}
    return mapping.get(v, v.upper())


class AgentToolRunner:
    """Executes ONLY typed, allow-listed tools bound strictly to trusted backend tenant + shopper context."""

    def __init__(
        self,
        *,
        db: Session,
        business: Business,
        conversation: Conversation,
        customer: Customer,
        correlation_id: str,
        provider_name: str,
        prompt_version: str,
    ) -> None:
        self.db = db
        self.business = business
        self.conversation = conversation
        self.customer = customer
        self.correlation_id = correlation_id
        self.provider_name = provider_name
        self.prompt_version = prompt_version
        self.tool_call_count = 0

    def _record_run(
        self,
        tool_name: str,
        raw_args: dict[str, Any],
        outcome: str,
        started_monotonic: float,
        estimated_cost_minor: int = 0,
    ) -> None:
        elapsed_ms = int((time.monotonic() - started_monotonic) * 1000)
        self.db.add(
            ToolRun(
                business_id=self.business.id,
                conversation_id=self.conversation.id,
                correlation_id=self.correlation_id,
                provider=self.provider_name,
                prompt_version=self.prompt_version,
                tool_name=tool_name,
                redacted_args=redact_dict(raw_args),
                outcome=outcome,
                latency_ms=elapsed_ms,
                estimated_cost_minor=estimated_cost_minor,
            )
        )
        if estimated_cost_minor > 0:
            self.business.monthly_cost_used_minor += estimated_cost_minor

    def execute(self, tool_name: str, raw_args: dict[str, Any]) -> dict[str, Any]:
        if self.tool_call_count >= 4:
            return {"ok": False, "error": "tool_call_limit_exceeded"}
        self.tool_call_count += 1
        t0 = time.monotonic()

        dispatch: dict[str, tuple[type[BaseModel], Any]] = {
            "search_products": (SearchProductsArgs, self._search_products),
            "get_product_details": (GetProductDetailsArgs, self._get_product_details),
            "get_policy": (GetPolicyArgs, self._get_policy),
            "update_cart": (UpdateCartArgs, self._update_cart),
            "prepare_quote": (PrepareQuoteArgs, self._prepare_quote),
            "get_order_status": (GetOrderStatusArgs, self._get_order_status),
            "request_handover": (RequestHandoverArgs, self._request_handover),
        }
        if tool_name not in dispatch:
            self._record_run(tool_name, raw_args, "blocked", t0)
            return {"ok": False, "error": f"Tool '{tool_name}' is not permitted"}

        schema_cls, fn = dispatch[tool_name]
        try:
            validated = schema_cls.model_validate(raw_args)
            res = fn(validated)
            self._record_run(tool_name, validated.model_dump(), "ok" if res.get("ok", True) else "error", t0)
            return res
        except Exception as exc:
            self._record_run(tool_name, raw_args, "error", t0)
            return {"ok": False, "error": str(exc)}

    def _search_products(self, args: SearchProductsArgs) -> dict[str, Any]:
        variants = list(
            self.db.scalars(
                select(Variant)
                .join(Product, Product.id == Variant.product_id)
                .options(joinedload(Variant.product))
                .where(
                    Variant.business_id == self.business.id,
                    Variant.is_active.is_(True),
                    Variant.archived_at.is_(None),
                    Product.is_active.is_(True),
                )
                .order_by(Variant.price_minor.asc(), Variant.sku.asc())
            ).unique()
        )

        colour_set = _normalize_colour(args.colour) if args.colour else None
        size_norm = _normalize_size(args.size) if args.size else None
        fit_norm = args.fit.strip().lower() if args.fit else None
        q_lower = (args.query or "").strip().lower()

        exact_matches: list[Variant] = []
        unavailable_constraints: list[str] = []
        over_budget_available: list[Variant] = []

        for v in variants:
            # Colour filter
            if colour_set and v.colour.strip().lower() not in colour_set:
                continue
            # Size filter
            if size_norm and v.size.strip().upper() != size_norm:
                continue
            # Fit filter
            if fit_norm:
                prod_fit = (v.product.fit or "").lower()
                hay = f"{v.product.title} {prod_fit} {' '.join(v.product.aliases or [])}".lower()
                if fit_norm not in hay and not (fit_norm in {"locker", "ample", "boxy", "loose"} and "oversized" in hay):
                    continue
            # Category / keyword filter (lightweight matching against title, category, aliases)
            if args.category and args.category.lower() not in v.product.category.lower():
                continue
            if q_lower:
                alias_str = " ".join(v.product.aliases or [])
                hay = f"{v.sku} {v.product.title} {v.product.category} {v.colour} {v.size} {v.product.fit or ''} {alias_str}".lower()
                # Check if at least one meaningful product word matches (shirt/tee/hoodie/trouser/jumper)
                product_words = [
                    w for w in ("shirt", "t-shirt", "tee", "hoodie", "jumper", "sweater", "cargo", "trouser", "knit", "jacket", "jacke", "veste")
                    if w in q_lower
                ]
                if product_words and not any(pw in hay for pw in product_words):
                    # Also allow "shirt" to match "t-shirt"
                    if not (any(pw in {"shirt", "tee", "t-shirt"} for pw in product_words) and "shirt" in hay):
                        continue

            # Stock check
            if not args.include_out_of_stock and v.available_qty <= 0:
                unavailable_constraints.append(f"{v.sku} is currently out of stock")
                continue

            # Budget ceiling check (FR-11: NEVER silently exceed stated budget!)
            if args.max_price_minor is not None and v.price_minor > args.max_price_minor:
                over_budget_available.append(v)
                continue

            exact_matches.append(v)

        top3 = exact_matches[:3]
        serialized = [
            {
                "variant_id": v.id,
                "sku": v.sku,
                "title": v.product.title,
                "colour": v.colour,
                "size": v.size,
                "fit": v.product.fit,
                "material": v.product.material,
                "price_minor": v.price_minor,
                "price_formatted": format_money(v.price_minor, v.currency),
                "available_qty": v.available_qty,
                "image_url": v.product.image_url,
            }
            for v in top3
        ]

        return {
            "ok": True,
            "matches": serialized,
            "over_budget_count": len(over_budget_available),
            "lowest_over_budget_price": (
                format_money(over_budget_available[0].price_minor, over_budget_available[0].currency)
                if over_budget_available
                else None
            ),
            "out_of_stock_notes": unavailable_constraints[:3],
            "currency": self.business.currency,
            "tax_label": self.business.tax_label,
        }

    def _get_product_details(self, args: GetProductDetailsArgs) -> dict[str, Any]:
        v = self.db.scalar(
            select(Variant)
            .options(joinedload(Variant.product))
            .where(
                Variant.business_id == self.business.id,
                Variant.sku == args.sku.strip().upper(),
                Variant.is_active.is_(True),
                Variant.archived_at.is_(None),
            )
        )
        if not v:
            return {"ok": False, "error": "SKU not found"}
        return {
            "ok": True,
            "variant_id": v.id,
            "sku": v.sku,
            "title": v.product.title,
            "colour": v.colour,
            "size": v.size,
            "fit": v.product.fit,
            "material": v.product.material,
            "price_minor": v.price_minor,
            "price_formatted": format_money(v.price_minor, v.currency),
            "available_qty": v.available_qty,
            "image_url": v.product.image_url,
        }

    def _get_policy(self, args: GetPolicyArgs) -> dict[str, Any]:
        res = search_approved_policies(self.db, business=self.business, query=args.query, limit=4)
        return {"ok": True, **res}

    def _update_cart(self, args: UpdateCartArgs) -> dict[str, Any]:
        cart: Cart = update_cart_item(
            self.db,
            business=self.business,
            conversation=self.conversation,
            sku=args.sku,
            quantity=args.quantity,
            action=args.action,
        )
        return {
            "ok": True,
            "cart_id": cart.id,
            "lines": [
                {
                    "sku": ln.variant.sku,
                    "title": ln.variant.product.title,
                    "size": ln.variant.size,
                    "colour": ln.variant.colour,
                    "quantity": ln.quantity,
                    "unit_price_minor": ln.variant.price_minor,
                    "unit_price_formatted": format_money(ln.variant.price_minor, self.business.currency),
                }
                for ln in cart.lines
            ],
        }

    def _prepare_quote(self, args: PrepareQuoteArgs) -> dict[str, Any]:
        cart = self.db.scalar(
            select(Cart)
            .where(
                Cart.business_id == self.business.id,
                Cart.conversation_id == self.conversation.id,
                Cart.status == "open",
            )
            .order_by(Cart.created_at.desc())
        )
        if not cart:
            return {"ok": False, "error": "No open cart found"}
        quote, raw_token = create_quote_for_cart(
            self.db,
            business=self.business,
            cart_id=cart.id,
            recipient_name=args.recipient_name,
            street_address=args.street_address,
            city=args.city,
            postal_code=args.postal_code,
            country=args.country,
            contact_phone=self.customer.channel_identity,
        )
        q_out = serialize_quote(quote, raw_token=raw_token)
        return {"ok": True, "quote": q_out.model_dump(mode="json")}

    def _get_order_status(self, args: GetOrderStatusArgs) -> dict[str, Any]:
        """FR-17 / T09: Return order status ONLY after matching BOTH active business AND verified shopper."""
        stmt = (
            select(Order)
            .options(joinedload(Order.shipment), joinedload(Order.lines))
            .where(
                Order.business_id == self.business.id,
                Order.customer_id == self.customer.id,
            )
        )
        if args.public_reference:
            stmt = stmt.where(Order.public_reference == args.public_reference.strip().upper())
        else:
            stmt = stmt.order_by(Order.created_at.desc()).limit(1)

        order = self.db.scalar(stmt)
        if not order:
            return {
                "ok": False,
                "found": False,
                "message": "No matching order was found for your verified number at this store.",
            }
        return {
            "ok": True,
            "found": True,
            "public_reference": order.public_reference,
            "status": order.status,
            "total_formatted": format_money(order.total_minor, order.currency),
            "carrier": order.shipment.carrier if order.shipment else None,
            "tracking_reference": order.shipment.tracking_reference if order.shipment else None,
        }

    def _request_handover(self, args: RequestHandoverArgs) -> dict[str, Any]:
        """FR-20: Pause AI on this conversation, assign reason/summary/linked order, cancel pending reminders."""
        linked_order_id: str | None = None
        if args.linked_order_reference:
            ord_obj = self.db.scalar(
                select(Order).where(
                    Order.business_id == self.business.id,
                    Order.customer_id == self.customer.id,
                    Order.public_reference == args.linked_order_reference.strip().upper(),
                )
            )
            if ord_obj:
                linked_order_id = ord_obj.id
                if args.open_return_for_order:
                    open_return_ticket(
                        self.db,
                        business=self.business,
                        order_id=ord_obj.id,
                        reason=args.reason,
                        conversation_id=self.conversation.id,
                    )
        elif args.open_return_for_order:
            latest = self.db.scalar(
                select(Order)
                .where(Order.business_id == self.business.id, Order.customer_id == self.customer.id)
                .order_by(Order.created_at.desc())
                .limit(1)
            )
            if latest:
                linked_order_id = latest.id
                open_return_ticket(
                    self.db,
                    business=self.business,
                    order_id=latest.id,
                    reason=args.reason,
                    conversation_id=self.conversation.id,
                )

        self.conversation.mode = "human"
        self.conversation.handover_reason = args.reason
        self.conversation.handover_summary = args.summary
        if linked_order_id:
            self.conversation.linked_order_id = linked_order_id
        self.db.flush()

        # Cancel any pending unconfirmed checkout reminders on staff takeover
        pending_reminders = list(
            self.db.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.business_id == self.business.id,
                    OutboxEvent.conversation_id == self.conversation.id,
                    OutboxEvent.event_type == "checkout_reminder",
                    OutboxEvent.status == "pending",
                )
            )
        )
        for ev in pending_reminders:
            ev.status = "cancelled"
            ev.last_error = "Conversation transferred to staff"

        return {
            "ok": True,
            "handed_over": True,
            "support_contact": self.business.support_contact,
            "business_hours": self.business.business_hours,
            "linked_order_id": linked_order_id,
        }
