# Meta WhatsApp Cloud API Setup Guide

> **Safety Default**: External WhatsApp sends are **DISABLED by default** (`WHATSAPP_EXTERNAL_SENDS_ENABLED=false`). In demo and local testing, outbound payloads are captured locally without contacting Meta or messaging real shoppers.

## Verified Official Contract
- **API Version**: Configurable via `WHATSAPP_GRAPH_API_VERSION` (default `v25.0`, targeting `https://graph.facebook.com/{version}/{phone_number_id}/messages`).
- **Webhook Verification (`GET /webhooks/whatsapp`)**: Validates `hub.mode=subscribe` and `hub.verify_token == WHATSAPP_VERIFY_TOKEN`, returning `hub.challenge`.
- **Signature Verification (`POST /webhooks/whatsapp`)**: Validates `X-Hub-Signature-256: sha256=<hex>` using HMAC-SHA256 over the **exact raw request bytes** with `WHATSAPP_APP_SECRET`.
- **24-Hour Customer Service Window (FR-19)**: Free-form text and interactive quote buttons are allowed only within 24 hours of `conversation.last_inbound_at`. Outside 24 hours, only approved Meta templates (e.g., `order_shipment_update`, `support_follow_up`) are permitted. Opted-out customers (`STOP` / `UNSUBSCRIBE` / `ABMELDEN`) are blocked from all sends.

## External Approvals & Credentials Required Before Live Pilot
Live WhatsApp verification remains **pending** until a merchant provides:
1. **Meta Business Portfolio** (verified business entity for UK/US/AU/EU merchant).
2. **WhatsApp Business Account (WABA)** and **Meta App** with the WhatsApp product enabled.
3. **Authorized Business Phone Number** (either a fresh number, migrated number, or verified WhatsApp Business App coexistence setup; mapped 1:1 to `channels.provider_phone_id`).
4. **Permanent System User Access Token** (`whatsapp_business_messaging`, `whatsapp_business_management`) stored in your secrets manager as `WHATSAPP_ACCESS_TOKEN`.
5. **App Secret & Verify Token** stored as `WHATSAPP_APP_SECRET` and `WHATSAPP_VERIFY_TOKEN`.
6. **Public HTTPS Webhook Endpoint** pointing `https://<api-domain>/webhooks/whatsapp` to CommercePilot AI (subscribed to `messages`).
7. **Approved Utility Message Templates** in Meta Manager (`order_shipment_update`, `support_follow_up`) for each merchant language (`en_GB`, `en_US`, `de`, `fr`).

## Enabling Live Sends
Only after completing all items above and passing sandbox tests:
1. Set `WHATSAPP_EXTERNAL_SENDS_ENABLED=true` and supply the secrets via your secrets manager.
2. Verify inbound and outbound delivery on a designated test number in **Settings & Health -> Channels**.
3. Have the merchant owner click **Enable Live Responses** (records approver & timestamp per FR-04).
