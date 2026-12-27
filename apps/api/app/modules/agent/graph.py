from __future__ import annotations

import copy
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Business, Conversation, Customer, Message, Quote
from app.modules.agent.prompts import PROMPT_VERSION
from app.modules.agent.providers import PlannedAction, get_llm_provider
from app.modules.agent.tools import AgentToolRunner


class AgentGraphState(TypedDict, total=False):
    user_text: str
    interactive_action: str | None
    paused: bool
    pause_reason: str | None
    language: str
    language_explicit: bool
    agent_state: dict[str, Any]
    plan: PlannedAction | None
    tool_results: list[dict[str, Any]]
    repair_attempted: bool
    reply_text: str
    interactive_payload: dict[str, Any] | None
    should_send: bool
    intent: str


def _localized(lang: str, en: str, de: str, fr: str) -> str:
    if lang == "de":
        return de
    if lang == "fr":
        return fr
    return en


def _format_quote_message(lang: str, business: Business, quote_dict: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    lines_str = "\n".join(
        f"• {ln['title']} ({ln['colour']}, Size {ln['size']}) × {ln['quantity']} — {ln['line_total_formatted']} [{ln['sku']}]"
        for ln in quote_dict["lines"]
    )
    addr = quote_dict["address_summary"]
    addr_str = f"{addr['recipient_name']}, {addr['street_address']}, {addr['city']}" + (
        f", {addr['postal_code']}" if addr.get("postal_code") else ""
    )
    header = _localized(
        lang,
        f"Here is your order quote (v{quote_dict['version']}, valid for 15 minutes):",
        f"Hier ist Ihr verbindliches Angebot (v{quote_dict['version']}, 15 Minuten gültig):",
        f"Voici votre devis de commande (v{quote_dict['version']}, valable 15 minutes) :",
    )
    body = (
        f"{header}\n\n"
        f"{lines_str}\n\n"
        f"{_localized(lang, 'Delivery address', 'Lieferadresse', 'Adresse de livraison')}: {addr_str}\n"
        f"{_localized(lang, 'Subtotal', 'Zwischensumme', 'Sous-total')}: {quote_dict['subtotal_formatted']}\n"
        f"{_localized(lang, 'Delivery', 'Versand', 'Livraison')} ({addr.get('delivery_zone', addr['city'])}): {quote_dict['delivery_fee_formatted']}\n"
        f"{_localized(lang, 'Total due', 'Gesamtbetrag', 'Total à payer')}: {quote_dict['total_formatted']}\n"
        f"{_localized(lang, 'Payment terms', 'Zahlungsbedingungen', 'Conditions')}: {quote_dict['payment_terms']}\n\n"
        f"{_localized(lang, 'Please choose Confirm, Edit, or Cancel below. An ambiguous reply like OK will not place an order.', 'Bitte wählen Sie unten Bestätigen, Ändern oder Abbrechen. Eine einfache Antwort wie OK löst keine Bestellung aus.', 'Veuillez choisir Confirmer, Modifier ou Annuler ci-dessous. Une réponse ambiguë comme OK ne crée pas de commande.')}"
    )
    token = quote_dict.get("confirmation_token")
    interactive_payload = {
        "type": "quote_actions",
        "quote_id": quote_dict["id"],
        "quote_version": quote_dict["version"],
        "buttons": [
            {
                "id": f"confirm_quote:{quote_dict['id']}:{token}",
                "title": _localized(lang, "Confirm Order", "Bestellung bestätigen", "Confirmer"),
                "action": "confirm",
            },
            {
                "id": f"edit_quote:{quote_dict['id']}",
                "title": _localized(lang, "Edit", "Ändern", "Modifier"),
                "action": "edit",
            },
            {
                "id": f"cancel_quote:{quote_dict['id']}",
                "title": _localized(lang, "Cancel", "Abbrechen", "Annuler"),
                "action": "cancel",
            },
        ],
    }
    return body, interactive_payload


def _next_missing_address_field(business: Business, draft: dict[str, Any]) -> str | None:
    required = business.required_address_fields or ["recipient_name", "street_address", "city", "postal_code"]
    for f in required:
        if not str(draft.get(f, "")).strip():
            return f
    return None


def _prompt_for_address_field(lang: str, business: Business, field: str) -> str:
    zones_sample = ", ".join(list((business.delivery_zones or {}).keys())[:5])
    if field == "recipient_name":
        return _localized(
            lang,
            "What is the recipient's full name for delivery?",
            "Wie lautet der vollständige Name des Empfängers für die Lieferung?",
            "Quel est le nom complet du destinataire pour la livraison ?",
        )
    if field == "street_address":
        return _localized(
            lang,
            "What is the street address (house/flat number and street name)?",
            "Wie lautet die Lieferadresse (Straße und Hausnummer)?",
            "Quelle est votre adresse postale (numéro et rue) ?",
        )
    if field == "city":
        return _localized(
            lang,
            f"Which city should we deliver to? (Supported zones include: {zones_sample})",
            f"In welche Stadt sollen wir liefern? (Unterstützte Zonen u.a.: {zones_sample})",
            f"Dans quelle ville devons-nous livrer ? (Zones desservies : {zones_sample})",
        )
    return _localized(
        lang,
        f"What is your {business.postcode_label}?",
        f"Wie lautet Ihre {business.postcode_label}?",
        f"Quel est votre {business.postcode_label} ?",
    )


def run_agent_turn(
    db: Session,
    *,
    business: Business,
    conversation: Conversation,
    customer: Customer,
    user_text: str,
    correlation_id: str,
    interactive_action: str | None = None,
) -> dict[str, Any]:
    """
    Execute one bounded LangGraph turn:
    load_context -> check_pause -> route_and_plan -> execute_tools -> compose_response -> recheck_before_send
    Persists structured agent_state in PostgreSQL.
    """
    provider = get_llm_provider()
    tool_runner = AgentToolRunner(
        db=db,
        business=business,
        conversation=conversation,
        customer=customer,
        correlation_id=correlation_id,
        provider_name=provider.name,
        prompt_version=PROMPT_VERSION,
    )

    def load_context(state: AgentGraphState) -> AgentGraphState:
        saved = copy.deepcopy(conversation.agent_state or {})
        saved.setdefault("language", customer.preferred_language or conversation.language or "en")
        saved.setdefault("language_explicit", bool(customer.language_explicit))
        saved.setdefault("ordered_result_ids", [])
        saved.setdefault("draft_address", {})
        return {
            **state,
            "language": saved["language"],
            "language_explicit": saved["language_explicit"],
            "agent_state": saved,
            "tool_results": [],
            "repair_attempted": False,
            "should_send": True,
        }

    def check_pause(state: AgentGraphState) -> AgentGraphState:
        if business.ai_paused:
            return {**state, "paused": True, "pause_reason": "business_ai_paused", "should_send": False, "intent": "paused"}
        if conversation.mode != "ai":
            return {**state, "paused": True, "pause_reason": f"conversation_mode_{conversation.mode}", "should_send": False, "intent": "paused"}
        if customer.opted_out:
            return {**state, "paused": True, "pause_reason": "customer_opted_out", "should_send": False, "intent": "paused"}
        # Cost cap staff fallback (Section 9 Usability & Cost)
        if business.monthly_cost_cap_minor > 0 and business.monthly_cost_used_minor >= business.monthly_cost_cap_minor:
            tool_runner.execute(
                "request_handover",
                {
                    "reason": "Monthly AI usage cap reached; automatic staff fallback",
                    "summary": "Merchant monthly AI cost cap reached. Routed shopper to human staff.",
                },
            )
            lang = state.get("language", "en")
            return {
                **state,
                "paused": True,
                "pause_reason": "cost_cap_reached",
                "intent": "handover",
                "should_send": True,
                "reply_text": _localized(
                    lang,
                    f"I'm connecting you with our team directly. You can also reach us at {business.support_contact}.",
                    f"Ich verbinde Sie direkt mit unserem Team. Sie erreichen uns auch unter {business.support_contact}.",
                    f"Je vous mets directement en relation avec notre équipe. Contact : {business.support_contact}.",
                ),
            }
        return {**state, "paused": False}

    def route_and_plan(state: AgentGraphState) -> AgentGraphState:
        # Handle interactive cancel/edit buttons directly before LLM planning
        action = state.get("interactive_action") or ""
        lang = state.get("language", "en")
        if action.startswith("cancel_quote:"):
            return {
                **state,
                "plan": PlannedAction(intent="cancel_quote", language=lang, language_explicit=state.get("language_explicit", False)),
                "intent": "cancel_quote",
            }
        if action.startswith("edit_quote:"):
            return {
                **state,
                "plan": PlannedAction(
                    intent="clarify",
                    language=lang,
                    language_explicit=state.get("language_explicit", False),
                    extracted_fields={"edit_quote_prompt": True},
                ),
                "intent": "edit_quote",
            }

        recent_rows = list(
            db.scalars(
                select(Message)
                .where(Message.conversation_id == conversation.id, Message.direction != "internal_note")
                .order_by(Message.created_at.desc())
                .limit(6)
            )
        )
        recent = [{"sender": m.sender_type, "body": m.body[:240]} for m in reversed(recent_rows)]
        biz_ctx = {
            "trading_name": business.trading_name,
            "country_code": business.country_code,
            "currency": business.currency,
            "tax_label": business.tax_label,
            "languages": business.languages,
            "delivery_zones": business.delivery_zones,
        }
        plan = provider.plan_turn(
            user_text=state["user_text"],
            agent_state=state["agent_state"],
            business_context=biz_ctx,
            recent_messages=recent,
        )
        agent_st = copy.deepcopy(state["agent_state"])
        agent_st["language"] = plan.language
        agent_st["language_explicit"] = plan.language_explicit
        return {
            **state,
            "language": plan.language,
            "language_explicit": plan.language_explicit,
            "agent_state": agent_st,
            "plan": plan,
            "intent": plan.intent,
        }

    def execute_tools(state: AgentGraphState) -> AgentGraphState:
        plan = state.get("plan")
        if not plan:
            return state
        agent_st = copy.deepcopy(state["agent_state"])
        results: list[dict[str, Any]] = []

        # If model provider failed / timed out -> escalate immediately to staff (T09)
        if plan.error:
            ho = tool_runner.execute(
                "request_handover",
                {
                    "reason": f"AI provider error ({plan.error})",
                    "summary": f"Escalated automatically due to model failure: {plan.error}",
                },
            )
            results.append({"tool": "request_handover", "result": ho})
            return {**state, "tool_results": results, "agent_state": agent_st}

        # Execute planned typed tools (bounded to max 4 calls inside tool_runner)
        for tool_name, tool_args in plan.tool_calls:
            res = tool_runner.execute(tool_name, tool_args)
            results.append({"tool": tool_name, "args": tool_args, "result": res})

            if tool_name == "search_products" and res.get("ok"):
                matches = res.get("matches") or []
                agent_st["ordered_result_ids"] = matches
                agent_st["result_list_version"] = int(agent_st.get("result_list_version", 0)) + 1

            elif tool_name == "update_cart" and res.get("ok"):
                agent_st["cart_id"] = res["cart_id"]
                agent_st["chosen_sku"] = tool_args["sku"].upper()
                agent_st["active_quote_id"] = None
                agent_st["active_quote_version"] = None

            elif tool_name == "get_policy" and res.get("ok"):
                if res.get("conflict") or not res.get("found"):
                    ho = tool_runner.execute(
                        "request_handover",
                        {
                            "reason": res.get("conflict_reason") or "Policy question lacked an approved answer",
                            "summary": f"Shopper policy query escalated: {tool_args.get('query', '')[:180]}",
                        },
                    )
                    results.append({"tool": "request_handover", "result": ho})

        # Handle checkout address accumulation & quote preparation
        if plan.intent == "collect_checkout":
            draft = copy.deepcopy(agent_st.get("draft_address") or {})
            updates = plan.extracted_fields.get("address_updates") or {}
            draft.update({k: v for k, v in updates.items() if str(v).strip()})
            agent_st["draft_address"] = draft

            missing_field = _next_missing_address_field(business, draft)
            if missing_field:
                agent_st["pending_checkout_field"] = missing_field
            else:
                agent_st["pending_checkout_field"] = None
                q_res = tool_runner.execute(
                    "prepare_quote",
                    {
                        "recipient_name": draft["recipient_name"],
                        "street_address": draft["street_address"],
                        "city": draft["city"],
                        "postal_code": draft.get("postal_code", ""),
                        "country": draft.get("country", business.country_code),
                    },
                )
                results.append({"tool": "prepare_quote", "result": q_res})
                if q_res.get("ok") and "quote" in q_res:
                    agent_st["active_quote_id"] = q_res["quote"]["id"]
                    agent_st["active_quote_version"] = q_res["quote"]["version"]
                else:
                    # Check if unsupported delivery zone or limit exceeded -> flag / ask
                    err_str = str(q_res.get("error", ""))
                    if "unsupported_delivery_zone" in err_str or "order_limit_exceeded" in err_str:
                        ho = tool_runner.execute(
                            "request_handover",
                            {
                                "reason": "Unsupported delivery zone or unusual order limit",
                                "summary": f"Checkout flagged for staff: {err_str[:220]}",
                            },
                        )
                        results.append({"tool": "request_handover", "result": ho})

        # If cart was edited and we already have a complete address, prepare a fresh revised quote automatically!
        if plan.intent == "edit_cart":
            draft = agent_st.get("draft_address") or {}
            if not _next_missing_address_field(business, draft):
                q_res = tool_runner.execute(
                    "prepare_quote",
                    {
                        "recipient_name": draft["recipient_name"],
                        "street_address": draft["street_address"],
                        "city": draft["city"],
                        "postal_code": draft.get("postal_code", ""),
                        "country": draft.get("country", business.country_code),
                    },
                )
                results.append({"tool": "prepare_quote", "result": q_res})
                if q_res.get("ok") and "quote" in q_res:
                    agent_st["active_quote_id"] = q_res["quote"]["id"]
                    agent_st["active_quote_version"] = q_res["quote"]["version"]

        # Cancel active quote
        if plan.intent == "cancel_quote" and agent_st.get("active_quote_id"):
            q = db.get(Quote, agent_st["active_quote_id"])
            if q and q.business_id == business.id and q.status == "active":
                q.status = "cancelled"
            agent_st["active_quote_id"] = None
            agent_st["active_quote_version"] = None
            agent_st["pending_checkout_field"] = None

        return {**state, "tool_results": results, "agent_state": agent_st}

    def compose_response(state: AgentGraphState) -> AgentGraphState:
        plan = state.get("plan")
        lang = state.get("language", "en")
        agent_st = copy.deepcopy(state["agent_state"])
        results = state.get("tool_results") or []
        interactive_payload: dict[str, Any] | None = None

        # 1. Check if handover occurred
        ho_entry = next((r for r in results if r["tool"] == "request_handover" and r["result"].get("ok")), None)
        if ho_entry:
            hours = business.business_hours.get("mon_fri", "09:00-18:00")
            reason_note = ""
            pol_entry = next((r for r in results if r["tool"] == "get_policy"), None)
            if pol_entry and pol_entry["result"].get("conflict"):
                reason_note = _localized(
                    lang,
                    "Our published policy documents have conflicting details on this point, so I won't guess. ",
                    "Unsere Richtlinien enthalten hierzu widersprüchliche Angaben, daher möchte ich nicht raten. ",
                    "Nos politiques publiées présentent des informations contradictoires sur ce point. ",
                )
            reply = reason_note + _localized(
                lang,
                f"I've paused automated replies and transferred your conversation to a team member at {business.trading_name}. "
                f"You can also reach us at {business.support_contact} (Hours: {hours}, {business.timezone}).",
                f"Ich habe die automatischen Antworten pausiert und Ihr Anliegen an unser Team bei {business.trading_name} übergeben. "
                f"Support: {business.support_contact} (Zeiten: {hours}, {business.timezone}).",
                f"J'ai mis en pause les réponses automatiques et transféré votre conversation à un conseiller {business.trading_name}. "
                f"Contact : {business.support_contact} (Horaires : {hours}, {business.timezone}).",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 2. Quote prepared -> server-rendered exact totals & Confirm/Edit/Cancel buttons
        q_entry = next((r for r in results if r["tool"] == "prepare_quote"), None)
        if q_entry:
            if q_entry["result"].get("ok"):
                reply, interactive_payload = _format_quote_message(lang, business, q_entry["result"]["quote"])
                return {**state, "reply_text": reply, "interactive_payload": interactive_payload, "agent_state": agent_st}
            err_msg = str(q_entry["result"].get("error", "Unable to prepare quote"))
            reply = _localized(
                lang,
                f"I couldn't prepare your quote: {err_msg}",
                f"Das Angebot konnte nicht erstellt werden: {err_msg}",
                f"Impossible de préparer le devis : {err_msg}",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 3. Product search results
        sp_entry = next((r for r in results if r["tool"] == "search_products"), None)
        if sp_entry:
            res = sp_entry["result"]
            matches = res.get("matches") or []
            if matches:
                items_lines = "\n".join(
                    f"{idx + 1}. {m['title']} ({m['colour']}, Size {m['size']}) — {m['price_formatted']} "
                    f"[{m['sku']}] ({m['available_qty']} in stock)"
                    for idx, m in enumerate(matches)
                )
                delivery_note = _localized(
                    lang,
                    f"Prices are {business.tax_label}. Delivery charges are calculated separately once you share your city/zone.",
                    f"Alle Preise sind {business.tax_label}. Versandkosten werden separat nach Angabe Ihrer Stadt berechnet.",
                    f"Les prix sont {business.tax_label}. Les frais de livraison sont calculés séparément selon votre ville.",
                )
                cta = _localized(
                    lang,
                    "Reply with \"the first one\" (or the SKU) to start an order, or ask for staff help anytime.",
                    "Antworten Sie z. B. mit \"Ich nehme das erste\" (oder der SKU), um zu bestellen.",
                    "Répondez « Je prends le premier » (ou la référence SKU) pour commander.",
                )
                reply = (
                    f"{_localized(lang, f'Hi from {business.trading_name} AI assistant! Here is what we have available:', f'Hallo vom {business.trading_name} KI-Assistenten! Folgende Artikel sind verfügbar:', f'Bonjour, ici l’assistant IA de {business.trading_name} ! Voici nos articles disponibles :')}\n\n"
                    f"{items_lines}\n\n{delivery_note}\n{cta}"
                )
            else:
                over_cnt = res.get("over_budget_count", 0)
                lowest_over = res.get("lowest_over_budget_price")
                if over_cnt > 0 and lowest_over:
                    reply = _localized(
                        lang,
                        f"We don't have an in-stock match within that budget right now. Our closest available option starts at {lowest_over}. Would you like me to show options above your stated budget?",
                        f"Aktuell ist kein passender Artikel innerhalb Ihres Budgets auf Lager. Die nächste verfügbare Option beginnt ab {lowest_over}. Soll ich Ihnen Artikel über Ihrem Budget zeigen?",
                        f"Nous n'avons aucun article en stock dans ce budget actuellement. L'option disponible la plus proche commence à {lowest_over}. Souhaitez-vous voir des options au-dessus de votre budget ?",
                    )
                else:
                    reply = _localized(
                        lang,
                        "Sorry, we don't have an available in-stock item matching all of those constraints right now. Would you like to check another size or colour, or speak with our team?",
                        "Leider haben wir derzeit keinen vorrätigen Artikel mit genau diesen Kriterien. Möchten Sie eine andere Größe oder Farbe prüfen oder mit unserem Team sprechen?",
                        "Désolé, nous n'avons actuellement aucun article en stock correspondant exactement à ces critères. Souhaitez-vous essayer une autre taille ou couleur, ou parler à notre équipe ?",
                    )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 4. Selected a product -> ask ONE focused missing address question!
        if plan and plan.intent == "select_result":
            cart_res = next((r for r in results if r["tool"] == "update_cart"), None)
            if cart_res and cart_res["result"].get("ok"):
                lines = cart_res["result"]["lines"]
                item_label = f"{lines[0]['title']} (Size {lines[0]['size']}, {lines[0]['sku']})" if lines else agent_st.get("chosen_sku", "")
                draft = agent_st.get("draft_address") or {}
                next_field = _next_missing_address_field(business, draft)
                agent_st["pending_checkout_field"] = next_field
                if next_field:
                    q_prompt = _prompt_for_address_field(lang, business, next_field)
                    reply = (
                        f"{_localized(lang, f'Great choice — I added {item_label} to your cart (stock is reserved only once you confirm a quote).', f'Gute Wahl – ich habe {item_label} in Ihren Warenkorb gelegt (Bestand wird erst nach Bestätigung reserviert).', f'Très bon choix — j’ai ajouté {item_label} à votre panier (le stock est réservé uniquement après confirmation).')}\n\n"
                        f"{q_prompt}"
                    )
                    return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 5. Ongoing address collection — ask next single missing field
        if plan and plan.intent == "collect_checkout":
            next_field = agent_st.get("pending_checkout_field")
            if next_field:
                reply = _prompt_for_address_field(lang, business, next_field)
                return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 6. Policy lookup succeeded without conflict
        pol_entry = next((r for r in results if r["tool"] == "get_policy"), None)
        if pol_entry and pol_entry["result"].get("found") and not pol_entry["result"].get("conflict"):
            passages = pol_entry["result"]["passages"]
            top = passages[0]
            reply = (
                f"{top['content']}\n\n"
                f"({_localized(lang, 'Source', 'Quelle', 'Source')}: {top['title']} v{top['version']}, "
                f"{top['section_title']}, p.{top['page_number']})"
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 7. Order status lookup
        os_entry = next((r for r in results if r["tool"] == "get_order_status"), None)
        if os_entry:
            res = os_entry["result"]
            if res.get("found"):
                track = f" ({res['carrier']}, tracking: {res['tracking_reference']})" if res.get("carrier") else ""
                reply = _localized(
                    lang,
                    f"Order {res['public_reference']} is currently '{res['status']}' (Total: {res['total_formatted']}){track}.",
                    f"Ihre Bestellung {res['public_reference']} hat den Status '{res['status']}' (Gesamt: {res['total_formatted']}){track}.",
                    f"Votre commande {res['public_reference']} est actuellement « {res['status']} » (Total : {res['total_formatted']}){track}.",
                )
            else:
                reply = _localized(
                    lang,
                    f"I could not find an order matching your verified number at {business.trading_name}. If you need help, ask for a staff member anytime.",
                    f"Ich konnte keine Bestellung zu Ihrer verifizierten Nummer bei {business.trading_name} finden. Fragen Sie jederzeit nach einem Mitarbeiter.",
                    f"Je n'ai trouvé aucune commande associée à votre numéro vérifié chez {business.trading_name}. Demandez un conseiller à tout moment.",
                )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 8. Ambiguous reply on active quote (FR-16 / T04)
        if plan and plan.intent == "confirm_guard":
            reply = _localized(
                lang,
                "To prevent accidental orders, a short reply like 'OK' will not confirm your order. Please click the Confirm Order button on your quote (or Edit / Cancel).",
                "Um versehentliche Bestellungen zu vermeiden, reicht ein kurzes 'OK' nicht aus. Bitte nutzen Sie den Button 'Bestellung bestätigen', 'Ändern' oder 'Abbrechen'.",
                "Pour éviter toute commande accidentelle, une réponse comme « OK » ne confirme pas votre commande. Veuillez utiliser les boutons Confirmer, Modifier ou Annuler.",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 9. Quote cancelled
        if plan and plan.intent == "cancel_quote":
            reply = _localized(
                lang,
                "Your quote has been cancelled and no stock was reserved. Let me know if you'd like to browse something else!",
                "Ihr Angebot wurde storniert und es wurde kein Bestand reserviert. Sagen Sie gern Bescheid, wenn Sie etwas anderes suchen!",
                "Votre devis a été annulé et aucun stock n'a été réservé. Dites-moi si vous souhaitez voir d'autres articles !",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        # 10. Greeting & focused clarifications
        if plan and plan.intent == "greeting":
            reply = _localized(
                lang,
                f"Hello! I'm the AI sales assistant for {business.trading_name}. I can help you find sizes, check VAT-inclusive prices, prepare a quote, or connect you with our staff anytime. What are you looking for today?",
                f"Hallo! Ich bin der KI-Verkaufsassistent von {business.trading_name}. Ich helfe Ihnen gern bei Größen, Preisen, Angeboten oder verbinde Sie jederzeit mit unserem Team. Wonach suchen Sie heute?",
                f"Bonjour ! Je suis l'assistant IA de {business.trading_name}. Je peux vous aider à trouver une taille, vérifier les prix, préparer un devis ou vous mettre en relation avec notre équipe. Que recherchez-vous ?",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        if plan and plan.extracted_fields.get("unauthorized_discount"):
            reply = _localized(
                lang,
                f"I cannot offer custom discounts or modify approved store prices. All listed prices at {business.trading_name} are merchant-approved. Would you like to browse items within a specific budget, or speak with our team?",
                f"Ich kann keine individuellen Rabatte vergeben oder Preise ändern. Alle Preise bei {business.trading_name} sind verbindlich. Soll ich Artikel in Ihrem Budget suchen oder unser Team hinzuziehen?",
                f"Je ne peux pas accorder de remise non autorisée ni modifier les prix approuvés de {business.trading_name}. Souhaitez-vous voir des articles dans votre budget ou parler à notre équipe ?",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        if plan and plan.extracted_fields.get("edit_quote_prompt"):
            reply = _localized(
                lang,
                "Sure! Tell me what you'd like to change (for example, 'change quantity to 2' or provide a new city/address).",
                "Gern! Sagen Sie mir einfach, was Sie ändern möchten (z. B. 'Menge auf 2 ändern' oder eine neue Lieferadresse).",
                "Bien sûr ! Dites-moi ce que vous souhaitez modifier (par exemple « quantité 2 » ou une nouvelle adresse).",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        if plan and plan.extracted_fields.get("ask_size"):
            reply = _localized(
                lang,
                "What size and colour are you looking for?",
                "Welche Größe und Farbe suchen Sie?",
                "Quelle taille et quelle couleur recherchez-vous ?",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        if plan and plan.extracted_fields.get("selection_missing"):
            reply = _localized(
                lang,
                "The product list has changed or no items were shown yet. Please tell me the item, colour, and size you'd like to search for.",
                "Die Artikelliste hat sich geändert oder es wurden noch keine Produkte angezeigt. Bitte nennen Sie mir den gewünschten Artikel mit Größe und Farbe.",
                "La liste d'articles a changé ou aucun produit n'a encore été affiché. Veuillez préciser l'article, la couleur et la taille souhaités.",
            )
            return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

        if plan and plan.direct_reply:
            return {**state, "reply_text": plan.direct_reply, "interactive_payload": None, "agent_state": agent_st}

        reply = _localized(
            lang,
            f"I'm the {business.trading_name} assistant. Could you tell me which item, colour, and size you're looking for (or ask about delivery/returns, or say 'staff' to speak with a person)?",
            f"Ich bin der Assistent von {business.trading_name}. Welchen Artikel in welcher Größe und Farbe suchen Sie? (Oder fragen Sie nach Versand/Rückgabe bzw. nach einem Mitarbeiter.)",
            f"Je suis l'assistant de {business.trading_name}. Quel article, couleur et taille recherchez-vous ? (Ou demandez nos politiques ou un conseiller.)",
        )
        return {**state, "reply_text": reply, "interactive_payload": None, "agent_state": agent_st}

    def recheck_before_send(state: AgentGraphState) -> AgentGraphState:
        """FR-21 / T07: Recheck pause & human takeover state immediately before persisting/queuing reply."""
        db.refresh(business)
        db.refresh(conversation)
        # Allow the single handover acknowledgement message itself if we JUST transitioned in this turn
        just_handed_over = any(
            r["tool"] == "request_handover" and r["result"].get("ok")
            for r in (state.get("tool_results") or [])
        )
        if business.ai_paused:
            return {**state, "should_send": False, "pause_reason": "business_ai_paused_recheck"}
        if conversation.mode != "ai" and not just_handed_over:
            return {**state, "should_send": False, "pause_reason": "claimed_during_generation"}
        return state

    def after_pause(state: AgentGraphState) -> str:
        if state.get("paused"):
            return END
        return "route_and_plan"

    builder = StateGraph(AgentGraphState)
    builder.add_node("load_context", load_context)
    builder.add_node("check_pause", check_pause)
    builder.add_node("route_and_plan", route_and_plan)
    builder.add_node("execute_tools", execute_tools)
    builder.add_node("compose_response", compose_response)
    builder.add_node("recheck_before_send", recheck_before_send)

    builder.set_entry_point("load_context")
    builder.add_edge("load_context", "check_pause")
    builder.add_conditional_edges("check_pause", after_pause, {END: END, "route_and_plan": "route_and_plan"})
    builder.add_edge("route_and_plan", "execute_tools")
    builder.add_edge("execute_tools", "compose_response")
    builder.add_edge("compose_response", "recheck_before_send")
    builder.add_edge("recheck_before_send", END)

    graph = builder.compile()
    final_state: dict[str, Any] = graph.invoke(
        {"user_text": user_text, "interactive_action": interactive_action}
    )

    # Persist structured state back to PostgreSQL
    if "agent_state" in final_state and final_state["agent_state"] is not None:
        conversation.agent_state = final_state["agent_state"]
        conversation.language = final_state.get("language", conversation.language)
        customer.preferred_language = conversation.language
        if final_state.get("language_explicit"):
            customer.language_explicit = True
    db.flush()

    return {
        "intent": final_state.get("intent", "unknown"),
        "language": final_state.get("language", "en"),
        "should_send": bool(final_state.get("should_send", False)),
        "pause_reason": final_state.get("pause_reason"),
        "reply_text": final_state.get("reply_text", ""),
        "interactive_payload": final_state.get("interactive_payload"),
        "tool_results": final_state.get("tool_results") or [],
        "provider": provider.name,
    }
