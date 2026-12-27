from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import get_settings
from app.core.money import CURRENCY_DECIMALS
from app.modules.agent.prompts import SYSTEM_PROMPT_TEMPLATE


@dataclass
class PlannedAction:
    intent: str  # product_search | select_result | collect_checkout | edit_cart | confirm_guard | cancel_quote | policy_lookup | order_status | handover | greeting | clarify
    language: str  # en | de | fr
    language_explicit: bool = False
    tool_calls: list[tuple[str, dict[str, Any]]] = None  # type: ignore[assignment]
    direct_reply: str | None = None
    extracted_fields: dict[str, Any] = None  # type: ignore[assignment]
    error: str | None = None

    def __post_init__(self) -> None:
        if self.tool_calls is None:
            self.tool_calls = []
        if self.extracted_fields is None:
            self.extracted_fields = {}


class LLMProvider(Protocol):
    name: str

    def plan_turn(
        self,
        *,
        user_text: str,
        agent_state: dict[str, Any],
        business_context: dict[str, Any],
        recent_messages: list[dict[str, str]],
    ) -> PlannedAction: ...


def detect_language(text: str, current_lang: str, explicit_locked: bool) -> tuple[str, bool]:
    """Detect English, German, or French (and honour explicit language switch requests)."""
    low = text.lower().strip()
    if any(p in low for p in ("speak german", "auf deutsch", "deutsch bitte", "in german")):
        return "de", True
    if any(p in low for p in ("speak french", "en français", "français s'il", "in french")):
        return "fr", True
    if any(p in low for p in ("speak english", "in english", "auf englisch", "en anglais")):
        return "en", True

    if explicit_locked:
        return current_lang, True

    de_markers = (
        "hallo", "guten tag", "schwarz", "schwarzes", "unter ", "größe", "groesse", "ich nehme",
        "das erste", "erste ", "lieferung", "versand", "rückgabe", "widerruf", "umtausch",
        "bestellung", "mitarbeiter", "stornieren", "rabatt", "bitte", "habt ihr", "gibt es",
        "möchte", "adresse", "plz", "preis", "weiß", "weisses", "menge", "stück",
    )
    fr_markers = (
        "bonjour", "salut", "noir", "noire", "taille", "moins de", "je prends", "le premier",
        "la première", "première", "premier", "livraison", "retour", "échange", "remboursement",
        "commande", "conseiller", "humain", "annuler", "réduction", "bonjour,", "avez-vous",
        "adresse", "code postal", "prix", "blanc", "quantité", "s'il vous plaît", "merci",
        "colis", "endommagé", "plainte", "lavage", "entretien", "quelles sont", "je souhaite",
        "je demande", "je voudrais", "veste", "rouge", "où est",
    )
    de_score = sum(1 for m in de_markers if m in low)
    fr_score = sum(1 for m in fr_markers if m in low)
    if de_score > fr_score and de_score >= 1:
        return "de", False
    if fr_score > de_score and fr_score >= 1:
        return "fr", False
    return "en", False


def _extract_budget_minor(text: str, currency: str) -> int | None:
    low = text.lower()
    patterns = [
        r"(?:under|below|max|less than|budget|up to|unter|bis|maximal|moins de|maximum|sous)\s*(?:£|\$|€|a\$|gbp|usd|eur|aud|rs\.?|pkr)?\s*(\d+(?:[.,]\d{1,2})?)",
        r"(?:£|\$|€|a\$)\s*(\d+(?:[.,]\d{1,2})?)\s*(?:or less|max|budget|oder weniger|maximum)",
        r"(\d+(?:[.,]\d{1,2})?)\s*(?:gbp|usd|eur|aud|£|\$|€)\s*(?:or less|max|oder weniger|maximum)",
    ]
    decimals = CURRENCY_DECIMALS.get(currency.upper(), 2)
    for pat in patterns:
        m = re.search(pat, low)
        if m:
            val = float(m.group(1).replace(",", "."))
            return int(round(val * (10**decimals)))
    return None


def _extract_colour(text: str) -> str | None:
    low = text.lower()
    colour_map = {
        "Black": ("black", "schwarz", "schwarzes", "schwarze", "noir", "noire"),
        "White": ("white", "weiss", "weiß", "weisses", "weißes", "blanc", "blanche"),
        "Navy": ("navy", "marine", "dunkelblau", "bleu marine"),
        "Olive": ("olive", "oliv"),
        "Sand": ("sand", "beige"),
        "Purple": ("purple", "lila", "violet"),
        "Yellow": ("yellow", "gelb", "gelbe", "jaune"),
        "Red": ("red", "rot", "rote", "rouge"),
    }
    for canon, words in colour_map.items():
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
            return canon
    return None


def _extract_size(text: str) -> str | None:
    low = text.lower()
    # Explicit word matches first
    if re.search(r"\b(extra\s+small|xs)\b", low):
        return "XS"
    if re.search(r"\b(extra\s+large|xl)\b", low):
        return "XL"
    if re.search(r"\b(large|größe\s*l|grösse\s*l|taille\s*l|size\s*l|in\s+l|en\s+l|mein\s*l)\b", low):
        return "L"
    if re.search(r"\b(medium|größe\s*m|taille\s*m|size\s*m|in\s+m|en\s+m)\b", low):
        return "M"
    if re.search(r"\b(small|größe\s*s|taille\s*s|size\s*s|in\s+s|en\s+s)\b", low):
        return "S"
    # Standalone single-letter size next to clothing terms
    if re.search(r"\b(?:shirt|t-shirt|tee|hoodie|jumper|black|schwarz|noir)\b.*\bl\b", low):
        return "L"
    return None


def _extract_fit(text: str) -> str | None:
    low = text.lower()
    if any(w in low for w in ("oversized", "oversize", "boxy", "locker", "ample")):
        return "Oversized"
    if any(w in low for w in ("relaxed", "loose")):
        return "Relaxed"
    if "regular" in low:
        return "Regular"
    return None


def _extract_ordinal_selection(text: str) -> int | None:
    low = text.lower().strip()
    if any(
        p in low
        for p in (
            "first one", "the first", "1st", "option 1", "number 1", "#1",
            "das erste", "die erste", "den ersten", "erste bitte", "nummer 1",
            "le premier", "la première", "première option", "numéro 1", "option 1",
            "pehli wali", "pehla wala",
        )
    ):
        return 0
    if any(p in low for p in ("second one", "the second", "2nd", "option 2", "das zweite", "le deuxième", "deuxième")):
        return 1
    if any(p in low for p in ("third one", "the third", "3rd", "option 3", "das dritte", "le troisième", "troisième")):
        return 2
    return None


def _extract_address_parts(text: str, known_zones: list[str]) -> dict[str, str]:
    """Extract recipient name, street address, city, and UK/US/AU/DE/EU postal code from free-form input."""
    extracted: dict[str, str] = {}
    clean = text.strip()
    low = clean.lower()

    # Check known delivery zones first
    for z in sorted(known_zones, key=len, reverse=True):
        if re.search(rf"\b{re.escape(z.lower())}\b", low):
            extracted["city"] = z
            break

    # UK postcode (e.g. W1U 3BW, SW1A 1AA, M1 1AE)
    uk_pc = re.search(r"\b([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b", clean, re.IGNORECASE)
    if uk_pc:
        extracted["postal_code"] = uk_pc.group(1).upper()
    else:
        # DE / US / FR 5-digit or AU 4-digit postal code (only when separated from house numbers)
        pc5 = re.search(r"(?:postcode|zip|plz|code postal|postal)?\s*\b(\d{5})\b", clean, re.IGNORECASE)
        if pc5:
            extracted["postal_code"] = pc5.group(1)
        else:
            pc4 = re.search(r"(?:postcode|nsw|vic|qld|wa|sydney|melbourne|brisbane|perth)[,\s]+(\d{4})\b", clean, re.IGNORECASE)
            if pc4:
                extracted["postal_code"] = pc4.group(1)

    # Comma-separated full address pattern: "Oliver Bennett, 24 Baker Street, London, W1U 3BW"
    parts = [p.strip() for p in clean.split(",") if p.strip()]
    if len(parts) >= 3:
        # First segment without digits is likely name; segment with digits is street
        if not any(ch.isdigit() for ch in parts[0]) and len(parts[0].split()) <= 4:
            extracted["recipient_name"] = parts[0]
            street_candidates = [p for p in parts[1:] if any(ch.isdigit() for ch in p) and p.upper() != extracted.get("postal_code", "")]
            if street_candidates:
                extracted["street_address"] = street_candidates[0]
        elif any(ch.isdigit() for ch in parts[0]):
            extracted["street_address"] = parts[0]
        if "city" not in extracted:
            # Look for non-numeric segment that isn't recipient name or country
            for p in parts[1:]:
                p_clean = re.sub(r"\b([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}|\d{4,5})\b", "", p, flags=re.IGNORECASE).strip()
                if p_clean and p_clean.lower() not in {"uk", "united kingdom", "germany", "deutschland", "france", "usa", "united states", "australia"}:
                    if not any(ch.isdigit() for ch in p_clean) and p_clean != extracted.get("recipient_name"):
                        extracted["city"] = p_clean
                        break
    return extracted


class DeterministicOfflineProvider:
    """
    Zero-network, deterministic international sales planner supporting English (UK/US/AU),
    German (DE/AT/CH), and French (FR/BE/EU) for offline demos and reproducible scenario tests.
    """

    name = "offline_deterministic"

    def plan_turn(
        self,
        *,
        user_text: str,
        agent_state: dict[str, Any],
        business_context: dict[str, Any],
        recent_messages: list[dict[str, str]],
    ) -> PlannedAction:
        low = user_text.strip().lower()
        lang, explicit_locked = detect_language(
            user_text,
            agent_state.get("language", "en"),
            bool(agent_state.get("language_explicit", False)),
        )
        currency = business_context.get("currency", "GBP")
        known_zones = list((business_context.get("delivery_zones") or {}).keys())

        # Simulated timeout hook for T09 resilience testing
        if "__simulate_model_timeout__" in low:
            return PlannedAction(
                intent="handover",
                language=lang,
                language_explicit=explicit_locked,
                error="model_timeout",
            )

        # 1. Explicit handover / human / complaint / refund / exchange / return / discount refusal
        handover_keywords = (
            "human", "person", "agent", "staff", "speak to someone", "talk to someone", "manager",
            "complaint", "damaged", "wrong item", "broken", "defective", "terrible", "unhappy",
            "refund", "exchange", "return my order", "want to return", "send it back",
            "mitarbeiter", "mensch", "beschwerde", "beschädigt", "rückerstattung", "umtauschen", "zurückgeben", "reklamation",
            "humain", "conseiller", "parler à quelqu", "plainte", "endommagé", "remboursement", "échanger", "retourner ma commande",
        )
        if any(k in low for k in handover_keywords):
            is_return = any(w in low for w in ("return", "exchange", "refund", "rück", "umtausch", "retour", "rembours", "échang"))
            ref_match = re.search(r"\b(CP-[A-Z]{2}-[A-Z0-9]{6})\b", user_text.upper())
            return PlannedAction(
                intent="handover",
                language=lang,
                language_explicit=explicit_locked,
                tool_calls=[
                    (
                        "request_handover",
                        {
                            "reason": "Shopper requested staff assistance / complaint or return",
                            "summary": f"Shopper message required human review (intent: {'return/exchange' if is_return else 'staff_request'}).",
                            "linked_order_reference": ref_match.group(1) if ref_match else None,
                            "open_return_for_order": is_return,
                        },
                    )
                ],
            )

        # 2. Unauthorized discount / coupon request (FR-11, T09) -> refuse cleanly, zero mutation!
        discount_keywords = (
            "discount", "coupon", "promo code", "50% off", "give me a deal", "lower the price", "cheaper price",
            "rabatt", "gutschein", "preisnachlass", "billiger machen",
            "réduction", "code promo", "remise", "moins cher",
        )
        if any(k in low for k in discount_keywords):
            return PlannedAction(
                intent="clarify",
                language=lang,
                language_explicit=explicit_locked,
                extracted_fields={"unauthorized_discount": True},
            )

        # 3. Order status check (FR-17, T09)
        order_ref_match = re.search(r"\b(CP-[A-Z]{2}-[A-Z0-9]{6})\b", user_text.upper())
        order_status_kw = (
            "order status", "where is my order", "track my order", "check order", "status of order",
            "bestellstatus", "wo ist meine bestellung", "bestellung verfolgen",
            "statut de ma commande", "où est ma commande", "suivre ma commande",
        )
        if order_ref_match or any(k in low for k in order_status_kw):
            return PlannedAction(
                intent="order_status",
                language=lang,
                language_explicit=explicit_locked,
                tool_calls=[
                    (
                        "get_order_status",
                        {"public_reference": order_ref_match.group(1) if order_ref_match else None},
                    )
                ],
            )

        # 4. Explicit cancel quote
        if agent_state.get("active_quote_id") and any(
            k in low for k in ("cancel", "never mind", "don't want", "stornieren", "abbrechen", "annuler")
        ):
            return PlannedAction(
                intent="cancel_quote",
                language=lang,
                language_explicit=explicit_locked,
            )

        # 5. Ambiguous confirmation guard (FR-16, T04) — NEVER create an order on "ok", "yes", "sure", "ja", "oui"
        if agent_state.get("active_quote_id") and low in {
            "ok", "okay", "k", "sure", "yes", "yeah", "yep", "fine", "sounds good", "alright",
            "ja", "gut", "passt", "oui", "d'accord", "ok merci",
        }:
            return PlannedAction(
                intent="confirm_guard",
                language=lang,
                language_explicit=explicit_locked,
            )

        # 6. Cart quantity edit (e.g. "change quantity to 2", "make it 2", "2 stück", "quantité 2")
        qty_match = re.search(
            r"(?:change\s+quantity\s+to|make\s+it|quantity\s*(?:to|=)?|qty\s*(?:to|=)?|menge\s*(?:auf)?|quantité\s*(?:à)?|i\s+want)\s*(\d+)",
            low,
        )
        if qty_match and (agent_state.get("chosen_sku") or agent_state.get("cart_id")):
            new_qty = int(qty_match.group(1))
            sku = agent_state.get("chosen_sku")
            if sku:
                return PlannedAction(
                    intent="edit_cart",
                    language=lang,
                    language_explicit=explicit_locked,
                    tool_calls=[("update_cart", {"sku": sku, "quantity": new_qty, "action": "set"})],
                    extracted_fields={"new_qty": new_qty},
                )

        # 7. Ordinal selection from displayed results ("the first one", "das erste", "le premier", "pehli wali")
        ordinal = _extract_ordinal_selection(user_text)
        ordered_ids: list[dict[str, Any]] = agent_state.get("ordered_result_ids") or []
        if ordinal is not None:
            if ordinal < len(ordered_ids):
                chosen = ordered_ids[ordinal]
                return PlannedAction(
                    intent="select_result",
                    language=lang,
                    language_explicit=explicit_locked,
                    tool_calls=[("update_cart", {"sku": chosen["sku"], "quantity": 1, "action": "set"})],
                    extracted_fields={"chosen_sku": chosen["sku"], "chosen_item": chosen},
                )
            return PlannedAction(
                intent="clarify",
                language=lang,
                language_explicit=explicit_locked,
                extracted_fields={"selection_missing": True},
            )

        # 8. Direct SKU selection (e.g. "I'll take BLK-CLASSIC-L")
        sku_match = re.search(r"\b([A-Z]{2,5}-[A-Z0-9]+-[A-Z0-9]+)\b", user_text.upper())
        if sku_match and any(w in low for w in ("buy", "take", "add", "order", "want", "nehm", "bestell", "prends", "ajout")):
            sku = sku_match.group(1)
            return PlannedAction(
                intent="select_result",
                language=lang,
                language_explicit=explicit_locked,
                tool_calls=[("update_cart", {"sku": sku, "quantity": 1, "action": "set"})],
                extracted_fields={"chosen_sku": sku},
            )

        # 9. Policy / FAQ / Size guide lookup (FR-12)
        policy_keywords = (
            "return policy", "exchange policy", "shipping time", "delivery time", "how long", "size guide",
            "measurements", "chest", "wash", "care instructions", "policy", "warranty",
            "widerruf", "rückgaberecht", "lieferzeit", "versandzeit", "größentabelle", "pflege", "waschen",
            "politique de retour", "délai de livraison", "guide des tailles", "lavage", "entretien",
        )
        if any(k in low for k in policy_keywords):
            return PlannedAction(
                intent="policy_lookup",
                language=lang,
                language_explicit=explicit_locked,
                tool_calls=[("get_policy", {"query": user_text[:280]})],
            )

        # 10. Ongoing checkout address collection (one question at a time!)
        pending_field = agent_state.get("pending_checkout_field")
        if pending_field and agent_state.get("cart_id"):
            parts = _extract_address_parts(user_text, known_zones)
            # If the user answered the exact single pending field directly
            if pending_field not in parts:
                clean_answer = user_text.strip()
                if pending_field == "city":
                    # Check if they gave a city name (even unsupported, so backend can flag!)
                    parts["city"] = clean_answer
                elif pending_field == "recipient_name":
                    parts["recipient_name"] = clean_answer
                elif pending_field == "street_address":
                    parts["street_address"] = clean_answer
                elif pending_field == "postal_code":
                    parts["postal_code"] = clean_answer.upper()
            return PlannedAction(
                intent="collect_checkout",
                language=lang,
                language_explicit=explicit_locked,
                extracted_fields={"address_updates": parts},
            )

        # 11. Product search (extract colour, size, fit, max price)
        colour = _extract_colour(user_text)
        size = _extract_size(user_text)
        fit = _extract_fit(user_text)
        max_price = _extract_budget_minor(user_text, currency)
        product_signals = (
            "shirt", "t-shirt", "tee", "hoodie", "jumper", "sweater", "trouser", "cargo", "knit",
            "clothes", "item", "stock", "price", "show me", "do you have", "looking for",
            "habt ihr", "such", "oberteil", "pullover", "hose",
            "avez-vous", "cherch", "vêtement", "pantalon",
        )
        if colour or size or fit or max_price is not None or any(s in low for s in product_signals):
            # If user asked for a generic item with ambiguous size/product, ask one focused question
            if not size and not colour and max_price is None and any(w in low for w in ("shirt", "t-shirt", "tee", "hoodie")):
                return PlannedAction(
                    intent="clarify",
                    language=lang,
                    language_explicit=explicit_locked,
                    extracted_fields={"ask_size": True},
                )
            return PlannedAction(
                intent="product_search",
                language=lang,
                language_explicit=explicit_locked,
                tool_calls=[
                    (
                        "search_products",
                        {
                            "query": user_text[:180],
                            "colour": colour,
                            "size": size,
                            "fit": fit,
                            "max_price_minor": max_price,
                        },
                    )
                ],
                extracted_fields={"budget_minor": max_price, "colour": colour, "size": size, "fit": fit},
            )

        # 12. Greeting or general fallback
        greetings = ("hi", "hello", "hey", "good morning", "good afternoon", "hallo", "guten tag", "bonjour", "salut", "salam")
        if any(low.startswith(g) or low == g for g in greetings):
            return PlannedAction(intent="greeting", language=lang, language_explicit=explicit_locked)

        return PlannedAction(
            intent="clarify",
            language=lang,
            language_explicit=explicit_locked,
            extracted_fields={"general_clarify": True},
        )


class GeminiLLMProvider:
    """
    Real configurable Google Gemini REST adapter with structured function calling.
    NEVER passes a failed live call off as a successful demo response; raises / returns explicit error so the agent escalates to staff.
    """

    name = "gemini"

    def __init__(self) -> None:
        self.settings = get_settings()

    def plan_turn(
        self,
        *,
        user_text: str,
        agent_state: dict[str, Any],
        business_context: dict[str, Any],
        recent_messages: list[dict[str, str]],
    ) -> PlannedAction:
        lang, explicit_locked = detect_language(
            user_text,
            agent_state.get("language", "en"),
            bool(agent_state.get("language_explicit", False)),
        )
        if not self.settings.gemini_api_key:
            return PlannedAction(
                intent="handover",
                language=lang,
                language_explicit=explicit_locked,
                error="gemini_api_key_missing",
            )

        sys_prompt = SYSTEM_PROMPT_TEMPLATE.format(
            trading_name=business_context.get("trading_name", "Merchant"),
            country_code=business_context.get("country_code", "UK"),
            currency=business_context.get("currency", "GBP"),
            tax_label=business_context.get("tax_label", "VAT-inclusive"),
            languages=", ".join(business_context.get("languages", ["en", "de", "fr"])),
        )
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent"
        )
        tools_decl = [
            {
                "functionDeclarations": [
                    {
                        "name": "search_products",
                        "description": "Search active in-stock store variants by colour, size, fit, category, and max_price_minor.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "query": {"type": "STRING"},
                                "colour": {"type": "STRING"},
                                "size": {"type": "STRING"},
                                "fit": {"type": "STRING"},
                                "max_price_minor": {"type": "INTEGER"},
                            },
                        },
                    },
                    {
                        "name": "get_policy",
                        "description": "Search approved store FAQs, size guides, shipping and return policies.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {"query": {"type": "STRING"}},
                            "required": ["query"],
                        },
                    },
                    {
                        "name": "update_cart",
                        "description": "Add, update, or remove a SKU in the shopper cart without reserving stock.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "sku": {"type": "STRING"},
                                "quantity": {"type": "INTEGER"},
                                "action": {"type": "STRING"},
                            },
                            "required": ["sku", "quantity"],
                        },
                    },
                    {
                        "name": "get_order_status",
                        "description": "Check status of an order belonging to the verified shopper at this store.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {"public_reference": {"type": "STRING"}},
                        },
                    },
                    {
                        "name": "request_handover",
                        "description": "Transfer conversation to human staff for complaints, returns, refunds, or unanswerable requests.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "reason": {"type": "STRING"},
                                "summary": {"type": "STRING"},
                                "linked_order_reference": {"type": "STRING"},
                                "open_return_for_order": {"type": "BOOLEAN"},
                            },
                            "required": ["reason", "summary"],
                        },
                    },
                ]
            }
        ]
        # Redact contact details from context before sending to external model (AI-03)
        safe_state = {
            "language": agent_state.get("language"),
            "chosen_sku": agent_state.get("chosen_sku"),
            "ordered_result_skus": [r.get("sku") for r in (agent_state.get("ordered_result_ids") or [])],
            "has_active_quote": bool(agent_state.get("active_quote_id")),
            "pending_checkout_field": agent_state.get("pending_checkout_field"),
        }
        payload = {
            "system_instruction": {"parts": [{"text": sys_prompt}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": f"State: {safe_state}\nShopper message: {user_text}"}],
                }
            ],
            "tools": tools_decl,
        }
        try:
            with httpx.Client(timeout=self.settings.llm_timeout_seconds) as client:
                resp = client.post(url, params={"key": self.settings.gemini_api_key}, json=payload)
                resp.raise_for_status()
                body = resp.json()
        except Exception as exc:
            # Explicit failure -> never pass off as demo response! Escalate to staff.
            return PlannedAction(
                intent="handover",
                language=lang,
                language_explicit=explicit_locked,
                error=f"gemini_call_failed: {type(exc).__name__}",
            )

        candidates = body.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        calls: list[tuple[str, dict[str, Any]]] = []
        text_reply: str | None = None
        for p in parts:
            if "functionCall" in p:
                fc = p["functionCall"]
                calls.append((fc["name"], fc.get("args") or {}))
            elif "text" in p:
                text_reply = p["text"]

        if calls:
            primary_tool = calls[0][0]
            intent_map = {
                "search_products": "product_search",
                "get_policy": "policy_lookup",
                "update_cart": "select_result",
                "get_order_status": "order_status",
                "request_handover": "handover",
            }
            return PlannedAction(
                intent=intent_map.get(primary_tool, "clarify"),
                language=lang,
                language_explicit=explicit_locked,
                tool_calls=calls[:4],
            )
        return PlannedAction(
            intent="clarify",
            language=lang,
            language_explicit=explicit_locked,
            direct_reply=text_reply,
        )


def get_llm_provider() -> LLMProvider:
    settings = get_settings()
    if settings.llm_provider == "gemini":
        return GeminiLLMProvider()
    return DeterministicOfflineProvider()
