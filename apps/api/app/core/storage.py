from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Protocol

from app.core.config import get_settings

SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
ALLOWED_DOC_EXTENSIONS = {".pdf", ".txt", ".md"}
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


class FileStorage(Protocol):
    def save_bytes(
        self,
        *,
        business_id: str,
        filename: str,
        content: bytes,
        allowed_extensions: set[str],
    ) -> str: ...

    def read_bytes(self, *, business_id: str, storage_key: str) -> bytes: ...

    def delete(self, *, business_id: str, storage_key: str) -> None: ...


class LocalFileStorage:
    """Tenant-scoped persistent local filesystem storage."""

    def __init__(self, root: Path | None = None) -> None:
        settings = get_settings()
        self.root = (root or settings.storage_path).resolve()
        self.max_bytes = settings.max_upload_mb * 1024 * 1024
        self.root.mkdir(parents=True, exist_ok=True)

    def _safe_business_dir(self, business_id: str) -> Path:
        clean_bid = SAFE_NAME_RE.sub("", business_id)
        if not clean_bid:
            raise ValueError("Invalid business ID for file storage")
        bdir = (self.root / clean_bid).resolve()
        if self.root not in bdir.parents and bdir != self.root:
            raise PermissionError("Path traversal blocked")
        bdir.mkdir(parents=True, exist_ok=True)
        return bdir

    def save_bytes(
        self,
        *,
        business_id: str,
        filename: str,
        content: bytes,
        allowed_extensions: set[str],
    ) -> str:
        if len(content) > self.max_bytes:
            raise ValueError(f"File exceeds maximum size of {self.max_bytes // (1024 * 1024)} MB")
        ext = Path(filename).suffix.lower()
        if ext not in allowed_extensions:
            raise ValueError(f"Unsupported file extension '{ext}'. Allowed: {sorted(allowed_extensions)}")
        clean_name = SAFE_NAME_RE.sub("_", Path(filename).name)[:100]
        file_id = uuid.uuid4().hex
        bdir = self._safe_business_dir(business_id)
        rel_key = f"{bdir.name}/{file_id}_{clean_name}"
        full_path = (self.root / rel_key).resolve()
        if bdir not in full_path.parents:
            raise PermissionError("Path traversal blocked")
        full_path.write_bytes(content)
        return rel_key

    def read_bytes(self, *, business_id: str, storage_key: str) -> bytes:
        bdir = self._safe_business_dir(business_id)
        full_path = (self.root / storage_key).resolve()
        # Strict cross-tenant isolation check!
        if bdir not in full_path.parents:
            raise PermissionError("Cross-tenant file access denied")
        if not full_path.exists():
            raise FileNotFoundError("File not found")
        return full_path.read_bytes()

    def delete(self, *, business_id: str, storage_key: str) -> None:
        bdir = self._safe_business_dir(business_id)
        full_path = (self.root / storage_key).resolve()
        if bdir not in full_path.parents:
            raise PermissionError("Cross-tenant file access denied")
        if full_path.exists():
            full_path.unlink()


def get_file_storage() -> LocalFileStorage:
    return LocalFileStorage()
