# Optional n8n Low-Stock Notification Workflow

This workflow is **100% optional** and is NOT required for CommercePilot AI checkout, inventory reservation, or pilot operation.

## Architectural Boundary
- **Order confirmation, stock reservation, and quotes live strictly in PostgreSQL + FastAPI.**
- Never move checkout or stock mutation into n8n.
- n8n receives only limited internal alert payloads (e.g. `low_stock_alert` containing `sku`, `available_qty`, `threshold`, `business_slug` — zero customer addresses or PII).

## Synthetic Payload Example
```json
{
  "variant_id": "00000000-0000-0000-0000-000000000001",
  "sku": "BLK-CLASSIC-L",
  "available_qty": 0,
  "threshold": 2,
  "business_slug": "northgate-apparel-uk"
}
```

## Setup Notes
1. Import `low-stock-alert-workflow.json` into a client-managed n8n instance.
2. Replace the final `NoOp` node with your preferred Slack, Microsoft Teams, or SMTP Email node.
3. Copy the n8n Production Webhook URL into `.env` as `N8N_LOW_STOCK_WEBHOOK_URL`.
4. **Licensing Note**: Review the n8n Sustainable Use License before offering hosted multi-tenant n8n workflows to multiple merchant clients; client-managed n8n instances are recommended for agency deployments.
