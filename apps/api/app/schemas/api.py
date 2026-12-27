from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# ---------------------------------------------------------------------------
# Auth & Identity (FR-01..FR-05)
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=4, max_length=200)
    business_id: str | None = None


class MembershipSummary(BaseModel):
    business_id: str
    business_slug: str
    trading_name: str
    role: str
    currency: str
    timezone: str
    country_code: str
    status: str
    is_demo: bool


class AuthMeResponse(BaseModel):
    user_id: str
    email: str
    full_name: str
    is_provider_operator: bool
    mfa_enabled: bool
    csrf_token: str
    active_business_id: str | None
    active_role: str | None
    llm_provider: str
    demo_mode: bool
    whatsapp_external_sends_enabled: bool
    memberships: list[MembershipSummary]


class SwitchBusinessRequest(BaseModel):
    business_id: str


class CreateWorkspaceRequest(BaseModel):
    trading_name: str = Field(min_length=2, max_length=200)
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9-]+$")
    owner_email: EmailStr
    region_preset: Literal["UK", "USA", "AU", "DE", "EU"] = "UK"
    is_demo: bool = False


class WorkspaceInviteResponse(BaseModel):
    business_id: str
    status: str
    invite_token: str
    invite_expires_at: datetime


class AcceptInviteRequest(BaseModel):
    token: str
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=8, max_length=200)


class InviteStaffRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    role: Literal["owner", "support_agent"] = "support_agent"
    temp_password: str | None = Field(default=None, min_length=8, max_length=200)


class StaffMemberOut(BaseModel):
    membership_id: str
    user_id: str
    email: str
    full_name: str
    role: str
    status: str
    mfa_enabled: bool
    created_at: datetime
    revoked_at: datetime | None


class BusinessSettingsUpdate(BaseModel):
    trading_name: str | None = None
    country_code: str | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    timezone: str | None = None
    languages: list[str] | None = None
    support_contact: str | None = None
    escalation_recipient: str | None = None
    policy_owner: str | None = None
    business_hours: dict[str, Any] | None = None
    holiday_exceptions: list[dict[str, Any]] | None = None
    delivery_zones: dict[str, int] | None = None
    payment_terms_label: str | None = None
    cod_limit_minor: int | None = Field(default=None, ge=0)
    tax_label: str | None = None
    postcode_label: str | None = None
    required_address_fields: list[str] | None = None
    search_aliases: dict[str, list[str]] | None = None
    chat_retention_days: int | None = Field(default=None, ge=1, le=3650)
    order_retention_days: int | None = Field(default=None, ge=30, le=3650)
    monthly_cost_cap_minor: int | None = Field(default=None, ge=100)


class BusinessSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    trading_name: str
    status: str
    is_demo: bool
    country_code: str
    currency: str
    timezone: str
    languages: list[str]
    support_contact: str
    escalation_recipient: str
    policy_owner: str
    business_hours: dict[str, Any]
    holiday_exceptions: list[dict[str, Any]]
    delivery_zones: dict[str, int]
    payment_terms_label: str
    cod_limit_minor: int
    tax_label: str
    postcode_label: str
    required_address_fields: list[str]
    search_aliases: dict[str, list[str]]
    ai_paused: bool
    live_enabled: bool
    live_approved_by: str | None
    live_approved_at: datetime | None
    sandbox_test_order_passed: bool
    chat_retention_days: int
    order_retention_days: int
    monthly_cost_cap_minor: int
    monthly_cost_used_minor: int
    missing_onboarding_items: list[str] = Field(default_factory=list)
    cost_alert_80_pct: bool = False
    cost_cap_reached: bool = False


class ChannelRegisterRequest(BaseModel):
    channel_type: Literal["whatsapp_cloud", "simulator"] = "whatsapp_cloud"
    display_phone_number: str = Field(min_length=4, max_length=40)
    provider_phone_id: str = Field(min_length=3, max_length=120)
    waba_id: str | None = None
    coexistence_mode: Literal["new_number", "migrated", "coexistence"] = "new_number"


class ChannelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    business_id: str
    channel_type: str
    display_phone_number: str
    provider_phone_id: str
    waba_id: str | None
    coexistence_mode: str
    is_active: bool
    verified_inbound_at: datetime | None
    verified_outbound_at: datetime | None
    last_health_status: str
    last_health_checked_at: datetime | None


class OperatorGrantRequest(BaseModel):
    operator_email: EmailStr
    reason: str = Field(min_length=3, max_length=255)
    duration_minutes: int = Field(default=60, ge=5, le=480)


# ---------------------------------------------------------------------------
# Catalog & Inventory (FR-06..FR-08)
# ---------------------------------------------------------------------------


class VariantCreateRequest(BaseModel):
    sku: str = Field(min_length=2, max_length=80)
    title: str = Field(min_length=2, max_length=200)
    category: str = Field(default="Apparel", max_length=80)
    colour: str = Field(min_length=1, max_length=60)
    size: str = Field(min_length=1, max_length=30)
    price_minor: int = Field(ge=0)
    on_hand_qty: int = Field(ge=0)
    fit: str | None = None
    material: str | None = None
    aliases: list[str] = Field(default_factory=list)
    image_url: str | None = None
    low_stock_threshold: int = Field(default=2, ge=0)
    is_active: bool = True


class VariantUpdateRequest(BaseModel):
    title: str | None = None
    category: str | None = None
    colour: str | None = None
    size: str | None = None
    price_minor: int | None = Field(default=None, ge=0)
    fit: str | None = None
    material: str | None = None
    aliases: list[str] | None = None
    image_url: str | None = None
    low_stock_threshold: int | None = Field(default=None, ge=0)
    is_active: bool | None = None


class StockAdjustRequest(BaseModel):
    delta_on_hand: int
    reason: str = Field(min_length=3, max_length=255)


class VariantOut(BaseModel):
    id: str
    product_id: str
    sku: str
    title: str
    category: str
    colour: str
    size: str
    fit: str | None
    material: str | None
    aliases: list[str]
    image_url: str | None
    price_minor: int
    price_formatted: str
    currency: str
    on_hand_qty: int
    reserved_qty: int
    available_qty: int
    low_stock_threshold: int
    is_active: bool
    archived_at: datetime | None


class StockMovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    variant_id: str
    movement_type: str
    delta_on_hand: int
    delta_reserved: int
    reason: str
    actor_user_id: str | None
    reference_id: str | None
    created_at: datetime


class CsvRowError(BaseModel):
    row_number: int
    sku: str | None = None
    error: str


class CsvImportPreviewResponse(BaseModel):
    valid: bool
    validation_token: str | None
    file_digest: str
    total_rows: int
    create_count: int
    update_count: int
    errors: list[CsvRowError]
    preview_rows: list[dict[str, Any]]


class CsvImportCommitRequest(BaseModel):
    validation_token: str
    file_digest: str
    csv_content: str


# ---------------------------------------------------------------------------
# Checkout, Quotes & Orders (FR-13..FR-17)
# ---------------------------------------------------------------------------


class QuoteCreateRequest(BaseModel):
    cart_id: str
    recipient_name: str = Field(min_length=1, max_length=160)
    street_address: str = Field(min_length=3, max_length=300)
    city: str = Field(min_length=1, max_length=120)
    postal_code: str = Field(default="", max_length=40)
    country: str = Field(default="", max_length=80)
    contact_phone: str | None = None


class QuoteOut(BaseModel):
    id: str
    cart_id: str
    version: int
    status: str
    currency: str
    subtotal_minor: int
    delivery_fee_minor: int
    total_minor: int
    subtotal_formatted: str
    delivery_fee_formatted: str
    total_formatted: str
    payment_terms: str
    lines: list[dict[str, Any]]
    address_summary: dict[str, Any]
    confirmation_token: str | None = None
    expires_at: datetime
    created_at: datetime


class OrderConfirmRequest(BaseModel):
    quote_id: str
    confirmation_token: str
    idempotency_key: str = Field(min_length=4, max_length=120)
    explicit_confirmation: bool = True


class OrderLineOut(BaseModel):
    id: str
    sku_snapshot: str
    title_snapshot: str
    colour_snapshot: str
    size_snapshot: str
    quantity: int
    unit_price_minor: int
    line_total_minor: int
    unit_price_formatted: str
    line_total_formatted: str
    currency: str


class ShipmentOut(BaseModel):
    id: str
    carrier: str
    tracking_reference: str | None
    status: str
    dispatched_at: datetime
    outcome_at: datetime | None
    notes: str | None


class OrderOut(BaseModel):
    id: str
    public_reference: str
    status: str
    currency: str
    subtotal_minor: int
    delivery_fee_minor: int
    total_minor: int
    subtotal_formatted: str
    delivery_fee_formatted: str
    total_formatted: str
    collected_amount_minor: int
    collected_amount_formatted: str
    collected_at: datetime | None
    payment_terms: str
    address_snapshot: dict[str, Any]
    cancellation_reason: str | None
    cancelled_at: datetime | None
    is_simulator: bool
    conversation_id: str
    customer_id: str
    lines: list[OrderLineOut]
    shipment: ShipmentOut | None
    created_at: datetime


class OrderDispatchRequest(BaseModel):
    carrier: str = Field(min_length=2, max_length=120)
    tracking_reference: str | None = Field(default=None, max_length=160)


class OrderCancelRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=255)


class OrderDeliveryOutcomeRequest(BaseModel):
    outcome: Literal["delivered", "returned"]
    notes: str | None = Field(default=None, max_length=255)
    restock_resellable_units: bool = False


class OrderCollectionRequest(BaseModel):
    amount_minor: int = Field(ge=0)
    notes: str | None = Field(default=None, max_length=255)


class ReturnTicketCreateRequest(BaseModel):
    order_id: str
    reason: str = Field(min_length=3, max_length=500)


class ReturnTicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str
    conversation_id: str | None
    reason: str
    status: str
    resellable_units_restocked: int
    created_at: datetime


# ---------------------------------------------------------------------------
# Inbox, Conversations, Customers & Simulator (FR-18..FR-21)
# ---------------------------------------------------------------------------


class MessageOut(BaseModel):
    id: str
    conversation_id: str
    direction: str
    sender_type: str
    sender_user_id: str | None
    message_type: str
    body: str
    interactive_payload: dict[str, Any] | None
    provider_message_id: str | None
    delivery_status: str
    failure_reason: str | None
    is_simulator: bool
    created_at: datetime


class ConversationSummaryOut(BaseModel):
    id: str
    customer_id: str
    customer_name: str | None
    customer_identity: str
    mode: str
    assignee_user_id: str | None
    assignee_name: str | None
    handover_reason: str | None
    handover_summary: str | None
    linked_order_id: str | None
    language: str
    last_inbound_at: datetime | None
    window_open: bool
    opted_out: bool
    is_simulator: bool
    last_message_preview: str | None
    updated_at: datetime


class ConversationDetailOut(BaseModel):
    conversation: ConversationSummaryOut
    messages: list[MessageOut]
    agent_state: dict[str, Any]
    active_cart: dict[str, Any] | None
    active_quote: QuoteOut | None
    recent_orders: list[OrderOut]


class StaffReplyRequest(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    template_name: str | None = None
    is_internal_note: bool = False


class TransferChatRequest(BaseModel):
    assignee_user_id: str
    note: str | None = None


class SimulatorSendRequest(BaseModel):
    shopper_identity: str = Field(default="+447700900101", min_length=3, max_length=80)
    shopper_name: str | None = Field(default="Oliver Bennett", max_length=120)
    body: str = Field(min_length=1, max_length=4000)
    interactive_action: str | None = None  # confirm_quote:<token> | edit_quote | cancel_quote
    message_type: Literal["text", "interactive", "audio", "image"] = "text"
    provider_message_id: str | None = None
    process_sync: bool = True


# ---------------------------------------------------------------------------
# Knowledge Base & Sandbox Testing (FR-12)
# ---------------------------------------------------------------------------


class KnowledgeFaqCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    doc_type: Literal["faq", "size_guide"] = "faq"
    effective_date: str = Field(default="2026-01-01", max_length=20)
    content: str = Field(min_length=10)
    publish: bool = True


class KnowledgeDocumentOut(BaseModel):
    id: str
    title: str
    doc_type: str
    version: int
    effective_date: str
    status: str
    warning_message: str | None
    chunk_count: int
    created_at: datetime
    updated_at: datetime


class KnowledgeTestRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)


# ---------------------------------------------------------------------------
# Reporting & Operations (FR-22..FR-24)
# ---------------------------------------------------------------------------


class RateMetric(BaseModel):
    numerator: int
    denominator: int
    percentage: float | None
    display: str


class ReportingSummaryOut(BaseModel):
    business_id: str
    timezone: str
    currency: str
    date_from: str
    date_to: str
    calculated_at: datetime
    include_simulator: bool
    confirmed_orders_count: int
    cancelled_orders_count: int
    booked_value_minor: int
    booked_value_formatted: str
    collected_cash_minor: int
    collected_cash_formatted: str
    open_handovers_count: int
    low_stock_variants_count: int
    failed_sends_count: int
    quote_conversion: RateMetric
    return_rate: RateMetric
    unresolved_shipments_count: int
    response_time_median_seconds: float | None
    response_time_p95_seconds: float | None
    llm_provider: str


class AutomationRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    rule_key: str
    display_name: str
    enabled: bool
    config: dict[str, Any]
    last_run_at: datetime | None
    last_outcome: str | None
    last_attempt_count: int
    next_retry_at: datetime | None


class AutomationRuleToggleRequest(BaseModel):
    enabled: bool
    config: dict[str, Any] | None = None
