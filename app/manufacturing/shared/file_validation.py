import hashlib
import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile


MAX_UPLOAD_BYTES = 25 * 1024 * 1024
ALLOWED_CAD_EXTENSIONS = {".stl", ".step", ".stp"}


class PayloadTooLargeError(ValueError):
    """Raised when an uploaded CAD payload exceeds MAX_UPLOAD_BYTES."""


def sanitize_filename(
    filename: str | None,
    allowed_extensions: set[str] | None = None,
    unsupported_message: str | None = None,
) -> tuple[str, str]:
    """
    Sanitize an uploaded filename to prevent path traversal and verify its
    extension is allowed.
    """

    raw = (filename or "").strip()
    if not raw:
        raise ValueError("Filename is required.")

    base = Path(raw.replace("\\", "/")).name
    if not base or base in {".", ".."}:
        raise ValueError("Invalid filename.")

    allowed = allowed_extensions or ALLOWED_CAD_EXTENSIONS
    suffix = Path(base).suffix.lower()
    if suffix not in allowed:
        raise ValueError(
            unsupported_message
            or "Unsupported file format. Only STEP (.step, .stp) and STL (.stl) files are supported."
        )

    safe_stem = re.sub(r"[^A-Za-z0-9._-]", "_", Path(base).stem).strip("._-")
    if not safe_stem:
        safe_stem = "cad_model"
    return f"{safe_stem}{suffix}", suffix


def sanitize_error_message(message: str) -> str:
    """Strip absolute filesystem paths and excessive detail from error messages."""

    cleaned = re.sub(r"[A-Za-z]:\\[^\s'\";]+", "[path]", str(message))
    cleaned = re.sub(r"/(?:tmp|var|home|Users|app)[^\s'\";]+", "[path]", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:400] if len(cleaned) > 400 else cleaned


def validate_cad_upload_bytes(
    filename: str | None,
    file_bytes: bytes,
    allowed_extensions: set[str] | None = None,
    unsupported_message: str | None = None,
) -> dict[str, Any]:
    """Validate CAD filename, non-empty payload, size limit, and compute SHA-256."""

    safe_name, suffix = sanitize_filename(
        filename,
        allowed_extensions=allowed_extensions,
        unsupported_message=unsupported_message,
    )

    if not file_bytes:
        raise ValueError("Uploaded file is empty.")

    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise PayloadTooLargeError("File size exceeds the 25 MB limit.")

    digest = hashlib.sha256(file_bytes).hexdigest()
    return {
        "filename": safe_name,
        "suffix": suffix,
        "file_type": suffix.lstrip(".").upper(),
        "file_size_bytes": len(file_bytes),
        "file_hash": digest,
    }


async def read_and_validate_upload(
    file: UploadFile,
    allowed_suffixes: set[str],
    unsupported_detail: str,
) -> tuple[str, str, bytes]:
    """FastAPI helper validating extension, non-emptiness, and 25 MB size limit."""

    filename = file.filename or "unknown"
    suffix = Path(filename).suffix.lower()

    if suffix not in allowed_suffixes:
        raise HTTPException(
            status_code=400,
            detail=unsupported_detail,
        )

    file_bytes = await file.read()

    if not file_bytes:
        raise HTTPException(
            status_code=400,
            detail="Uploaded file is empty.",
        )

    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail="File size exceeds the 25 MB limit.",
        )

    return filename, suffix, file_bytes
