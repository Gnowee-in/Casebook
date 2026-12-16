"""Save uploaded PDFs safely: size limit, PDF signature, safe file names."""

import re
import secrets
from pathlib import Path

from fastapi import UploadFile

from casebook.config import settings

CHUNK = 1024 * 1024


class UploadError(ValueError):
    pass


def safe_name(name: str | None, default: str = "file.pdf") -> str:
    name = Path(name or default).name
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or default
    return name[:120]


async def save_pdf(upload: UploadFile, folder: str, *, max_mb: int | None = None) -> tuple[Path, int]:
    """Write the upload to data/uploads/<folder>/ and return (path, size)."""
    limit = (max_mb or settings.max_upload_mb) * 1024 * 1024
    target_dir = settings.upload_dir / folder
    target_dir.mkdir(parents=True, exist_ok=True)
    name = safe_name(upload.filename)
    if not name.lower().endswith(".pdf"):
        raise UploadError("Upload a PDF file.")
    path = target_dir / f"{secrets.token_hex(4)}_{name}"
    size = 0
    first = b""
    with path.open("wb") as out:
        while chunk := await upload.read(CHUNK):
            if not first:
                first = chunk[:5]
            size += len(chunk)
            if size > limit:
                out.close()
                path.unlink(missing_ok=True)
                raise UploadError(f"This file is larger than {limit // (1024 * 1024)} MB.")
            out.write(chunk)
    if size == 0:
        path.unlink(missing_ok=True)
        raise UploadError("This file is empty.")
    if first != b"%PDF-":
        path.unlink(missing_ok=True)
        raise UploadError("This file isn't a PDF.")
    return path, size


def human_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{size / 1024:.1f} KB"
