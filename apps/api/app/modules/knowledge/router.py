from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.storage import ALLOWED_DOC_EXTENSIONS, get_file_storage
from app.models.entities import KnowledgeChunk, KnowledgeDocument
from app.modules.identity.deps import AuthContext, require_owner, require_tenant_member
from app.modules.knowledge.service import (
    chunk_text_sections,
    extract_pdf_chunks,
    search_approved_policies,
)
from app.schemas.api import KnowledgeDocumentOut, KnowledgeFaqCreateRequest, KnowledgeTestRequest

router = APIRouter(tags=["Knowledge Base & Testing"])


def _doc_to_out(db: Session, doc: KnowledgeDocument) -> KnowledgeDocumentOut:
    cnt = db.scalar(select(func.count(KnowledgeChunk.id)).where(KnowledgeChunk.document_id == doc.id)) or 0
    return KnowledgeDocumentOut(
        id=doc.id,
        title=doc.title,
        doc_type=doc.doc_type,
        version=doc.version,
        effective_date=doc.effective_date,
        status=doc.status,
        warning_message=doc.warning_message,
        chunk_count=int(cnt),
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


@router.get("/api/v1/knowledge/documents", response_model=list[KnowledgeDocumentOut])
def list_documents(
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[KnowledgeDocumentOut]:
    assert ctx.business is not None
    docs = list(
        db.scalars(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.business_id == ctx.business.id)
            .order_by(KnowledgeDocument.updated_at.desc())
        )
    )
    return [_doc_to_out(db, d) for d in docs]


@router.post("/api/v1/knowledge/faq", response_model=KnowledgeDocumentOut)
def create_faq_document(
    payload: KnowledgeFaqCreateRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> KnowledgeDocumentOut:
    assert ctx.business is not None
    max_ver = (
        db.scalar(
            select(func.coalesce(func.max(KnowledgeDocument.version), 0)).where(
                KnowledgeDocument.business_id == ctx.business.id,
                KnowledgeDocument.title == payload.title.strip(),
            )
        )
        or 0
    )
    version = int(max_ver) + 1
    doc = KnowledgeDocument(
        business_id=ctx.business.id,
        title=payload.title.strip(),
        doc_type=payload.doc_type,
        version=version,
        effective_date=payload.effective_date,
        status="published" if payload.publish else "draft",
        raw_text=payload.content,
        created_by=ctx.user.id,
    )
    db.add(doc)
    db.flush()

    chunks = chunk_text_sections(payload.content, page_number=1)
    for ch in chunks:
        db.add(
            KnowledgeChunk(
                business_id=ctx.business.id,
                document_id=doc.id,
                source_version=version,
                section_title=ch["section_title"],
                page_number=ch["page_number"],
                chunk_index=ch["chunk_index"],
                content=ch["content"],
            )
        )
    db.commit()
    return _doc_to_out(db, doc)


@router.post("/api/v1/knowledge/upload-pdf", response_model=KnowledgeDocumentOut)
async def upload_policy_pdf(
    title: str = Form(...),
    effective_date: str = Form(default="2026-01-01"),
    publish: bool = Form(default=False),
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> KnowledgeDocumentOut:
    """FR-12: Validate PDF type & size, extract text chunks with page references, flag unreadable scans."""
    assert ctx.business is not None
    raw_bytes = await file.read()
    storage = get_file_storage()
    try:
        storage_key = storage.save_bytes(
            business_id=ctx.business.id,
            filename=file.filename or "policy.pdf",
            content=raw_bytes,
            allowed_extensions=ALLOWED_DOC_EXTENSIONS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    is_pdf = (file.filename or "").lower().endswith(".pdf")
    if is_pdf:
        chunks, combined, unreadable = extract_pdf_chunks(raw_bytes)
    else:
        combined = raw_bytes.decode("utf-8", errors="ignore").strip()
        chunks = chunk_text_sections(combined, page_number=1) if combined else []
        unreadable = len(combined) < 20

    max_ver = (
        db.scalar(
            select(func.coalesce(func.max(KnowledgeDocument.version), 0)).where(
                KnowledgeDocument.business_id == ctx.business.id,
                KnowledgeDocument.title == title.strip(),
            )
        )
        or 0
    )
    version = int(max_ver) + 1
    doc_status = "needs_manual_entry" if unreadable else ("published" if publish else "draft")
    warning = (
        "PDF appears to be a scanned image with insufficient extractable text. Please enter policy text manually."
        if unreadable
        else None
    )

    doc = KnowledgeDocument(
        business_id=ctx.business.id,
        title=title.strip(),
        doc_type="policy_pdf" if is_pdf else "faq",
        version=version,
        effective_date=effective_date,
        status=doc_status,
        storage_key=storage_key,
        raw_text=combined,
        warning_message=warning,
        created_by=ctx.user.id,
    )
    db.add(doc)
    db.flush()
    for ch in chunks:
        db.add(
            KnowledgeChunk(
                business_id=ctx.business.id,
                document_id=doc.id,
                source_version=version,
                section_title=ch["section_title"],
                page_number=ch["page_number"],
                chunk_index=ch["chunk_index"],
                content=ch["content"],
            )
        )
    db.commit()
    return _doc_to_out(db, doc)


@router.get("/api/v1/knowledge/documents/{document_id}/download")
def download_document_file(
    document_id: str,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> Response:
    """Strictly tenant-scoped file download (verified by wrong-store file retrieval test)."""
    assert ctx.business is not None
    doc = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.business_id == ctx.business.id,
        )
    )
    if not doc or not doc.storage_key:
        raise HTTPException(status_code=404, detail="Document file not found")
    storage = get_file_storage()
    try:
        data = storage.read_bytes(business_id=ctx.business.id, storage_key=doc.storage_key)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Cross-tenant file access denied") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Stored file missing") from exc
    media_type = "application/pdf" if doc.storage_key.endswith(".pdf") else "text/plain"
    return Response(content=data, media_type=media_type)


@router.post("/api/v1/knowledge/documents/{document_id}/status", response_model=KnowledgeDocumentOut)
def change_document_status(
    document_id: str,
    new_status: str,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> KnowledgeDocumentOut:
    assert ctx.business is not None
    if new_status not in {"published", "retired", "draft"}:
        raise HTTPException(status_code=400, detail="Invalid status; must be published, retired, or draft")
    doc = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.business_id == ctx.business.id,
        )
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if new_status == "published" and doc.status == "needs_manual_entry":
        raise HTTPException(status_code=400, detail="Cannot publish unreadable scan without manual text entry")
    doc.status = new_status
    db.commit()
    return _doc_to_out(db, doc)


@router.post("/api/v1/knowledge/test")
def test_knowledge_retrieval(
    payload: KnowledgeTestRequest,
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> dict:
    """Sandbox test mode: searches approved policies without sending messages or modifying stock."""
    assert ctx.business is not None
    result = search_approved_policies(db, business=ctx.business, query=payload.query)
    return {
        "sandbox_mode": True,
        "external_sends_blocked": True,
        "stock_mutations_blocked": True,
        **result,
    }
