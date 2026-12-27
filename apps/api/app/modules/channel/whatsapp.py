from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models.entities import (
    Business,
    Channel,
    ConsentEvent,
    Conversation,
    Customer,
    Message,
    OutboxEvent,
)

logger = get_logger("channel.whatsapp")

OPT_OUT_KEYWORDS = {"stop", "unsubscribe", "opt out", "opt-out", "abmelden", "désinscrire"}


def verify_whatsapp_signature(raw_body: bytes, signature_header: str | None, app_secret: str) -> bool:
    """Verify Meta X-Hub-Signature-256 over RAW unparsed request bytes using constant-time comparison."""
    if not signature_header or not signature_header.startswith("sha256=") or not app_secret:
        return False
    provided_hex = signature_header.split("=", 1)[1].strip()
    expected_hex = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided_hex, expected_hex)


def is_within_24h_service_window(conversation: Conversation) -> bool:
    """FR-19: Rolling 24-hour customer service window from the shopper's last inbound message."""
    if not conversation.last_inbound_at:
        return False
    return (utcnow() - conversation.last_inbound_at) < timedelta(hours=24)


def check_send_eligibility(
    *,
    business: Business,
    conversation: Conversation,
    customer: Customer,
    is_template: bool = False,
    is_automated: bool = True,
    allow_handover_ack: bool = False,
) -> tuple[bool, str | None]:
    """FR-19 & FR-21: Enforce opt-out, pause flag, and 24-hour WhatsApp Business Messaging Policy at dispatch time."""
    if business.status == "suspended":
        return False, "workspace_suspended"
    if customer.opted_out:
        return False, "customer_opted_out"
    if is_automated and business.ai_paused:
        return False, "business_ai_paused"
    if is_automated and conversation.mode != "ai" and not allow_handover_ack:
        return False, "conversation_claimed_by_staff"
    if not is_template and not is_within_24h_service_window(conversation):
        return False, "outside_24h_service_window_template_required"
    return True, None


@dataclass
class SendResult:
    ok: bool
    provider: str
    provider_message_id: str | None = None
    error: str | None = None
    suppressed: bool = False


class ChannelAdapter(Protocol):
    name: str

    def send_text(
        self,
        *,
        phone_number_id: str,
        to_identity: str,
        body: str,
        interactive_payload: dict[str, Any] | None = None,
        template_name: str | None = None,
        template_language: str = "en_GB",
        template_params: list[str] | None = None,
    ) -> SendResult: ...


class SimulatorChannelAdapter:
    """Local simulator adapter implementing the exact same contract as Meta WhatsApp Cloud API."""

    name = "simulator"

    def send_text(
        self,
        *,
        phone_number_id: str,
        to_identity: str,
        body: str,
        interactive_payload: dict[str, Any] | None = None,
        template_name: str | None = None,
        template_language: str = "en_GB",
        template_params: list[str] | None = None,
    ) -> SendResult:
        return SendResult(
            ok=True,
            provider="simulator",
            provider_message_id=f"sim_out_{secrets.token_hex(8)}",
        )


class MetaWhatsAppCloudAdapter:
    """
    Meta WhatsApp Cloud API adapter (Graph API v25.0 configurable via WHATSAPP_GRAPH_API_VERSION).
    External network calls are DISABLED by default unless WHATSAPP_EXTERNAL_SENDS_ENABLED=true.
    """

    name = "whatsapp_cloud"

    def __init__(self, http_client: httpx.Client | None = None) -> None:
        self.settings = get_settings()
        self._http_client = http_client

    def build_outbound_payload(
        self,
        *,
        to_identity: str,
        body: str,
        interactive_payload: dict[str, Any] | None = None,
        template_name: str | None = None,
        template_language: str = "en_GB",
        template_params: list[str] | None = None,
    ) -> dict[str, Any]:
        recipient = to_identity.lstrip("+").replace(" ", "")
        if template_name:
            components = []
            if template_params:
                components.append(
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": p} for p in template_params],
                    }
                )
            return {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "template",
                "template": {
                    "name": template_name,
                    "language": {"code": template_language},
                    "components": components,
                },
            }

        if interactive_payload and interactive_payload.get("buttons"):
            buttons = [
                {
                    "type": "reply",
                    "reply": {
                        "id": str(b["id"])[:256],
                        "title": str(b["title"])[:20],
                    },
                }
                for b in interactive_payload["buttons"][:3]
            ]
            return {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": body[:1024]},
                    "action": {"buttons": buttons},
                },
            }

        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient,
            "type": "text",
            "text": {"preview_url": False, "body": body[:4096]},
        }

    def send_text(
        self,
        *,
        phone_number_id: str,
        to_identity: str,
        body: str,
        interactive_payload: dict[str, Any] | None = None,
        template_name: str | None = None,
        template_language: str = "en_GB",
        template_params: list[str] | None = None,
    ) -> SendResult:
        if not self.settings.whatsapp_external_sends_enabled:
            logger.info(
                "WhatsApp external sends disabled; outbound message captured locally.",
                extra={"extra_data": {"phone_number_id": phone_number_id, "template": template_name}},
            )
            return SendResult(
                ok=True,
                provider="whatsapp_cloud_captured",
                provider_message_id=f"wamid.captured.{secrets.token_hex(8)}",
            )

        if not self.settings.whatsapp_access_token:
            return SendResult(
                ok=False,
                provider="whatsapp_cloud",
                error="WHATSAPP_ACCESS_TOKEN is not configured.",
            )

        url = (
            f"https://graph.facebook.com/{self.settings.whatsapp_graph_api_version}/"
            f"{phone_number_id}/messages"
        )
        payload = self.build_outbound_payload(
            to_identity=to_identity,
            body=body,
            interactive_payload=interactive_payload,
            template_name=template_name,
            template_language=template_language,
            template_params=template_params,
        )
        headers = {
            "Authorization": f"Bearer {self.settings.whatsapp_access_token}",
            "Content-Type": "application/json",
        }
        try:
            if self._http_client is not None:
                resp = self._http_client.post(url, json=payload, headers=headers)
            else:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            msg_id = (data.get("messages") or [{}])[0].get("id")
            return SendResult(ok=True, provider="whatsapp_cloud", provider_message_id=msg_id)
        except Exception as exc:
            return SendResult(
                ok=False,
                provider="whatsapp_cloud",
                error=f"WhatsApp Cloud API send failed: {type(exc).__name__}",
            )


def get_channel_adapter(channel_type: str) -> ChannelAdapter:
    if channel_type == "whatsapp_cloud":
        return MetaWhatsAppCloudAdapter()
    return SimulatorChannelAdapter()


def ingest_inbound_message(
    db: Session,
    *,
    business: Business,
    channel: Channel,
    sender_identity: str,
    sender_name: str | None,
    body: str,
    provider_message_id: str,
    message_type: str = "text",
    interactive_action: str | None = None,
    is_simulator: bool = False,
) -> tuple[Conversation, Message, bool]:
    """
    FR-18: Persist each provider message ID once, create/reuse customer & conversation,
    handle opt-outs and unsupported media, and enqueue asynchronous processing.
    Returns (conversation, message, is_duplicate).
    """
    existing_msg = db.scalar(
        select(Message).where(
            Message.business_id == business.id,
            Message.provider_message_id == provider_message_id,
        )
    )
    if existing_msg:
        conv = db.get(Conversation, existing_msg.conversation_id)
        return conv, existing_msg, True  # type: ignore[return-value]

    customer = db.scalar(
        select(Customer).where(
            Customer.business_id == business.id,
            Customer.channel_identity == sender_identity,
        )
    )
    if not customer:
        customer = Customer(
            business_id=business.id,
            channel_identity=sender_identity,
            display_name=sender_name,
            preferred_language=(business.languages[0] if business.languages else "en"),
            is_simulator=is_simulator,
        )
        db.add(customer)
        db.flush()
    elif sender_name and not customer.display_name:
        customer.display_name = sender_name

    conv = db.scalar(
        select(Conversation)
        .where(
            Conversation.business_id == business.id,
            Conversation.channel_id == channel.id,
            Conversation.customer_id == customer.id,
            Conversation.mode != "closed",
        )
        .order_by(Conversation.updated_at.desc())
    )
    now = utcnow()
    if not conv:
        conv = Conversation(
            business_id=business.id,
            channel_id=channel.id,
            customer_id=customer.id,
            mode="ai",
            language=customer.preferred_language,
            first_inbound_at=now,
            last_inbound_at=now,
            is_simulator=is_simulator,
        )
        db.add(conv)
        db.flush()
    else:
        if not conv.first_inbound_at:
            conv.first_inbound_at = now
        conv.last_inbound_at = now

    msg = Message(
        business_id=business.id,
        conversation_id=conv.id,
        direction="inbound",
        sender_type="shopper",
        message_type=message_type,
        body=body,
        interactive_payload={"action": interactive_action} if interactive_action else None,
        provider_message_id=provider_message_id,
        delivery_status="received",
        is_substantive=True,
        is_simulator=is_simulator,
    )
    db.add(msg)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Message).where(
                Message.business_id == business.id,
                Message.provider_message_id == provider_message_id,
            )
        )
        existing_conv = db.get(Conversation, existing.conversation_id)  # type: ignore[union-attr]
        return existing_conv, existing, True  # type: ignore[return-value]

    # Handle explicit opt-out keywords immediately (FR-19)
    if body.strip().lower() in OPT_OUT_KEYWORDS:
        customer.opted_out = True
        db.add(
            ConsentEvent(
                business_id=business.id,
                customer_id=customer.id,
                consent_type="opt_out",
                granted=False,
                source="keyword_stop",
                purpose="Shopper opted out via STOP keyword",
            )
        )
        # Cancel any pending checkout reminders for this customer/conversation
        pending = list(
            db.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.business_id == business.id,
                    OutboxEvent.conversation_id == conv.id,
                    OutboxEvent.event_type == "checkout_reminder",
                    OutboxEvent.status == "pending",
                )
            )
        )
        for ev in pending:
            ev.status = "cancelled"
            ev.last_error = "Customer opted out"
        db.flush()
        return conv, msg, False

    # Enqueue durable outbox event for asynchronous worker processing
    db.add(
        OutboxEvent(
            business_id=business.id,
            conversation_id=conv.id,
            event_type="process_inbound_message",
            event_key=f"inbound:{provider_message_id}",
            payload={
                "message_id": msg.id,
                "conversation_id": conv.id,
                "channel_id": channel.id,
                "customer_id": customer.id,
                "body": body,
                "message_type": message_type,
                "interactive_action": interactive_action,
            },
        )
    )
    db.flush()
    return conv, msg, False


STATUS_ORDER = {"queued": 1, "sent": 2, "delivered": 3, "read": 4, "failed": 5}


def apply_delivery_status_update(
    db: Session,
    *,
    business_id: str,
    provider_message_id: str,
    new_status: str,
    event_timestamp: int | None = None,
    failure_reason: str | None = None,
) -> bool:
    """FR-18: Route delivery receipts separately and ignore stale status updates."""
    msg = db.scalar(
        select(Message).where(
            Message.business_id == business_id,
            Message.provider_message_id == provider_message_id,
        )
    )
    if not msg:
        return False
    current_rank = STATUS_ORDER.get(msg.delivery_status, 0)
    new_rank = STATUS_ORDER.get(new_status, 0)
    if new_rank < current_rank and new_status != "failed":
        return False
    msg.delivery_status = new_status
    msg.delivery_status_updated_at = utcnow()
    if failure_reason:
        msg.failure_reason = failure_reason[:250]
    db.flush()
    return True
