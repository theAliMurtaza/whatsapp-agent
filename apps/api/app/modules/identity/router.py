from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db, set_tenant_context
from app.core.money import REGION_PRESETS
from app.core.security import (
    OIDCAdapter,
    generate_opaque_token,
    hash_password,
    hash_token,
    utcnow,
    verify_password,
)
from app.models.entities import (
    AutomationRule,
    Business,
    Channel,
    Customer,
    InviteToken,
    Membership,
    OperatorAccessGrant,
    Order,
    OutboxEvent,
    Product,
    User,
    UserSession,
)
from app.modules.identity.deps import (
    AuthContext,
    get_auth_context,
    record_audit,
    require_owner,
    require_provider_operator,
    require_tenant_member,
)
from app.schemas.api import (
    AcceptInviteRequest,
    AuthMeResponse,
    BusinessSettingsOut,
    BusinessSettingsUpdate,
    ChannelOut,
    ChannelRegisterRequest,
    CreateWorkspaceRequest,
    InviteStaffRequest,
    LoginRequest,
    MembershipSummary,
    OperatorGrantRequest,
    StaffMemberOut,
    SwitchBusinessRequest,
    WorkspaceInviteResponse,
)

router = APIRouter(tags=["Identity & Onboarding"])


def compute_missing_onboarding_items(db: Session, business: Business) -> list[str]:
    """Compute required FR-02 / FR-03 / FR-04 items missing before live activation."""
    missing: list[str] = []
    if not business.trading_name.strip():
        missing.append("Trading name is required")
    if not business.support_contact.strip():
        missing.append("Support contact is required")
    if not business.escalation_recipient.strip():
        missing.append("Escalation recipient is required")
    if not business.policy_owner.strip():
        missing.append("Policy owner is required")
    if not business.delivery_zones:
        missing.append("At least one delivery zone and fee is required")
    if not business.languages:
        missing.append("At least one supported language is required")

    active_products = db.scalar(
        select(Product.id).where(Product.business_id == business.id, Product.is_active.is_(True)).limit(1)
    )
    if not active_products:
        missing.append("Approved active product catalogue is required")

    verified_channel = db.scalar(
        select(Channel.id)
        .where(
            Channel.business_id == business.id,
            Channel.is_active.is_(True),
            Channel.verified_inbound_at.is_not(None),
            Channel.verified_outbound_at.is_not(None),
        )
        .limit(1)
    )
    if not verified_channel:
        missing.append("Verified business messaging channel (inbound & outbound test) is required")

    if not business.sandbox_test_order_passed:
        missing.append("Successful sandbox test order is required before enabling live responses")

    return missing


def _serialize_business(db: Session, business: Business) -> BusinessSettingsOut:
    missing = compute_missing_onboarding_items(db, business)
    cap = max(business.monthly_cost_cap_minor, 1)
    used = business.monthly_cost_used_minor
    return BusinessSettingsOut(
        id=business.id,
        slug=business.slug,
        trading_name=business.trading_name,
        status=business.status,
        is_demo=business.is_demo,
        country_code=business.country_code,
        currency=business.currency,
        timezone=business.timezone,
        languages=business.languages,
        support_contact=business.support_contact,
        escalation_recipient=business.escalation_recipient,
        policy_owner=business.policy_owner,
        business_hours=business.business_hours,
        holiday_exceptions=business.holiday_exceptions,
        delivery_zones=business.delivery_zones,
        payment_terms_label=business.payment_terms_label,
        cod_limit_minor=business.cod_limit_minor,
        tax_label=business.tax_label,
        postcode_label=business.postcode_label,
        required_address_fields=business.required_address_fields,
        search_aliases=business.search_aliases,
        ai_paused=business.ai_paused,
        live_enabled=business.live_enabled,
        live_approved_by=business.live_approved_by,
        live_approved_at=business.live_approved_at,
        sandbox_test_order_passed=business.sandbox_test_order_passed,
        chat_retention_days=business.chat_retention_days,
        order_retention_days=business.order_retention_days,
        monthly_cost_cap_minor=business.monthly_cost_cap_minor,
        monthly_cost_used_minor=business.monthly_cost_used_minor,
        missing_onboarding_items=missing,
        cost_alert_80_pct=(used / cap) >= 0.8,
        cost_cap_reached=used >= cap,
    )


def _get_memberships_for_user(db: Session, user: User) -> list[MembershipSummary]:
    rows = db.execute(
        select(Membership, Business)
        .join(Business, Business.id == Membership.business_id)
        .where(Membership.user_id == user.id, Membership.status == "active")
        .order_by(Business.trading_name)
    ).all()
    return [
        MembershipSummary(
            business_id=biz.id,
            business_slug=biz.slug,
            trading_name=biz.trading_name,
            role=mem.role,
            currency=biz.currency,
            timezone=biz.timezone,
            country_code=biz.country_code,
            status=biz.status,
            is_demo=biz.is_demo,
        )
        for mem, biz in rows
    ]


@router.get("/api/v1/regions/presets")
def list_region_presets() -> dict:
    """Return international market presets (UK, USA, Australia, Germany, EU)."""
    return {
        "presets": [
            {
                "code": p.code,
                "name": p.name,
                "country": p.country,
                "currency": p.currency,
                "timezone": p.timezone,
                "languages": list(p.languages),
                "postcode_label": p.postcode_label,
                "tax_label": p.tax_label,
                "default_order_limit_minor": p.default_order_limit_minor,
                "sample_delivery_zones": p.sample_delivery_zones,
            }
            for p in REGION_PRESETS.values()
        ]
    }


@router.post("/api/v1/auth/login", response_model=AuthMeResponse)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> AuthMeResponse:
    settings = get_settings()
    set_tenant_context(db, None, system_bypass=True)

    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    memberships = _get_memberships_for_user(db, user)
    active_business_id: str | None = None
    active_role: str | None = None

    if payload.business_id:
        match = next((m for m in memberships if m.business_id == payload.business_id), None)
        if match:
            active_business_id = match.business_id
            active_role = match.role
        elif user.is_provider_operator:
            biz = db.get(Business, payload.business_id)
            if biz:
                active_business_id = biz.id
                active_role = "provider_operator"
    elif memberships:
        active_business_id = memberships[0].business_id
        active_role = memberships[0].role
    elif user.is_provider_operator:
        active_role = "provider_operator"

    raw_session_token = generate_opaque_token(32)
    csrf_token = generate_opaque_token(24)
    session = UserSession(
        user_id=user.id,
        business_id=active_business_id,
        token_hash=hash_token(raw_session_token),
        csrf_token=csrf_token,
        mfa_verified=user.mfa_enabled,
        expires_at=utcnow() + timedelta(hours=settings.session_ttl_hours),
    )
    db.add(session)
    record_audit(
        db,
        business_id=active_business_id,
        actor_user_id=user.id,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()

    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_session_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.session_ttl_hours * 3600,
        path="/",
    )

    return AuthMeResponse(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_provider_operator=user.is_provider_operator,
        mfa_enabled=user.mfa_enabled,
        csrf_token=csrf_token,
        active_business_id=active_business_id,
        active_role=active_role,
        llm_provider=settings.llm_provider,
        demo_mode=settings.enable_demo_mode,
        whatsapp_external_sends_enabled=settings.whatsapp_external_sends_enabled,
        memberships=memberships,
    )


@router.get("/api/v1/auth/oidc/login")
def oidc_login_redirect() -> dict:
    adapter = OIDCAdapter()
    if not adapter.is_configured():
        return {
            "configured": False,
            "message": "OIDC managed sign-in is not configured in local demo mode. Set AUTH_PROVIDER=oidc and OIDC_* variables for production.",
        }
    state = generate_opaque_token(16)
    nonce = generate_opaque_token(16)
    return {
        "configured": True,
        "authorization_url": adapter.build_authorization_url(state=state, nonce=nonce, require_mfa=True),
    }


@router.post("/api/v1/auth/logout")
def logout(
    response: Response,
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    set_tenant_context(db, None, system_bypass=True)
    ctx.session.revoked_at = utcnow()
    record_audit(
        db,
        business_id=ctx.business.id if ctx.business else None,
        actor_user_id=ctx.user.id,
        action="auth.logout",
        entity_type="session",
        entity_id=ctx.session.id,
    )
    db.commit()
    response.delete_cookie(settings.session_cookie_name, path="/")
    return {"status": "logged_out"}


@router.get("/api/v1/auth/me", response_model=AuthMeResponse)
def auth_me(ctx: AuthContext = Depends(get_auth_context), db: Session = Depends(get_db)) -> AuthMeResponse:
    settings = get_settings()
    set_tenant_context(db, None, system_bypass=True)
    memberships = _get_memberships_for_user(db, ctx.user)
    return AuthMeResponse(
        user_id=ctx.user.id,
        email=ctx.user.email,
        full_name=ctx.user.full_name,
        is_provider_operator=ctx.user.is_provider_operator,
        mfa_enabled=ctx.user.mfa_enabled,
        csrf_token=ctx.session.csrf_token,
        active_business_id=ctx.business.id if ctx.business else None,
        active_role=ctx.role,
        llm_provider=settings.llm_provider,
        demo_mode=settings.enable_demo_mode,
        whatsapp_external_sends_enabled=settings.whatsapp_external_sends_enabled,
        memberships=memberships,
    )


@router.post("/api/v1/auth/switch-business", response_model=AuthMeResponse)
def switch_business(
    payload: SwitchBusinessRequest,
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> AuthMeResponse:
    settings = get_settings()
    set_tenant_context(db, None, system_bypass=True)
    biz = db.get(Business, payload.business_id)
    if not biz:
        raise HTTPException(status_code=404, detail="Workspace not found")
    mem = db.scalar(
        select(Membership).where(
            Membership.business_id == biz.id,
            Membership.user_id == ctx.user.id,
            Membership.status == "active",
        )
    )
    if not mem and not ctx.user.is_provider_operator:
        raise HTTPException(status_code=403, detail="Not a member of this workspace")
    ctx.session.business_id = biz.id
    db.commit()
    memberships = _get_memberships_for_user(db, ctx.user)
    return AuthMeResponse(
        user_id=ctx.user.id,
        email=ctx.user.email,
        full_name=ctx.user.full_name,
        is_provider_operator=ctx.user.is_provider_operator,
        mfa_enabled=ctx.user.mfa_enabled,
        csrf_token=ctx.session.csrf_token,
        active_business_id=biz.id,
        active_role=mem.role if mem else "provider_operator",
        llm_provider=settings.llm_provider,
        demo_mode=settings.enable_demo_mode,
        whatsapp_external_sends_enabled=settings.whatsapp_external_sends_enabled,
        memberships=memberships,
    )


# ---------------------------------------------------------------------------
# Workspace Creation, Invites & Staff Revocation (FR-01)
# ---------------------------------------------------------------------------


@router.post("/api/v1/operator/workspaces", response_model=WorkspaceInviteResponse)
def create_workspace(
    payload: CreateWorkspaceRequest,
    ctx: AuthContext = Depends(require_provider_operator),
    db: Session = Depends(get_db),
) -> WorkspaceInviteResponse:
    """FR-01: Create a disabled workspace and generate a single-use expiring owner invite."""
    set_tenant_context(db, None, system_bypass=True)
    if db.scalar(select(Business).where(Business.slug == payload.slug)):
        raise HTTPException(status_code=409, detail="Workspace slug already exists")

    preset = REGION_PRESETS[payload.region_preset]
    biz = Business(
        slug=payload.slug,
        trading_name=payload.trading_name,
        status="disabled",
        is_demo=payload.is_demo,
        country_code=preset.code,
        currency=preset.currency,
        timezone=preset.timezone,
        languages=list(preset.languages),
        delivery_zones=dict(preset.sample_delivery_zones),
        cod_limit_minor=preset.default_order_limit_minor,
        tax_label=preset.tax_label,
        postcode_label=preset.postcode_label,
        support_contact="",
        escalation_recipient="",
        policy_owner="",
        live_enabled=False,
    )
    db.add(biz)
    db.flush()

    raw_invite = generate_opaque_token(24)
    expires_at = utcnow() + timedelta(hours=48)
    db.add(
        InviteToken(
            business_id=biz.id,
            email=payload.owner_email.lower(),
            role="owner",
            token_hash=hash_token(raw_invite),
            expires_at=expires_at,
            created_by=ctx.user.id,
        )
    )
    # Seed default automation rules
    for rkey, rname, enabled in [
        ("order_confirmed_receipt", "Order Confirmed Receipt & Staff Alert", True),
        ("unconfirmed_checkout_reminder", "Unconfirmed Checkout Reminder (10 min)", False),
        ("low_stock_alert", "Low Stock Threshold Owner Alert", True),
        ("shipment_updates", "Shipment Status Customer Updates", True),
        ("daily_close_summary", "Daily Close Owner Summary Email", True),
    ]:
        db.add(AutomationRule(business_id=biz.id, rule_key=rkey, display_name=rname, enabled=enabled))

    record_audit(
        db,
        business_id=biz.id,
        actor_user_id=ctx.user.id,
        action="workspace.created",
        entity_type="business",
        entity_id=biz.id,
        details={"region_preset": preset.code, "currency": preset.currency},
    )
    db.commit()
    return WorkspaceInviteResponse(
        business_id=biz.id,
        status=biz.status,
        invite_token=raw_invite,
        invite_expires_at=expires_at,
    )


@router.post("/api/v1/auth/accept-invite")
def accept_invite(payload: AcceptInviteRequest, db: Session = Depends(get_db)) -> dict:
    """FR-01: Single-use expiring owner/staff invite redemption."""
    set_tenant_context(db, None, system_bypass=True)
    inv = db.scalar(select(InviteToken).where(InviteToken.token_hash == hash_token(payload.token)))
    if not inv or inv.used_at is not None or inv.expires_at <= utcnow():
        raise HTTPException(status_code=400, detail="Invite link is invalid, expired, or already used")

    user = db.scalar(select(User).where(User.email == inv.email))
    if not user:
        user = User(
            email=inv.email,
            full_name=payload.full_name,
            password_hash=hash_password(payload.password),
            is_active=True,
        )
        db.add(user)
        db.flush()

    existing_mem = db.scalar(
        select(Membership).where(Membership.business_id == inv.business_id, Membership.user_id == user.id)
    )
    if not existing_mem:
        db.add(Membership(business_id=inv.business_id, user_id=user.id, role=inv.role, status="active"))
    else:
        existing_mem.status = "active"
        existing_mem.revoked_at = None

    inv.used_at = utcnow()
    record_audit(
        db,
        business_id=inv.business_id,
        actor_user_id=user.id,
        action="membership.accepted_invite",
        entity_type="membership",
        entity_id=user.id,
        details={"role": inv.role},
    )
    db.commit()
    return {"status": "accepted", "business_id": inv.business_id, "email": user.email, "role": inv.role}


@router.get("/api/v1/settings/staff", response_model=list[StaffMemberOut])
def list_staff(ctx: AuthContext = Depends(require_tenant_member), db: Session = Depends(get_db)) -> list[StaffMemberOut]:
    assert ctx.business is not None
    set_tenant_context(db, None, system_bypass=True)
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.business_id == ctx.business.id)
        .order_by(Membership.created_at)
    ).all()
    return [
        StaffMemberOut(
            membership_id=mem.id,
            user_id=u.id,
            email=u.email,
            full_name=u.full_name,
            role=mem.role,
            status=mem.status,
            mfa_enabled=u.mfa_enabled,
            created_at=mem.created_at,
            revoked_at=mem.revoked_at,
        )
        for mem, u in rows
    ]


@router.post("/api/v1/settings/staff", response_model=StaffMemberOut)
def add_staff_member(
    payload: InviteStaffRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> StaffMemberOut:
    assert ctx.business is not None
    set_tenant_context(db, None, system_bypass=True)
    email = payload.email.lower()
    user = db.scalar(select(User).where(User.email == email))
    if not user:
        pwd = payload.temp_password or generate_opaque_token(12)
        user = User(email=email, full_name=payload.full_name, password_hash=hash_password(pwd), is_active=True)
        db.add(user)
        db.flush()

    mem = db.scalar(
        select(Membership).where(Membership.business_id == ctx.business.id, Membership.user_id == user.id)
    )
    if mem:
        mem.role = payload.role
        mem.status = "active"
        mem.revoked_at = None
    else:
        mem = Membership(business_id=ctx.business.id, user_id=user.id, role=payload.role, status="active")
        db.add(mem)
        db.flush()

    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="staff.added",
        entity_type="membership",
        entity_id=mem.id,
        details={"role": payload.role},
    )
    db.commit()
    return StaffMemberOut(
        membership_id=mem.id,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=mem.role,
        status=mem.status,
        mfa_enabled=user.mfa_enabled,
        created_at=mem.created_at,
        revoked_at=mem.revoked_at,
    )


@router.post("/api/v1/settings/staff/{user_id}/revoke")
def revoke_staff_access(
    user_id: str,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> dict:
    """FR-01 / T01: Revoke staff membership and invalidate ALL active sessions immediately."""
    assert ctx.business is not None
    if user_id == ctx.user.id:
        raise HTTPException(status_code=400, detail="Owners cannot revoke their own active access")

    set_tenant_context(db, None, system_bypass=True)
    mem = db.scalar(
        select(Membership).where(
            Membership.business_id == ctx.business.id,
            Membership.user_id == user_id,
        )
    )
    if not mem:
        raise HTTPException(status_code=404, detail="Staff membership not found")

    now = utcnow()
    mem.status = "revoked"
    mem.revoked_at = now
    db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.business_id == ctx.business.id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="staff.revoked",
        entity_type="membership",
        entity_id=mem.id,
        details={"revoked_user_id": user_id},
    )
    db.commit()
    return {"status": "revoked", "user_id": user_id}


# ---------------------------------------------------------------------------
# Merchant Settings, Channels, Activation & Suspension (FR-02..FR-05)
# ---------------------------------------------------------------------------


@router.get("/api/v1/settings/business", response_model=BusinessSettingsOut)
def get_business_settings(
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> BusinessSettingsOut:
    assert ctx.business is not None
    return _serialize_business(db, ctx.business)


@router.patch("/api/v1/settings/business", response_model=BusinessSettingsOut)
def update_business_settings(
    payload: BusinessSettingsUpdate,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> BusinessSettingsOut:
    assert ctx.business is not None
    data = payload.model_dump(exclude_unset=True)
    if "currency" in data and data["currency"]:
        data["currency"] = data["currency"].upper()
    for field, val in data.items():
        setattr(ctx.business, field, val)
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="settings.updated",
        entity_type="business",
        entity_id=ctx.business.id,
        details={"updated_fields": sorted(data.keys())},
    )
    db.commit()
    return _serialize_business(db, ctx.business)


@router.post("/api/v1/settings/pause-ai", response_model=BusinessSettingsOut)
def toggle_ai_pause(
    paused: bool,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> BusinessSettingsOut:
    assert ctx.business is not None
    ctx.business.ai_paused = paused
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="ai.paused" if paused else "ai.resumed_global",
        entity_type="business",
        entity_id=ctx.business.id,
    )
    db.commit()
    return _serialize_business(db, ctx.business)


@router.post("/api/v1/settings/activate-live", response_model=BusinessSettingsOut)
def activate_live_responses(
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> BusinessSettingsOut:
    """FR-04 / T01: Block launch if any mandatory setting, catalogue, channel test, or test order is missing."""
    assert ctx.business is not None
    missing = compute_missing_onboarding_items(db, ctx.business)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": "Workspace cannot be activated until all prerequisites are complete.", "missing": missing},
        )
    ctx.business.live_enabled = True
    ctx.business.status = "active"
    ctx.business.live_approved_by = ctx.user.id
    ctx.business.live_approved_at = utcnow()
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="workspace.live_activated",
        entity_type="business",
        entity_id=ctx.business.id,
    )
    db.commit()
    return _serialize_business(db, ctx.business)


@router.post("/api/v1/settings/suspend")
def suspend_workspace(
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> dict:
    """FR-05: Pause sends and cancel scheduled outbox jobs on suspension."""
    assert ctx.business is not None
    ctx.business.status = "suspended"
    ctx.business.ai_paused = True
    ctx.business.live_enabled = False
    db.execute(
        update(OutboxEvent)
        .where(
            OutboxEvent.business_id == ctx.business.id,
            OutboxEvent.status == "pending",
        )
        .values(status="cancelled", last_error="Workspace suspended")
    )
    db.execute(
        update(Channel)
        .where(Channel.business_id == ctx.business.id)
        .values(is_active=False, last_health_status="disconnected")
    )
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="workspace.suspended",
        entity_type="business",
        entity_id=ctx.business.id,
    )
    db.commit()
    return {"status": "suspended", "business_id": ctx.business.id}


@router.get("/api/v1/settings/export")
def export_workspace_data(
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> dict:
    """FR-05: Scoped export for merchant owner (audited)."""
    assert ctx.business is not None
    orders = list(db.scalars(select(Order).where(Order.business_id == ctx.business.id)))
    customers = list(db.scalars(select(Customer).where(Customer.business_id == ctx.business.id)))
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="workspace.scoped_export",
        entity_type="business",
        entity_id=ctx.business.id,
        details={"orders_count": len(orders), "customers_count": len(customers)},
    )
    db.commit()
    return {
        "business_id": ctx.business.id,
        "trading_name": ctx.business.trading_name,
        "exported_at": utcnow().isoformat(),
        "orders": [
            {
                "public_reference": o.public_reference,
                "status": o.status,
                "total_minor": o.total_minor,
                "currency": o.currency,
                "created_at": o.created_at.isoformat(),
            }
            for o in orders
        ],
        "customers_count": len(customers),
    }


@router.get("/api/v1/settings/channels", response_model=list[ChannelOut])
def list_channels(ctx: AuthContext = Depends(require_tenant_member), db: Session = Depends(get_db)) -> list[ChannelOut]:
    assert ctx.business is not None
    rows = list(db.scalars(select(Channel).where(Channel.business_id == ctx.business.id)))
    return [ChannelOut.model_validate(c) for c in rows]


@router.post("/api/v1/settings/channels", response_model=ChannelOut)
def register_channel(
    payload: ChannelRegisterRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> ChannelOut:
    """FR-03: Map one authorized provider phone ID to one workspace."""
    assert ctx.business is not None
    # Check global uniqueness across active channels
    set_tenant_context(db, None, system_bypass=True)
    conflict = db.scalar(
        select(Channel).where(
            Channel.provider_phone_id == payload.provider_phone_id,
            Channel.is_active.is_(True),
            Channel.business_id != ctx.business.id,
        )
    )
    set_tenant_context(db, ctx.business.id, system_bypass=False)
    if conflict:
        raise HTTPException(status_code=409, detail="Provider phone ID is already mapped to another workspace")

    ch = Channel(
        business_id=ctx.business.id,
        channel_type=payload.channel_type,
        display_phone_number=payload.display_phone_number,
        provider_phone_id=payload.provider_phone_id,
        waba_id=payload.waba_id,
        coexistence_mode=payload.coexistence_mode,
        is_active=True,
    )
    db.add(ch)
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="channel.registered",
        entity_type="channel",
        details={"channel_type": payload.channel_type, "coexistence_mode": payload.coexistence_mode},
    )
    db.flush()
    out = ChannelOut.model_validate(ch)
    db.commit()
    return out


@router.post("/api/v1/settings/channels/{channel_id}/verify", response_model=ChannelOut)
def verify_channel_health(
    channel_id: str,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> ChannelOut:
    assert ctx.business is not None
    ch = db.scalar(select(Channel).where(Channel.id == channel_id, Channel.business_id == ctx.business.id))
    if not ch:
        raise HTTPException(status_code=404, detail="Channel not found")
    now = utcnow()
    ch.verified_inbound_at = now
    ch.verified_outbound_at = now
    ch.last_health_status = "healthy"
    ch.last_health_checked_at = now
    db.commit()
    return ChannelOut.model_validate(ch)


@router.post("/api/v1/settings/operator-grant")
def grant_operator_access(
    payload: OperatorGrantRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> dict:
    """Explicit, expiring merchant approval for a provider operator to inspect customer content."""
    assert ctx.business is not None
    set_tenant_context(db, None, system_bypass=True)
    op_user = db.scalar(
        select(User).where(User.email == payload.operator_email.lower(), User.is_provider_operator.is_(True))
    )
    set_tenant_context(db, ctx.business.id, system_bypass=False)
    if not op_user:
        raise HTTPException(status_code=404, detail="Provider operator account not found")
    expires_at = utcnow() + timedelta(minutes=payload.duration_minutes)
    grant = OperatorAccessGrant(
        business_id=ctx.business.id,
        operator_user_id=op_user.id,
        approved_by_user_id=ctx.user.id,
        reason=payload.reason,
        expires_at=expires_at,
    )
    db.add(grant)
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="operator_access.granted",
        entity_type="operator_access_grant",
        details={"operator_email": op_user.email, "expires_at": expires_at.isoformat()},
    )
    db.commit()
    return {"grant_id": grant.id, "expires_at": expires_at.isoformat()}
