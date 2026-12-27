from __future__ import annotations

import csv
import hashlib
import hmac
import io
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.money import format_money, major_to_minor
from app.models.entities import Business, Product, StockMovement, Variant
from app.schemas.api import CsvImportPreviewResponse, CsvRowError, VariantOut

REQUIRED_CSV_COLUMNS = {"sku", "title", "colour", "size", "price_major", "on_hand_qty"}


def serialize_variant(variant: Variant) -> VariantOut:
    return VariantOut(
        id=variant.id,
        product_id=variant.product_id,
        sku=variant.sku,
        title=variant.product.title,
        category=variant.product.category,
        colour=variant.colour,
        size=variant.size,
        fit=variant.product.fit,
        material=variant.product.material,
        aliases=variant.product.aliases or [],
        image_url=variant.product.image_url,
        price_minor=variant.price_minor,
        price_formatted=format_money(variant.price_minor, variant.currency),
        currency=variant.currency,
        on_hand_qty=variant.on_hand_qty,
        reserved_qty=variant.reserved_qty,
        available_qty=variant.available_qty,
        low_stock_threshold=variant.low_stock_threshold,
        is_active=variant.is_active and variant.product.is_active,
        archived_at=variant.archived_at,
    )


def compute_csv_digest(csv_content: str) -> str:
    return hashlib.sha256(csv_content.encode("utf-8")).hexdigest()


def sign_csv_validation_token(business_id: str, file_digest: str) -> str:
    secret = get_settings().secret_key.encode("utf-8")
    msg = f"csv_import:{business_id}:{file_digest}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def preview_csv_import(db: Session, business: Business, csv_content: str) -> CsvImportPreviewResponse:
    """FR-07 / T02: Validate entire CSV batch, reporting exact row numbers for errors, duplicate SKUs, negative stock, invalid prices, or stock below reserved."""
    file_digest = compute_csv_digest(csv_content)
    reader = csv.DictReader(io.StringIO(csv_content.strip()))
    fieldnames = {f.strip() for f in (reader.fieldnames or []) if f}

    errors: list[CsvRowError] = []
    missing_cols = REQUIRED_CSV_COLUMNS - fieldnames
    if missing_cols:
        errors.append(
            CsvRowError(
                row_number=1,
                error=f"Missing required CSV headers: {', '.join(sorted(missing_cols))}",
            )
        )
        return CsvImportPreviewResponse(
            valid=False,
            validation_token=None,
            file_digest=file_digest,
            total_rows=0,
            create_count=0,
            update_count=0,
            errors=errors,
            preview_rows=[],
        )

    existing_variants = {
        v.sku.upper(): v
        for v in db.scalars(
            select(Variant).where(Variant.business_id == business.id).options(joinedload(Variant.product))
        )
    }

    parsed_rows: list[dict[str, Any]] = []
    seen_skus: dict[str, list[int]] = {}

    for row_num, raw_row in enumerate(reader, start=2):
        row = {k.strip(): (v.strip() if v is not None else "") for k, v in raw_row.items() if k}
        sku = row.get("sku", "").upper()
        title = row.get("title", "")
        colour = row.get("colour", "")
        size = row.get("size", "")
        price_str = row.get("price_major", "")
        qty_str = row.get("on_hand_qty", "")

        row_errors: list[str] = []
        if not sku:
            row_errors.append("Missing required field: sku")
        if not title:
            row_errors.append("Missing required field: title")
        if not colour:
            row_errors.append("Missing required field: colour")
        if not size:
            row_errors.append("Missing required field: size")

        price_minor: int | None = None
        if not price_str:
            row_errors.append("Missing required field: price_major")
        else:
            try:
                price_minor = major_to_minor(price_str, business.currency)
                if price_minor < 0:
                    row_errors.append("Invalid price: cannot be negative")
            except Exception:
                row_errors.append(f"Invalid price_major '{price_str}'")

        on_hand_qty: int | None = None
        if not qty_str:
            row_errors.append("Missing required field: on_hand_qty")
        else:
            try:
                on_hand_qty = int(qty_str)
                if on_hand_qty < 0:
                    row_errors.append("Negative stock quantity is not allowed")
            except ValueError:
                row_errors.append(f"Invalid integer on_hand_qty '{qty_str}'")

        if sku:
            seen_skus.setdefault(sku, []).append(row_num)
            existing = existing_variants.get(sku)
            if existing and on_hand_qty is not None and on_hand_qty < existing.reserved_qty:
                row_errors.append(
                    f"Stock {on_hand_qty} cannot fall below currently reserved units ({existing.reserved_qty})"
                )

        for err in row_errors:
            errors.append(CsvRowError(row_number=row_num, sku=sku or None, error=err))

        aliases_raw = row.get("aliases", "")
        aliases = [a.strip() for a in aliases_raw.split("|") if a.strip()] if aliases_raw else []
        low_thresh_str = row.get("low_stock_threshold", "2") or "2"
        try:
            low_thresh = max(0, int(low_thresh_str))
        except ValueError:
            low_thresh = 2
        is_active = row.get("is_active", "true").lower() not in {"false", "0", "no"}

        parsed_rows.append(
            {
                "row_number": row_num,
                "sku": sku,
                "title": title,
                "category": row.get("category") or "Apparel",
                "colour": colour,
                "size": size,
                "price_minor": price_minor,
                "price_formatted": format_money(price_minor, business.currency) if price_minor is not None else "",
                "on_hand_qty": on_hand_qty,
                "fit": row.get("fit") or None,
                "material": row.get("material") or None,
                "aliases": aliases,
                "low_stock_threshold": low_thresh,
                "is_active": is_active,
                "action": "update" if sku in existing_variants else "create",
                "preserved_reserved_qty": existing_variants[sku].reserved_qty if sku in existing_variants else 0,
            }
        )

    # Report EVERY row number involved in duplicate SKUs (T02)
    for sku, row_nums in seen_skus.items():
        if len(row_nums) > 1:
            for rn in row_nums:
                errors.append(
                    CsvRowError(
                        row_number=rn,
                        sku=sku,
                        error=f"Duplicate SKU '{sku}' appears on rows {', '.join(str(x) for x in row_nums)}",
                    )
                )

    errors.sort(key=lambda e: e.row_number)
    valid = len(errors) == 0 and len(parsed_rows) > 0
    if len(parsed_rows) == 0 and not errors:
        errors.append(CsvRowError(row_number=1, error="CSV file contains no product rows"))

    create_count = sum(1 for r in parsed_rows if r["action"] == "create")
    update_count = sum(1 for r in parsed_rows if r["action"] == "update")
    token = sign_csv_validation_token(business.id, file_digest) if valid else None

    return CsvImportPreviewResponse(
        valid=valid,
        validation_token=token,
        file_digest=file_digest,
        total_rows=len(parsed_rows),
        create_count=create_count,
        update_count=update_count,
        errors=errors,
        preview_rows=parsed_rows,
    )


def commit_csv_import(
    db: Session,
    business: Business,
    actor_user_id: str,
    csv_content: str,
    validation_token: str,
    file_digest: str,
) -> dict[str, Any]:
    """Commit only an approved CSV batch matching its validation token & digest; reject whole batch on any failure."""
    actual_digest = compute_csv_digest(csv_content)
    if not hmac.compare_digest(actual_digest, file_digest):
        raise HTTPException(status_code=400, detail="CSV file digest mismatch; please preview again.")
    expected_token = sign_csv_validation_token(business.id, actual_digest)
    if not hmac.compare_digest(expected_token, validation_token):
        raise HTTPException(status_code=400, detail="Invalid CSV import validation token.")

    preview = preview_csv_import(db, business, csv_content)
    if not preview.valid:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "CSV batch validation failed; nothing committed.",
                "errors": [e.model_dump() for e in preview.errors],
            },
        )

    created = 0
    updated = 0
    for row in preview.preview_rows:
        sku = row["sku"]
        existing = db.scalar(
            select(Variant)
            .where(Variant.business_id == business.id, Variant.sku == sku)
            .with_for_update()
        )
        if existing:
            if row["on_hand_qty"] < existing.reserved_qty:
                raise HTTPException(
                    status_code=409,
                    detail=f"Row {row['row_number']}: SKU {sku} stock cannot drop below reserved ({existing.reserved_qty})",
                )
            delta = row["on_hand_qty"] - existing.on_hand_qty
            existing.colour = row["colour"]
            existing.size = row["size"]
            existing.price_minor = row["price_minor"]
            existing.on_hand_qty = row["on_hand_qty"]
            existing.low_stock_threshold = row["low_stock_threshold"]
            existing.is_active = row["is_active"]
            if existing.available_qty > existing.low_stock_threshold:
                existing.low_stock_alerted = False
            prod = db.get(Product, existing.product_id)
            if prod:
                prod.title = row["title"]
                prod.category = row["category"]
                prod.fit = row["fit"]
                prod.material = row["material"]
                if row["aliases"]:
                    prod.aliases = row["aliases"]
            if delta != 0:
                db.add(
                    StockMovement(
                        business_id=business.id,
                        variant_id=existing.id,
                        movement_type="csv_import",
                        delta_on_hand=delta,
                        delta_reserved=0,
                        reason=f"CSV import update (digest {file_digest[:12]})",
                        actor_user_id=actor_user_id,
                    )
                )
            updated += 1
        else:
            prod = db.scalar(
                select(Product).where(Product.business_id == business.id, Product.title == row["title"])
            )
            if not prod:
                prod = Product(
                    business_id=business.id,
                    title=row["title"],
                    category=row["category"],
                    fit=row["fit"],
                    material=row["material"],
                    aliases=row["aliases"],
                    is_active=row["is_active"],
                )
                db.add(prod)
                db.flush()
            var = Variant(
                business_id=business.id,
                product_id=prod.id,
                sku=sku,
                colour=row["colour"],
                size=row["size"],
                price_minor=row["price_minor"],
                currency=business.currency,
                on_hand_qty=row["on_hand_qty"],
                reserved_qty=0,
                low_stock_threshold=row["low_stock_threshold"],
                is_active=row["is_active"],
            )
            db.add(var)
            db.flush()
            db.add(
                StockMovement(
                    business_id=business.id,
                    variant_id=var.id,
                    movement_type="csv_import",
                    delta_on_hand=row["on_hand_qty"],
                    delta_reserved=0,
                    reason=f"CSV import create (digest {file_digest[:12]})",
                    actor_user_id=actor_user_id,
                )
            )
            created += 1

    db.commit()
    return {"status": "committed", "created": created, "updated": updated, "file_digest": file_digest}
