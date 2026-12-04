"""Safe local workspace storage for uploaded PDFs and exported copies.

Core guarantee:
  The original uploaded PDF is saved once in its own read-only-intent location
  and is NEVER modified, overwritten, or deleted by the marking pipeline.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from pathlib import Path


DEFAULT_STORAGE_ROOT = Path(".smartbook_tmp")


@dataclass(frozen=True)
class StoredBook:
    """Metadata for an uploaded PDF stored safely on local disk."""

    session_id: str
    original_filename: str
    original_path: Path
    output_dir: Path
    sha256: str


def _sanitize_stem(filename: str) -> str:
    """Return a filesystem-safe filename stem."""
    stem = Path(filename).stem
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")
    return safe or "textbook"


def save_uploaded_pdf(
    pdf_bytes: bytes,
    original_filename: str,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
) -> StoredBook:
    """Save an uploaded PDF into an isolated local session directory.

    The original bytes are written to `original/<safe_name>.pdf`. All marked
    outputs are written into a separate `exports/` sibling directory so the
    original file can never be clobbered.
    """
    if not pdf_bytes:
        raise ValueError("Uploaded PDF is empty.")

    session_id = uuid.uuid4().hex[:12]
    session_dir = storage_root / session_id
    original_dir = session_dir / "original"
    output_dir = session_dir / "exports"
    original_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    safe_stem = _sanitize_stem(original_filename)
    original_path = original_dir / f"{safe_stem}.pdf"
    original_path.write_bytes(pdf_bytes)

    digest = hashlib.sha256(pdf_bytes).hexdigest()
    return StoredBook(
        session_id=session_id,
        original_filename=original_filename,
        original_path=original_path,
        output_dir=output_dir,
        sha256=digest,
    )


def build_export_path(book: StoredBook, flattened: bool = False) -> Path:
    """Create a unique, non-colliding path for a marked PDF copy."""
    safe_stem = _sanitize_stem(book.original_filename)
    suffix = "marked_flattened" if flattened else "marked"
    tag = uuid.uuid4().hex[:6]
    candidate = book.output_dir / f"{safe_stem}_{suffix}_{tag}.pdf"

    # Belt-and-suspenders guard against ever targeting the original path.
    if candidate.resolve() == book.original_path.resolve():
        raise RuntimeError("Refusing to write export over the original PDF.")
    return candidate


def file_sha256(path: Path) -> str:
    """Compute SHA-256 digest of a file in chunks (safe for large 300+ page PDFs)."""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()
