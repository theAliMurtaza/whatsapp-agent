from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.core.security import utcnow
from app.models.entities import Product, StockMovement, Variant
from app.modules.catalog.service import commit_csv_import, preview_csv_import, serialize_variant
from app.modules.identity.deps import (
    AuthContext,
    record_audit,
    require_owner,
    require_tenant_member,
)
from app.schemas.api import (
    CsvImportCommitRequest,
    CsvImportPreviewResponse,
    StockAdjustRequest,
    StockMovementOut,
    VariantCreateRequest,
    VariantOut,
    VariantUpdateRequest,
)

router = APIRouter(tags=["Catalog & Inventory"])


@router.get("/api/v1/catalog/variants", response_model=list[VariantOut])
def list_variants(
    search: str | None = Query(default=None, max_length=120),
    include_archived: bool = False,
    low_stock_only: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[VariantOut]:
    assert ctx.business is not None
    stmt = (
        select(Variant)
        .join(Product, Product.id == Variant.product_id)
        .options(joinedload(Variant.product))
        .where(Variant.business_id == ctx.business.id)
    )
    if not include_archived:
        stmt = stmt.where(Variant.archived_at.is_(None))
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Variant.sku.ilike(term),
                Product.title.ilike(term),
                Variant.colour.ilike(term),
                Variant.size.ilike(term),
                Product.category.ilike(term),
            )
        )
    if low_stock_only:
        stmt = stmt.where((Variant.on_hand_qty - Variant.reserved_qty) <= Variant.low_stock_threshold)
    stmt = stmt.order_by(Variant.sku).limit(limit).offset(offset)
    variants = list(db.scalars(stmt).unique())
    return [serialize_variant(v) for v in variants]


@router.post("/api/v1/catalog/variants", response_model=VariantOut)
def create_variant(
    payload: VariantCreateRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> VariantOut:
    assert ctx.business is not None
    sku = payload.sku.strip().upper()
    existing = db.scalar(select(Variant).where(Variant.business_id == ctx.business.id, Variant.sku == sku))
    if existing:
        raise HTTPException(status_code=409, detail=f"SKU '{sku}' already exists in this store")

    product = db.scalar(
        select(Product).where(Product.business_id == ctx.business.id, Product.title == payload.title.strip())
    )
    if not product:
        product = Product(
            business_id=ctx.business.id,
            title=payload.title.strip(),
            category=payload.category.strip(),
            fit=payload.fit,
            material=payload.material,
            aliases=payload.aliases,
            image_url=payload.image_url,
            is_active=payload.is_active,
        )
        db.add(product)
        db.flush()

    variant = Variant(
        business_id=ctx.business.id,
        product_id=product.id,
        sku=sku,
        colour=payload.colour.strip(),
        size=payload.size.strip().upper(),
        price_minor=payload.price_minor,
        currency=ctx.business.currency,
        on_hand_qty=payload.on_hand_qty,
        reserved_qty=0,
        low_stock_threshold=payload.low_stock_threshold,
        is_active=payload.is_active,
    )
    db.add(variant)
    db.flush()
    db.add(
        StockMovement(
            business_id=ctx.business.id,
            variant_id=variant.id,
            movement_type="manual_adjustment",
            delta_on_hand=payload.on_hand_qty,
            delta_reserved=0,
            reason="Initial variant creation",
            actor_user_id=ctx.user.id,
        )
    )
    db.flush()
    variant.product = product
    out = serialize_variant(variant)
    db.commit()
    return out


@router.patch("/api/v1/catalog/variants/{variant_id}", response_model=VariantOut)
def update_variant(
    variant_id: str,
    payload: VariantUpdateRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> VariantOut:
    assert ctx.business is not None
    variant = db.scalar(
        select(Variant)
        .options(joinedload(Variant.product))
        .where(Variant.id == variant_id, Variant.business_id == ctx.business.id)
    )
    if not variant:
        raise HTTPException(status_code=404, detail="Variant not found")

    data = payload.model_dump(exclude_unset=True)
    for k in ("colour", "size", "price_minor", "low_stock_threshold", "is_active"):
        if k in data:
            setattr(variant, k, data[k])
    for k in ("title", "category", "fit", "material", "aliases", "image_url"):
        if k in data:
            setattr(variant.product, k, data[k])
    record_audit(
        db,
        business_id=ctx.business.id,
        actor_user_id=ctx.user.id,
        action="catalog.variant_updated",
        entity_type="variant",
        entity_id=variant.id,
        details={"sku": variant.sku, "fields": sorted(data.keys())},
    )
    db.commit()
    return serialize_variant(variant)


@router.post("/api/v1/catalog/variants/{variant_id}/archive", response_model=VariantOut)
def archive_variant(
    variant_id: str,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> VariantOut:
    """FR-06: Archive a variant while preserving historical order lines."""
    assert ctx.business is not None
    variant = db.scalar(
        select(Variant)
        .options(joinedload(Variant.product))
        .where(Variant.id == variant_id, Variant.business_id == ctx.business.id)
    )
    if not variant:
        raise HTTPException(status_code=404, detail="Variant not found")
    variant.is_active = False
    variant.archived_at = utcnow()
    db.commit()
    return serialize_variant(variant)


@router.post("/api/v1/catalog/variants/{variant_id}/stock", response_model=VariantOut)
def adjust_stock(
    variant_id: str,
    payload: StockAdjustRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> VariantOut:
    """FR-08: Record every stock adjustment with reason, actor, and time; enforce on_hand >= reserved."""
    assert ctx.business is not None
    variant = db.scalar(
        select(Variant)
        .options(joinedload(Variant.product))
        .where(Variant.id == variant_id, Variant.business_id == ctx.business.id)
        .with_for_update(of=Variant)
    )
    if not variant:
        raise HTTPException(status_code=404, detail="Variant not found")

    new_on_hand = variant.on_hand_qty + payload.delta_on_hand
    if new_on_hand < variant.reserved_qty:
        raise HTTPException(
            status_code=400,
            detail=f"On-hand stock ({new_on_hand}) cannot fall below reserved units ({variant.reserved_qty})",
        )
    variant.on_hand_qty = new_on_hand
    if variant.available_qty > variant.low_stock_threshold:
        variant.low_stock_alerted = False

    db.add(
        StockMovement(
            business_id=ctx.business.id,
            variant_id=variant.id,
            movement_type="manual_adjustment",
            delta_on_hand=payload.delta_on_hand,
            delta_reserved=0,
            reason=payload.reason,
            actor_user_id=ctx.user.id,
        )
    )
    db.commit()
    return serialize_variant(variant)


@router.get("/api/v1/catalog/stock-movements", response_model=list[StockMovementOut])
def list_stock_movements(
    variant_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    ctx: AuthContext = Depends(require_tenant_member),
    db: Session = Depends(get_db),
) -> list[StockMovementOut]:
    assert ctx.business is not None
    stmt = select(StockMovement).where(StockMovement.business_id == ctx.business.id)
    if variant_id:
        stmt = stmt.where(StockMovement.variant_id == variant_id)
    stmt = stmt.order_by(StockMovement.created_at.desc()).limit(limit)
    rows = list(db.scalars(stmt))
    return [StockMovementOut.model_validate(m) for m in rows]


@router.post("/api/v1/catalog/import/preview", response_model=CsvImportPreviewResponse)
async def csv_import_preview(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> CsvImportPreviewResponse:
    assert ctx.business is not None
    raw = await file.read()
    try:
        csv_text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="CSV file must be UTF-8 encoded") from exc
    return preview_csv_import(db, ctx.business, csv_text)


@router.post("/api/v1/catalog/import")
def csv_import_commit(
    payload: CsvImportCommitRequest,
    ctx: AuthContext = Depends(require_owner),
    db: Session = Depends(get_db),
) -> dict:
    assert ctx.business is not None
    return commit_csv_import(
        db=db,
        business=ctx.business,
        actor_user_id=ctx.user.id,
        csv_content=payload.csv_content,
        validation_token=payload.validation_token,
        file_digest=payload.file_digest,
    )
