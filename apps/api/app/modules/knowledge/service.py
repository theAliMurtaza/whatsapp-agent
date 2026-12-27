from __future__ import annotations

import io
import re
from typing import Any

from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.entities import Business, KnowledgeChunk, KnowledgeDocument

STOPWORDS = {
    "the", "and", "for", "with", "what", "how", "can", "you", "your", "are", "this", "that",
    "have", "does", "from", "into", "about", "und", "der", "die", "das", "ich", "wie", "kann",
    "est", "les", "des", "pour", "avec", "vous", "une", "que",
}


def chunk_text_sections(text: str, page_number: int = 1) -> list[dict[str, Any]]:
    """Split text into structured chunks preserving headings/sections and page numbers."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
    chunks: list[dict[str, Any]] = []
    current_section = "General"
    idx = 0
    for block in blocks:
        lines = block.splitlines()
        if len(lines) == 1 and (lines[0].startswith("#") or lines[0].endswith(":") or len(lines[0]) < 60):
            current_section = lines[0].lstrip("#").rstrip(":").strip() or current_section
            continue
        if lines[0].startswith("#"):
            current_section = lines[0].lstrip("#").strip()
            body = "\n".join(lines[1:]).strip()
        else:
            body = block
        if body:
            chunks.append(
                {
                    "section_title": current_section[:200],
                    "page_number": page_number,
                    "chunk_index": idx,
                    "content": body,
                }
            )
            idx += 1
    if not chunks and text.strip():
        chunks.append(
            {
                "section_title": "General",
                "page_number": page_number,
                "chunk_index": 0,
                "content": text.strip(),
            }
        )
    return chunks


def extract_pdf_chunks(pdf_bytes: bytes) -> tuple[list[dict[str, Any]], str, bool]:
    """
    Extract text-based PDF pages into chunks.
    Flags unreadable / image-only scans for manual entry (FR-12).
    Returns (chunks, combined_text, is_unreadable_scan).
    """
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception:
        return [], "", True

    all_chunks: list[dict[str, Any]] = []
    texts: list[str] = []
    for page_num, page in enumerate(reader.pages, start=1):
        extracted = (page.extract_text() or "").strip()
        if extracted:
            texts.append(extracted)
            all_chunks.extend(chunk_text_sections(extracted, page_number=page_num))

    combined = "\n\n".join(texts).strip()
    is_unreadable = len(combined) < 20
    return all_chunks, combined, is_unreadable


def expand_query_tokens(query: str, business: Business) -> set[str]:
    """Normalize query terms and expand policy/FAQ international synonyms (EN/DE/FR)."""
    raw_tokens = re.findall(r"[a-zA-Z0-9äöüßéèêàç]+", query.lower())
    tokens = {t for t in raw_tokens if len(t) >= 2 and t not in STOPWORDS}
    # Built-in international retail policy synonyms (EN / DE / FR)
    builtin_synonyms = {
        "return": {"returns", "refund", "exchange", "rückgabe", "rückgaberecht", "widerruf", "umtausch", "retour", "remboursement", "échange"},
        "returns": {"return", "refund", "exchange", "rückgabe", "rückgaberecht", "widerruf", "retour"},
        "rückgaberecht": {"return", "returns", "exchange", "widerruf"},
        "refund": {"return", "returns", "widerruf", "remboursement"},
        "exchange": {"return", "returns", "umtausch", "échange"},
        "shipping": {"delivery", "courier", "dispatch", "versand", "versandzeit", "lieferung", "lieferzeit", "lieferzeiten", "livraison", "expédition"},
        "delivery": {"shipping", "courier", "versand", "versandzeit", "lieferung", "lieferzeit", "livraison"},
        "lieferzeit": {"shipping", "delivery", "working", "days"},
        "versandzeit": {"shipping", "delivery", "working", "days"},
        "size": {"sizing", "measurement", "measurements", "fit", "größe", "grösse", "größentabelle", "taille", "guide"},
        "größentabelle": {"size", "measurements", "chest", "length", "oversized"},
        "wash": {"care", "instructions", "laundry", "machine", "30c", "pflege", "waschen", "lavage", "entretien"},
        "waschen": {"care", "instructions", "wash", "machine", "30c"},
        "pflege": {"care", "instructions", "wash", "machine", "30c"},
        "lavage": {"care", "instructions", "wash", "machine", "30c"},
        "entretien": {"care", "instructions", "wash", "machine", "30c"},
        "care": {"wash", "instructions", "machine", "30c", "laundry", "pflege", "lavage"},
        "retour": {"return", "returns", "exchange", "remboursement"},
        "livraison": {"delivery", "shipping", "working", "days"},
        "rückgabe": {"return", "returns", "widerruf", "exchange"},
        "widerruf": {"return", "returns", "refund", "rückgabe"},
        "versand": {"shipping", "delivery", "lieferung", "lieferzeiten"},
    }
    expanded = set(tokens)
    for t in list(tokens):
        if t in builtin_synonyms:
            expanded.update(builtin_synonyms[t])
    return expanded


def _detect_policy_conflict(passages: list[dict[str, Any]]) -> tuple[bool, str | None]:
    """Detect conflicting numeric return/shipping windows across approved passages (FR-12 / T03)."""
    if len(passages) < 2:
        return False, None
    day_windows: dict[str, set[int]] = {}
    for p in passages:
        text_lower = p["content"].lower()
        if any(k in text_lower for k in ("return", "exchange", "widerruf", "rückgabe", "retour", "refund")):
            matches = re.findall(r"(\d+)\s*(?:day|days|tage|tagen|tägig|jours)", text_lower)
            for m in matches:
                day_windows.setdefault("return_days", set()).add(int(m))
        if "no returns" in text_lower or "final sale" in text_lower:
            day_windows.setdefault("return_policy_polarity", set()).add(0)
        elif any(k in text_lower for k in ("may be returned", "return within", "widerrufsrecht", "retourn")):
            day_windows.setdefault("return_policy_polarity", set()).add(1)

    if len(day_windows.get("return_days", set())) > 1:
        vals = sorted(day_windows["return_days"])
        return True, f"Conflicting return windows found across published policies ({vals} days)."
    if len(day_windows.get("return_policy_polarity", set())) > 1:
        return True, "Conflicting return eligibility rules found across published policies."
    return False, None


def search_approved_policies(
    db: Session,
    *,
    business: Business,
    query: str,
    limit: int = 4,
) -> dict[str, Any]:
    """
    FR-12: Search ONLY published current content for the active business.
    Returns matched chunks with source title, version, effective_date, section, page, plus conflict flag.
    """
    tokens = expand_query_tokens(query, business)
    rows = list(
        db.scalars(
            select(KnowledgeChunk)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .options(joinedload(KnowledgeChunk.document))
            .where(
                KnowledgeChunk.business_id == business.id,
                KnowledgeDocument.business_id == business.id,
                KnowledgeDocument.status == "published",
            )
        ).unique()
    )

    scored: list[tuple[int, KnowledgeChunk]] = []
    for chunk in rows:
        haystack = f"{chunk.document.title} {chunk.section_title} {chunk.content}".lower()
        sec_low = chunk.section_title.lower()
        score = sum(4 if t in sec_low else 1 for t in tokens if t in haystack)
        if score > 0:
            scored.append((score, chunk))

    scored.sort(key=lambda pair: (-pair[0], pair[1].document.version * -1, pair[1].chunk_index))
    top = scored[:limit]
    passages = [
        {
            "document_id": ch.document_id,
            "title": ch.document.title,
            "version": ch.source_version,
            "effective_date": ch.document.effective_date,
            "section_title": ch.section_title,
            "page_number": ch.page_number,
            "content": ch.content,
            "score": sc,
        }
        for sc, ch in top
    ]
    conflict, conflict_reason = _detect_policy_conflict(passages)
    return {
        "query": query,
        "found": len(passages) > 0,
        "conflict": conflict,
        "conflict_reason": conflict_reason,
        "passages": passages,
    }
