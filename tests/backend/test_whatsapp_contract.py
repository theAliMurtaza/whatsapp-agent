from __future__ import annotations

import hashlib
import hmac
import json

import httpx
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.modules.channel.whatsapp import MetaWhatsAppCloudAdapter, verify_whatsapp_signature


def _sign(raw_bytes: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_webhook_get_verification():
    client = TestClient(app)
    settings = get_settings()

    ok = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": settings.whatsapp_verify_token,
            "hub.challenge": "challenge-12345",
        },
    )
    assert ok.status_code == 200
    assert ok.text == "challenge-12345"

    bad = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "challenge-12345",
        },
    )
    assert bad.status_code == 403


def test_raw_bytes_signature_verification():
    secret = "super-secret-app-key"
    raw = b'{"entry": [{"id": "1"}]}'
    sig = _sign(raw, secret)
    assert verify_whatsapp_signature(raw, sig, secret) is True
    # Changing whitespace breaks HMAC — proves raw byte check
    tampered = b'{"entry":[{"id":"1"}]}'
    assert verify_whatsapp_signature(tampered, sig, secret) is False
    assert verify_whatsapp_signature(raw, "sha256=deadbeef", secret) is False
    assert verify_whatsapp_signature(raw, None, secret) is False


def test_whatsapp_webhook_ingest_dedup_and_status(migrated_postgres):
    client = TestClient(app)
    settings = get_settings()

    inbound_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-uk-01",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "442079460912",
                                "phone_number_id": "wa-phone-id-uk-001",
                            },
                            "contacts": [{"profile": {"name": "Emma Watson"}, "wa_id": "447700900777"}],
                            "messages": [
                                {
                                    "from": "447700900777",
                                    "id": "wamid.contract.001",
                                    "timestamp": "1735200000",
                                    "type": "text",
                                    "text": {"body": "Hi, looking for a black oversized shirt in L under £50"},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    raw = json.dumps(inbound_payload).encode("utf-8")

    # Missing signature rejected
    r_unauth = client.post("/webhooks/whatsapp", content=raw, headers={"Content-Type": "application/json"})
    assert r_unauth.status_code == 401

    # Valid signature accepted
    sig = _sign(raw, settings.whatsapp_app_secret)
    r1 = client.post(
        "/webhooks/whatsapp",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert r1.status_code == 200
    assert r1.json()["accepted_messages"] == 1
    assert r1.json()["duplicates"] == 0

    # Exact duplicate returns success & deduplicates (FR-18)
    r2 = client.post(
        "/webhooks/whatsapp",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert r2.status_code == 200
    assert r2.json()["accepted_messages"] == 0
    assert r2.json()["duplicates"] == 1


def test_whatsapp_cloud_adapter_payloads_and_mocked_send(monkeypatch):
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("Authorization"),
                "json": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, json={"messages": [{"id": "wamid.mock.sent.999"}]})

    transport = httpx.MockTransport(handler)
    mock_client = httpx.Client(transport=transport)

    monkeypatch.setenv("WHATSAPP_EXTERNAL_SENDS_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "test-access-token")
    monkeypatch.setenv("WHATSAPP_GRAPH_API_VERSION", "v25.0")
    get_settings.cache_clear()

    adapter = MetaWhatsAppCloudAdapter(http_client=mock_client)
    res_btn = adapter.send_text(
        phone_number_id="123456789",
        to_identity="+447700900101",
        body="Quote £40.00 due",
        interactive_payload={
            "buttons": [
                {"id": "confirm_quote:q1:tok", "title": "Confirm Order"},
                {"id": "edit_quote:q1", "title": "Edit"},
                {"id": "cancel_quote:q1", "title": "Cancel"},
            ]
        },
    )
    assert res_btn.ok is True
    assert res_btn.provider_message_id == "wamid.mock.sent.999"
    assert "/v25.0/123456789/messages" in captured[0]["url"]
    assert captured[0]["json"]["type"] == "interactive"

    res_tpl = adapter.send_text(
        phone_number_id="123456789",
        to_identity="+4915112345678",
        body="Dispatched",
        template_name="order_shipment_update",
        template_language="de",
        template_params=["CP-DE-ABC123", "DHL"],
    )
    assert res_tpl.ok is True
    assert captured[1]["json"]["type"] == "template"
    assert captured[1]["json"]["template"]["name"] == "order_shipment_update"

    # Reset back to safe default
    monkeypatch.setenv("WHATSAPP_EXTERNAL_SENDS_ENABLED", "false")
    get_settings.cache_clear()
