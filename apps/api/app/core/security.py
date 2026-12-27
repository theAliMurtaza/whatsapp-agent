from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from app.core.config import get_settings

PBKDF2_ITERATIONS = 310_000


def hash_password(password: str) -> str:
    """Hash password with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iter_str, salt_hex, dk_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def generate_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_confirmation_token(
    *,
    business_id: str,
    channel_id: str,
    customer_id: str,
    quote_id: str,
    quote_version: int,
    expires_at: datetime,
) -> str:
    """Create a short-lived, opaque HMAC-signed confirmation token bound to channel, tenant, shopper & quote version."""
    settings = get_settings()
    payload = {
        "b": business_id,
        "ch": channel_id,
        "cu": customer_id,
        "q": quote_id,
        "v": quote_version,
        "exp": int(expires_at.timestamp()),
        "n": secrets.token_hex(8),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(
        settings.confirmation_token_secret.encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"cpq_{b64}.{sig}"


def verify_confirmation_token(
    token: str,
    *,
    expected_business_id: str,
    expected_channel_id: str,
    expected_customer_id: str,
    expected_quote_id: str,
    expected_quote_version: int,
) -> tuple[bool, str]:
    """Verify opaque confirmation token signature, binding, and expiry."""
    settings = get_settings()
    if not token or not token.startswith("cpq_") or "." not in token:
        return False, "malformed_token"
    try:
        body, sig = token[4:].split(".", 1)
        expected_sig = hmac.new(
            settings.confirmation_token_secret.encode("utf-8"),
            body.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return False, "invalid_signature"
        padding = "=" * (-len(body) % 4)
        payload: dict[str, Any] = json.loads(base64.urlsafe_b64decode(body + padding))
    except Exception:
        return False, "invalid_encoding"

    now_ts = int(datetime.now(UTC).timestamp())
    if int(payload.get("exp", 0)) < now_ts:
        return False, "token_expired"
    if payload.get("b") != expected_business_id:
        return False, "business_mismatch"
    if payload.get("ch") != expected_channel_id:
        return False, "channel_mismatch"
    if payload.get("cu") != expected_customer_id:
        return False, "customer_mismatch"
    if payload.get("q") != expected_quote_id:
        return False, "quote_mismatch"
    if int(payload.get("v", -1)) != expected_quote_version:
        return False, "version_mismatch"
    return True, "ok"


class OIDCAdapter:
    """Production managed sign-in adapter (OIDC with owner MFA policy enforcement)."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def is_configured(self) -> bool:
        return bool(
            self.settings.oidc_issuer_url
            and self.settings.oidc_client_id
            and self.settings.oidc_client_secret
        )

    def build_authorization_url(self, state: str, nonce: str, require_mfa: bool = False) -> str:
        if not self.is_configured():
            raise RuntimeError("OIDC provider is not configured in environment settings.")
        params = {
            "response_type": "code",
            "client_id": self.settings.oidc_client_id,
            "redirect_uri": self.settings.oidc_redirect_uri,
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
        }
        if require_mfa:
            params["acr_values"] = "urn:mace:incommon:iap:silver mfa"
        base = self.settings.oidc_issuer_url.rstrip("/")
        return f"{base}/authorize?{urlencode(params)}"

    @staticmethod
    def verify_owner_mfa_claim(id_token_claims: dict[str, Any]) -> bool:
        amr = id_token_claims.get("amr", [])
        if isinstance(amr, list) and any(
            m in {"mfa", "otp", "hwk", "swk", "webauthn"} for m in amr
        ):
            return True
        return bool(id_token_claims.get("mfa_verified"))


def utcnow() -> datetime:
    return datetime.now(UTC)


def expires_in(minutes: int = 15) -> datetime:
    return utcnow() + timedelta(minutes=minutes)
