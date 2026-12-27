from __future__ import annotations

from dataclasses import dataclass

from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db, set_tenant_context
from app.core.security import hash_token, utcnow
from app.models.entities import (
    AuditEvent,
    Business,
    Membership,
    OperatorAccessGrant,
    User,
    UserSession,
)


@dataclass
class AuthContext:
    user: User
    session: UserSession
    business: Business | None
    role: str | None  # owner | support_agent | provider_operator


def record_audit(
    db: Session,
    *,
    business_id: str | None,
    actor_user_id: str | None,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    details: dict | None = None,
) -> None:
    db.add(
        AuditEvent(
            business_id=business_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
        )
    )


def get_auth_context(
    request: Request,
    db: Session = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias="cp_session"),
    authorization: str | None = Header(default=None),
    x_csrf_token: str | None = Header(default=None),
) -> AuthContext:
    settings = get_settings()
    raw_token = session_cookie
    if not raw_token and authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization.split(" ", 1)[1].strip()

    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    # System bypass briefly to validate session + membership before scoping RLS
    set_tenant_context(db, None, system_bypass=True)
    token_hash = hash_token(raw_token)
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash))
    now = utcnow()
    if not sess or sess.revoked_at is not None or sess.expires_at <= now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or revoked")

    user = db.get(User, sess.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account inactive")

    # CSRF check for cookie-based mutating requests
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and session_cookie
        and not authorization
        and settings.app_env != "test"
    ):
        if not x_csrf_token or x_csrf_token != sess.csrf_token:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid or missing CSRF token")

    business: Business | None = None
    role: str | None = None

    if sess.business_id:
        business = db.get(Business, sess.business_id)
        if business:
            mem = db.scalar(
                select(Membership).where(
                    Membership.business_id == business.id,
                    Membership.user_id == user.id,
                    Membership.status == "active",
                )
            )
            if mem:
                role = mem.role
            elif user.is_provider_operator:
                role = "provider_operator"
            else:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Membership revoked or unauthorized for this workspace",
                )
    elif user.is_provider_operator:
        role = "provider_operator"

    # Enforce PostgreSQL Row Level Security for the verified active tenant!
    if business is not None:
        set_tenant_context(db, business.id, system_bypass=False)
    else:
        set_tenant_context(db, None, system_bypass=False)

    return AuthContext(user=user, session=sess, business=business, role=role)


def require_tenant_member(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
    if not ctx.business or ctx.role not in {"owner", "support_agent", "provider_operator"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Active merchant workspace required")
    return ctx


def require_owner(ctx: AuthContext = Depends(require_tenant_member)) -> AuthContext:
    if ctx.role != "owner":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Merchant owner role required")
    return ctx


def require_provider_operator(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
    if not ctx.user.is_provider_operator:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Provider operator role required")
    return ctx


def require_customer_content_access(
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> AuthContext:
    """Enforce that provider operators need explicit, non-expired merchant approval to read customer content."""
    if ctx.role in {"owner", "support_agent"}:
        return ctx
    assert ctx.business is not None
    grant = db.scalar(
        select(OperatorAccessGrant).where(
            OperatorAccessGrant.business_id == ctx.business.id,
            OperatorAccessGrant.operator_user_id == ctx.user.id,
            OperatorAccessGrant.revoked_at.is_(None),
            OperatorAccessGrant.expires_at > utcnow(),
        )
    )
    if not grant:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Provider operator access to customer content requires explicit, unexpired merchant approval.",
        )
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="operator_content_access",
        entity_type="operator_access_grant",
        entity_id=grant.id,
        details={"reason": grant.reason},
    )
    return ctx
