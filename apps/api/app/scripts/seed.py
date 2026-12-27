from __future__ import annotations

import json
import secrets
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import admin_session
from app.core.security import hash_password, utcnow
from app.models.entities import (
    AutomationRule,
    Business,
    Channel,
    ConsentEvent,
    Customer,
    KnowledgeChunk,
    KnowledgeDocument,
    Membership,
    Product,
    StockMovement,
    User,
    Variant,
)

DEMO_CREDENTIALS_PATH = Path(".demo-credentials.json")


def _load_or_generate_demo_passwords(creds_path: Path) -> dict[str, str]:
    """Generate demo-only credentials locally on first run, or use DEMO_SEED_PASSWORD on shell-less cloud demos."""
    settings = get_settings()
    if settings.demo_seed_password and settings.app_env != "production" and settings.enable_demo_mode:
        pwd = settings.demo_seed_password
        return {
            "owner@northgate-uk.demo": pwd,
            "support@northgate-uk.demo": pwd,
            "owner@atelier-berlin.demo": pwd,
            "support@atelier-berlin.demo": pwd,
            "operator@commercepilot.demo": pwd,
        }
    if creds_path.exists():
        try:
            data = json.loads(creds_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "accounts" in data:
                return {acc["email"]: acc["password"] for acc in data["accounts"]}
        except Exception:
            pass
    return {
        "owner@northgate-uk.demo": f"NgOwner-{secrets.token_hex(4)}!",
        "support@northgate-uk.demo": f"NgAgent-{secrets.token_hex(4)}!",
        "owner@atelier-berlin.demo": f"AbOwner-{secrets.token_hex(4)}!",
        "support@atelier-berlin.demo": f"AbAgent-{secrets.token_hex(4)}!",
        "operator@commercepilot.demo": f"CpOps-{secrets.token_hex(4)}!",
    }


def _upsert_user(
    db: Session,
    *,
    email: str,
    full_name: str,
    password: str,
    is_provider_operator: bool = False,
    mfa_enabled: bool = False,
) -> User:
    user = db.scalar(select(User).where(User.email == email))
    if user:
        user.password_hash = hash_password(password)
        user.is_active = True
        return user
    user = User(
        email=email,
        full_name=full_name,
        password_hash=hash_password(password),
        is_provider_operator=is_provider_operator,
        mfa_enabled=mfa_enabled,
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def _upsert_membership(db: Session, *, business_id: str, user_id: str, role: str) -> Membership:
    mem = db.scalar(
        select(Membership).where(
            Membership.business_id == business_id,
            Membership.user_id == user_id,
        )
    )
    if mem:
        return mem
    mem = Membership(business_id=business_id, user_id=user_id, role=role, status="active")
    db.add(mem)
    db.flush()
    return mem


def _upsert_channel(
    db: Session,
    *,
    business_id: str,
    channel_type: str,
    display_phone_number: str,
    provider_phone_id: str,
) -> Channel:
    ch = db.scalar(select(Channel).where(Channel.provider_phone_id == provider_phone_id))
    if ch:
        return ch
    now = utcnow()
    ch = Channel(
        business_id=business_id,
        channel_type=channel_type,
        display_phone_number=display_phone_number,
        provider_phone_id=provider_phone_id,
        coexistence_mode="new_number",
        is_active=True,
        verified_inbound_at=now,
        verified_outbound_at=now,
        last_health_status="healthy",
        last_health_checked_at=now,
    )
    db.add(ch)
    db.flush()
    return ch


def _seed_automation_rules(db: Session, business_id: str) -> None:
    defaults = [
        ("order_confirmed_receipt", "Order Confirmed Receipt & Staff Alert", True, {}),
        ("unconfirmed_checkout_reminder", "Unconfirmed Checkout Reminder (10 min)", False, {"delay_minutes": 10}),
        ("low_stock_alert", "Low Stock Threshold Owner Alert", True, {"webhook_optional": True}),
        ("shipment_updates", "Shipment Status Customer Updates", True, {}),
        ("daily_close_summary", "Daily Close Owner Summary Email", True, {"send_hour_local": 21}),
    ]
    for rule_key, display_name, enabled, cfg in defaults:
        exists = db.scalar(
            select(AutomationRule).where(
                AutomationRule.business_id == business_id,
                AutomationRule.rule_key == rule_key,
            )
        )
        if not exists:
            db.add(
                AutomationRule(
                    business_id=business_id,
                    rule_key=rule_key,
                    display_name=display_name,
                    enabled=enabled,
                    config=cfg,
                )
            )


def _seed_catalog_for_store(
    db: Session,
    *,
    business: Business,
    actor_id: str,
    variants_spec: list[dict],
) -> None:
    for item in variants_spec:
        existing_var = db.scalar(
            select(Variant).where(
                Variant.business_id == business.id,
                Variant.sku == item["sku"],
            )
        )
        if existing_var:
            continue
        product = db.scalar(
            select(Product).where(
                Product.business_id == business.id,
                Product.title == item["title"],
            )
        )
        if not product:
            product = Product(
                business_id=business.id,
                title=item["title"],
                category=item.get("category", "T-Shirts"),
                fit=item.get("fit", "Oversized"),
                material=item.get("material", "100% Organic Heavyweight Cotton (260 GSM)"),
                aliases=item.get("aliases", []),
                image_url=item.get("image_url"),
                is_active=True,
            )
            db.add(product)
            db.flush()

        variant = Variant(
            business_id=business.id,
            product_id=product.id,
            sku=item["sku"],
            colour=item["colour"],
            size=item["size"],
            price_minor=item["price_minor"],
            currency=business.currency,
            on_hand_qty=item["on_hand_qty"],
            reserved_qty=0,
            low_stock_threshold=item.get("low_stock_threshold", 2),
            is_active=True,
        )
        db.add(variant)
        db.flush()
        db.add(
            StockMovement(
                business_id=business.id,
                variant_id=variant.id,
                movement_type="seed",
                delta_on_hand=item["on_hand_qty"],
                delta_reserved=0,
                reason="Initial demo catalog seed",
                actor_user_id=actor_id,
            )
        )


def _seed_knowledge_for_store(
    db: Session,
    *,
    business: Business,
    actor_id: str,
    docs: list[dict],
) -> None:
    for d in docs:
        exists = db.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.business_id == business.id,
                KnowledgeDocument.title == d["title"],
            )
        )
        if exists:
            continue
        doc = KnowledgeDocument(
            business_id=business.id,
            title=d["title"],
            doc_type=d["doc_type"],
            version=1,
            effective_date="2026-01-01",
            status="published",
            raw_text="\n\n".join(c["content"] for c in d["chunks"]),
            created_by=actor_id,
        )
        db.add(doc)
        db.flush()
        for idx, ch in enumerate(d["chunks"]):
            db.add(
                KnowledgeChunk(
                    business_id=business.id,
                    document_id=doc.id,
                    source_version=1,
                    section_title=ch["section"],
                    page_number=ch.get("page", 1),
                    chunk_index=idx,
                    content=ch["content"],
                )
            )


def seed_demo_data(creds_output_path: Path | None = None) -> dict:
    """Idempotently seed two strictly isolated international clothing stores (UK & Germany)."""
    settings = get_settings()
    if settings.app_env == "production" and not settings.enable_demo_mode:
        raise RuntimeError("Demo seeding is disabled in production.")

    creds_path = creds_output_path or DEMO_CREDENTIALS_PATH
    passwords = _load_or_generate_demo_passwords(creds_path)

    with admin_session() as db:
        # 1. Users
        _upsert_user(
            db,
            email="operator@commercepilot.demo",
            full_name="Clara Vance (Provider Operator)",
            password=passwords["operator@commercepilot.demo"],
            is_provider_operator=True,
            mfa_enabled=True,
        )
        uk_owner = _upsert_user(
            db,
            email="owner@northgate-uk.demo",
            full_name="Hannah Sterling (UK Owner)",
            password=passwords["owner@northgate-uk.demo"],
            mfa_enabled=True,
        )
        uk_agent = _upsert_user(
            db,
            email="support@northgate-uk.demo",
            full_name="Liam Brooks (UK Support)",
            password=passwords["support@northgate-uk.demo"],
        )
        de_owner = _upsert_user(
            db,
            email="owner@atelier-berlin.demo",
            full_name="Lukas Weber (DE Owner)",
            password=passwords["owner@atelier-berlin.demo"],
            mfa_enabled=True,
        )
        de_agent = _upsert_user(
            db,
            email="support@atelier-berlin.demo",
            full_name="Sophie Muller (DE Support)",
            password=passwords["support@atelier-berlin.demo"],
        )

        # 2. Store A — Northgate Apparel UK (London, GBP, Europe/London)
        uk_store = db.scalar(select(Business).where(Business.slug == "northgate-apparel-uk"))
        if not uk_store:
            uk_store = Business(
                slug="northgate-apparel-uk",
                trading_name="Northgate Apparel UK",
                status="active",
                is_demo=True,
                country_code="UK",
                currency="GBP",
                timezone="Europe/London",
                languages=["en", "de", "fr"],
                support_contact="support@northgate-apparel.co.uk / +44 20 7946 0912",
                escalation_recipient="owner@northgate-uk.demo",
                policy_owner="Hannah Sterling",
                business_hours={"mon_fri": "09:00-18:00 GMT/BST", "sat": "10:00-16:00", "sun": "closed"},
                holiday_exceptions=[{"date": "2026-12-25", "label": "Christmas Day"}],
                delivery_zones={
                    "London": 500,          # £5.00
                    "Manchester": 650,      # £6.50
                    "Birmingham": 650,      # £6.50
                    "Edinburgh": 750,       # £7.50
                    "UK Standard": 600,     # £6.00
                    "New York": 1500,       # £15.00 (International USA)
                    "Sydney": 1800,         # £18.00 (International Australia)
                    "Berlin": 1200,         # £12.00 (EU Cross-border)
                    "Paris": 1200,          # £12.00 (EU Cross-border)
                },
                payment_terms_label="Pay on Delivery / Confirmed Invoice (VAT-inclusive)",
                cod_limit_minor=50000,  # £500.00
                tax_label="VAT-inclusive",
                postcode_label="Postcode",
                required_address_fields=["recipient_name", "street_address", "city", "postal_code"],
                search_aliases={
                    "tee": ["t-shirt", "shirt", "top", "tshirt"],
                    "sweater": ["jumper", "hoodie", "pullover"],
                    "black": ["schwarz", "noir", "charcoal"],
                    "oversized": ["relaxed", "boxy", "loose", "locker", "ample"],
                    "large": ["l", "lg", "gross"],
                },
                ai_paused=False,
                live_enabled=True,
                live_approved_by=uk_owner.id,
                live_approved_at=utcnow(),
                sandbox_test_order_passed=True,
                chat_retention_days=90,
                order_retention_days=2555,
                monthly_cost_cap_minor=20000,
            )
            db.add(uk_store)
            db.flush()

        # 3. Store B — Atelier Nord Berlin (Berlin, EUR, Europe/Berlin)
        de_store = db.scalar(select(Business).where(Business.slug == "atelier-nord-berlin"))
        if not de_store:
            de_store = Business(
                slug="atelier-nord-berlin",
                trading_name="Atelier Nord Berlin",
                status="active",
                is_demo=True,
                country_code="DE",
                currency="EUR",
                timezone="Europe/Berlin",
                languages=["de", "en", "fr"],
                support_contact="hilfe@atelier-nord.de / +49 30 901820",
                escalation_recipient="owner@atelier-berlin.demo",
                policy_owner="Lukas Weber",
                business_hours={"mon_fri": "09:00-18:00 CET/CEST", "sat": "10:00-15:00", "sun": "closed"},
                holiday_exceptions=[{"date": "2026-10-03", "label": "Tag der Deutschen Einheit"}],
                delivery_zones={
                    "Berlin": 490,          # €4.90
                    "Munich": 590,          # €5.90
                    "Hamburg": 590,         # €5.90
                    "Frankfurt": 590,       # €5.90
                    "Germany Standard": 590,
                    "Paris": 990,
                    "Amsterdam": 890,
                    "London": 1290,
                },
                payment_terms_label="Nachnahme / Rechnung bei Lieferung (inkl. MwSt.)",
                cod_limit_minor=50000,  # €500.00
                tax_label="inkl. MwSt.",
                postcode_label="PLZ",
                required_address_fields=["recipient_name", "street_address", "city", "postal_code"],
                search_aliases={
                    "schwarz": ["black", "noir"],
                    "t-shirt": ["shirt", "tee", "oberteil"],
                    "oversized": ["locker", "weit", "boxy"],
                },
                ai_paused=False,
                live_enabled=True,
                live_approved_by=de_owner.id,
                live_approved_at=utcnow(),
                sandbox_test_order_passed=True,
                chat_retention_days=90,
                order_retention_days=3650,
                monthly_cost_cap_minor=20000,
            )
            db.add(de_store)
            db.flush()

        # Memberships
        _upsert_membership(db, business_id=uk_store.id, user_id=uk_owner.id, role="owner")
        _upsert_membership(db, business_id=uk_store.id, user_id=uk_agent.id, role="support_agent")
        _upsert_membership(db, business_id=de_store.id, user_id=de_owner.id, role="owner")
        _upsert_membership(db, business_id=de_store.id, user_id=de_agent.id, role="support_agent")

        # Channels (one simulator + one WhatsApp Cloud mapping per store)
        _upsert_channel(
            db,
            business_id=uk_store.id,
            channel_type="simulator",
            display_phone_number="+44 20 7946 0912 (Simulator)",
            provider_phone_id="sim-uk-northgate-001",
        )
        _upsert_channel(
            db,
            business_id=uk_store.id,
            channel_type="whatsapp_cloud",
            display_phone_number="+44 20 7946 0912",
            provider_phone_id="wa-phone-id-uk-001",
        )
        _upsert_channel(
            db,
            business_id=de_store.id,
            channel_type="simulator",
            display_phone_number="+49 30 901820 (Simulator)",
            provider_phone_id="sim-de-atelier-001",
        )
        _upsert_channel(
            db,
            business_id=de_store.id,
            channel_type="whatsapp_cloud",
            display_phone_number="+49 30 901820",
            provider_phone_id="wa-phone-id-de-001",
        )

        # Automation rules
        _seed_automation_rules(db, uk_store.id)
        _seed_automation_rules(db, de_store.id)

        # Catalog for UK store — EXACT test variants from Master Prompt adapted to GBP!
        # BLK-CLASSIC-L: £35.00 (1 available) -> under £50 budget!
        # BLK-PREMIUM-L: £45.00 (0 available - sold out)
        # BLK-STUDIO-L:  £65.00 (5 available - above £50 budget)
        _seed_catalog_for_store(
            db,
            business=uk_store,
            actor_id=uk_owner.id,
            variants_spec=[
                {
                    "sku": "BLK-CLASSIC-L",
                    "title": "Classic Black Oversized T-Shirt",
                    "category": "T-Shirts",
                    "fit": "Oversized",
                    "material": "100% Organic Cotton (240 GSM)",
                    "colour": "Black",
                    "size": "L",
                    "price_minor": 3500,  # £35.00
                    "on_hand_qty": 1,
                    "low_stock_threshold": 2,
                    "aliases": ["black oversized tee", "classic black shirt", "schwarzes oversized t-shirt", "t-shirt noir oversize"],
                },
                {
                    "sku": "BLK-PREMIUM-L",
                    "title": "Premium Heavyweight Black Oversized T-Shirt",
                    "category": "T-Shirts",
                    "fit": "Oversized",
                    "material": "100% Combed Organic Cotton (290 GSM)",
                    "colour": "Black",
                    "size": "L",
                    "price_minor": 4500,  # £45.00
                    "on_hand_qty": 0,     # Sold out
                    "low_stock_threshold": 2,
                    "aliases": ["premium black oversized tee", "heavyweight black shirt"],
                },
                {
                    "sku": "BLK-STUDIO-L",
                    "title": "Studio Edition Black Oversized T-Shirt",
                    "category": "T-Shirts",
                    "fit": "Oversized",
                    "material": "Japanese Loopback Jersey (310 GSM)",
                    "colour": "Black",
                    "size": "L",
                    "price_minor": 6500,  # £65.00
                    "on_hand_qty": 5,
                    "low_stock_threshold": 2,
                    "aliases": ["studio black oversized shirt", "luxury black tee"],
                },
                {
                    "sku": "BLK-CLASSIC-M",
                    "title": "Classic Black Oversized T-Shirt",
                    "category": "T-Shirts",
                    "fit": "Oversized",
                    "material": "100% Organic Cotton (240 GSM)",
                    "colour": "Black",
                    "size": "M",
                    "price_minor": 3500,
                    "on_hand_qty": 6,
                    "low_stock_threshold": 2,
                    "aliases": ["black oversized tee"],
                },
                {
                    "sku": "WHT-ESSENTIAL-L",
                    "title": "Essential White Boxy T-Shirt",
                    "category": "T-Shirts",
                    "fit": "Oversized",
                    "material": "100% Organic Cotton (240 GSM)",
                    "colour": "White",
                    "size": "L",
                    "price_minor": 3200,
                    "on_hand_qty": 8,
                    "low_stock_threshold": 2,
                    "aliases": ["white tee", "weisses shirt", "t-shirt blanc"],
                },
                {
                    "sku": "NVY-HOODIE-L",
                    "title": "Northgate Relaxed Navy Hoodie",
                    "category": "Hoodies",
                    "fit": "Relaxed",
                    "material": "420 GSM Brushed Fleece",
                    "colour": "Navy",
                    "size": "L",
                    "price_minor": 7800,
                    "on_hand_qty": 4,
                    "low_stock_threshold": 2,
                    "aliases": ["navy jumper", "blue hoodie", "sweatshirt"],
                },
            ],
        )

        # Catalog for DE store — OVERLAPPING SKUs to prove strict multi-tenant isolation!
        _seed_catalog_for_store(
            db,
            business=de_store,
            actor_id=de_owner.id,
            variants_spec=[
                {
                    "sku": "BLK-CLASSIC-L",
                    "title": "Atelier Nord Classic Oversized T-Shirt",
                    "category": "T-Shirts",
                    "fit": "Oversized",
                    "material": "100% Bio-Baumwolle (250 GSM)",
                    "colour": "Black",
                    "size": "L",
                    "price_minor": 3900,  # €39.00
                    "on_hand_qty": 1,
                    "low_stock_threshold": 2,
                    "aliases": ["schwarzes oversized t-shirt", "black oversized tee", "t-shirt noir"],
                },
                {
                    "sku": "BLK-PREMIUM-L",
                    "title": "Atelier Nord Premium Oversized T-Shirt",
                    "category": "T-Shirts",
                    "fit": "Oversized",
                    "material": "100% Bio-Baumwolle (300 GSM)",
                    "colour": "Black",
                    "size": "L",
                    "price_minor": 4900,  # €49.00
                    "on_hand_qty": 0,
                    "low_stock_threshold": 2,
                    "aliases": ["premium schwarzes shirt"],
                },
                {
                    "sku": "BLK-STUDIO-L",
                    "title": "Atelier Nord Studio Oversized T-Shirt",
                    "category": "T-Shirts",
                    "fit": "Oversized",
                    "material": "Schwere Jersey-Baumwolle (320 GSM)",
                    "colour": "Black",
                    "size": "L",
                    "price_minor": 6900,  # €69.00
                    "on_hand_qty": 4,
                    "low_stock_threshold": 2,
                    "aliases": ["studio schwarzes shirt"],
                },
            ],
        )

        # Sample Policies & Size Guides (UK store)
        _seed_knowledge_for_store(
            db,
            business=uk_store,
            actor_id=uk_owner.id,
            docs=[
                {
                    "title": "Northgate UK Returns, Exchanges & Delivery Policy",
                    "doc_type": "faq",
                    "chunks": [
                        {
                            "section": "Returns and Exchanges",
                            "page": 1,
                            "content": (
                                "Unworn items with original tags may be returned or exchanged within 30 days "
                                "of delivery under UK Consumer Contracts Regulations. Return requests are "
                                "reviewed by our support team before any exchange or refund is issued."
                            ),
                        },
                        {
                            "section": "Shipping Times and Delivery Zones",
                            "page": 1,
                            "content": (
                                "London orders arrive in 1-2 working days via Royal Mail Tracked 24 or DPD. "
                                "Other UK cities arrive in 2-3 working days. EU, USA, and Australia tracked "
                                "international delivery takes 4-7 working days. Delivery fees depend on the destination zone."
                            ),
                        },
                        {
                            "section": "Care Instructions",
                            "page": 2,
                            "content": (
                                "Machine wash cold at 30C inside out. Do not tumble dry. Reshape while damp "
                                "to preserve the heavyweight oversized drape."
                            ),
                        },
                    ],
                },
                {
                    "title": "Northgate Apparel Size Guide (UK / US / EU / AU)",
                    "doc_type": "size_guide",
                    "chunks": [
                        {
                            "section": "Oversized T-Shirt Measurements",
                            "page": 1,
                            "content": (
                                "Oversized fit runs relaxed through the shoulders and chest. "
                                "Size M: chest 116 cm (45.5 in), length 73 cm. "
                                "Size L: chest 122 cm (48 in), length 76 cm. "
                                "Size XL: chest 128 cm (50.5 in), length 78 cm. "
                                "For a closer fit, take one size down."
                            ),
                        }
                    ],
                },
            ],
        )

        # Sample Policies (DE store)
        _seed_knowledge_for_store(
            db,
            business=de_store,
            actor_id=de_owner.id,
            docs=[
                {
                    "title": "Atelier Nord Versand- und Widerrufsbelehrung (DE/EU)",
                    "doc_type": "faq",
                    "chunks": [
                        {
                            "section": "Widerruf und Rückgabe",
                            "page": 1,
                            "content": (
                                "Kunden in Deutschland und der EU haben ein 14-tägiges gesetzliches Widerrufsrecht. "
                                "Ungetragene Artikel mit Etikett können über unser Support-Team zur Prüfung angemeldet werden."
                            ),
                        },
                        {
                            "section": "Lieferzeiten",
                            "page": 1,
                            "content": (
                                "Versand innerhalb Deutschlands dauert 1-3 Werktage per DHL GoGreen. "
                                "EU-Auslandslieferungen dauern 3-5 Werktage."
                            ),
                        },
                    ],
                }
            ],
        )

        # Overlapping fictional shopper in BOTH stores (+447700900101) to prove tenant isolation
        for store in (uk_store, de_store):
            existing_cust = db.scalar(
                select(Customer).where(
                    Customer.business_id == store.id,
                    Customer.channel_identity == "+447700900101",
                )
            )
            if not existing_cust:
                cust = Customer(
                    business_id=store.id,
                    channel_identity="+447700900101",
                    display_name="Oliver Bennett",
                    preferred_language="en" if store.country_code == "UK" else "de",
                    is_simulator=True,
                )
                db.add(cust)
                db.flush()
                db.add(
                    ConsentEvent(
                        business_id=store.id,
                        customer_id=cust.id,
                        consent_type="order_updates",
                        granted=True,
                        source="whatsapp_inbound",
                        purpose="Order receipt and shipment notifications",
                    )
                )

        db.commit()

        summary = {
            "generated_at": utcnow().isoformat(),
            "note": "Demo-only local credentials. Never use in production and never commit to git.",
            "stores": [
                {
                    "id": uk_store.id,
                    "slug": uk_store.slug,
                    "trading_name": uk_store.trading_name,
                    "currency": uk_store.currency,
                    "timezone": uk_store.timezone,
                },
                {
                    "id": de_store.id,
                    "slug": de_store.slug,
                    "trading_name": de_store.trading_name,
                    "currency": de_store.currency,
                    "timezone": de_store.timezone,
                },
            ],
            "accounts": [
                {
                    "email": "owner@northgate-uk.demo",
                    "password": passwords["owner@northgate-uk.demo"],
                    "role": "owner",
                    "store": "Northgate Apparel UK (GBP / London)",
                },
                {
                    "email": "support@northgate-uk.demo",
                    "password": passwords["support@northgate-uk.demo"],
                    "role": "support_agent",
                    "store": "Northgate Apparel UK (GBP / London)",
                },
                {
                    "email": "owner@atelier-berlin.demo",
                    "password": passwords["owner@atelier-berlin.demo"],
                    "role": "owner",
                    "store": "Atelier Nord Berlin (EUR / Berlin)",
                },
                {
                    "email": "support@atelier-berlin.demo",
                    "password": passwords["support@atelier-berlin.demo"],
                    "role": "support_agent",
                    "store": "Atelier Nord Berlin (EUR / Berlin)",
                },
                {
                    "email": "operator@commercepilot.demo",
                    "password": passwords["operator@commercepilot.demo"],
                    "role": "provider_operator",
                    "store": "Platform Operator",
                },
            ],
        }
        creds_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary


if __name__ == "__main__":
    result = seed_demo_data()
    print(f"Seeded {len(result['stores'])} demo stores. Credentials written to {DEMO_CREDENTIALS_PATH.resolve()}")
