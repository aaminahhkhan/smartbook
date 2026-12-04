"""Safe local workspace storage for uploaded PDFs, saved library reuse, and exported copies.

Core guarantee:
  The original uploaded PDF is saved once in its own read-only-intent location
  and is NEVER modified, overwritten, or deleted by the marking pipeline.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


DEFAULT_STORAGE_ROOT = Path(".smartbook_tmp")


@dataclass(frozen=True)
class StoredBook:
    """Metadata for an active textbook session backed by an immutable local PDF."""

    session_id: str
    original_filename: str
    original_path: Path
    output_dir: Path
    sha256: str


@dataclass
class SavedBookRecord:
    """Persistent entry for a locally saved textbook (uploaded or downloaded from a link)."""

    book_id: str
    sha256: str
    filename: str
    original_relpath: str
    exports_relpath: str
    page_count: int
    size_bytes: int
    has_text_layer: bool
    source_urls: list[str] = field(default_factory=list)
    last_used: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> SavedBookRecord:
        return cls(
            book_id=str(data["book_id"]),
            sha256=str(data["sha256"]),
            filename=str(data["filename"]),
            original_relpath=str(data["original_relpath"]),
            exports_relpath=str(data["exports_relpath"]),
            page_count=int(data["page_count"]),
            size_bytes=int(data["size_bytes"]),
            has_text_layer=bool(data.get("has_text_layer", False)),
            source_urls=list(data.get("source_urls", [])),
            last_used=str(data.get("last_used", "")),
        )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sanitize_stem(filename: str) -> str:
    """Return a filesystem-safe filename stem."""
    stem = Path(filename).stem
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")
    return safe or "textbook"


def _library_path(storage_root: Path) -> Path:
    return storage_root / "library.json"


def _load_library(storage_root: Path) -> dict[str, dict]:
    path = _library_path(storage_root)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _write_library(storage_root: Path, data: dict[str, dict]) -> None:
    storage_root.mkdir(parents=True, exist_ok=True)
    path = _library_path(storage_root)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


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


def save_book_to_library(
    pdf_bytes: bytes,
    original_filename: str,
    page_count: int,
    has_text_layer: bool,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
    source_url: str | None = None,
) -> tuple[StoredBook, SavedBookRecord]:
    """Persist a textbook once by content hash in `library/` and return a fresh session `StoredBook`."""
    if not pdf_bytes:
        raise ValueError("Uploaded PDF is empty.")

    digest = hashlib.sha256(pdf_bytes).hexdigest()
    book_id = digest[:12]
    library = _load_library(storage_root)
    now = _now_iso()

    existing_raw = library.get(book_id)
    existing_rec = SavedBookRecord.from_dict(existing_raw) if existing_raw else None
    existing_orig = (storage_root / existing_rec.original_relpath) if existing_rec else None

    if existing_rec is not None and existing_orig is not None and existing_orig.is_file():
        original_path = existing_orig
        output_dir = storage_root / existing_rec.exports_relpath
        output_dir.mkdir(parents=True, exist_ok=True)
        urls = list(existing_rec.source_urls)
        if source_url and source_url not in urls:
            urls.append(source_url)
        rec = SavedBookRecord(
            book_id=book_id,
            sha256=digest,
            filename=existing_rec.filename or original_filename,
            original_relpath=existing_rec.original_relpath,
            exports_relpath=existing_rec.exports_relpath,
            page_count=page_count,
            size_bytes=len(pdf_bytes),
            has_text_layer=has_text_layer,
            source_urls=urls,
            last_used=now,
        )
    else:
        lib_dir = storage_root / "library" / book_id
        original_dir = lib_dir / "original"
        output_dir = lib_dir / "exports"
        original_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        safe_stem = _sanitize_stem(original_filename)
        original_path = original_dir / f"{safe_stem}.pdf"
        if not original_path.is_file():
            original_path.write_bytes(pdf_bytes)

        urls = [source_url] if source_url else []
        rec = SavedBookRecord(
            book_id=book_id,
            sha256=digest,
            filename=original_filename,
            original_relpath=original_path.relative_to(storage_root).as_posix(),
            exports_relpath=output_dir.relative_to(storage_root).as_posix(),
            page_count=page_count,
            size_bytes=len(pdf_bytes),
            has_text_layer=has_text_layer,
            source_urls=urls,
            last_used=now,
        )

    library[book_id] = rec.to_dict()
    _write_library(storage_root, library)

    stored = StoredBook(
        session_id=uuid.uuid4().hex[:12],
        original_filename=rec.filename,
        original_path=original_path,
        output_dir=output_dir,
        sha256=digest,
    )
    return stored, rec


def list_saved_books(storage_root: Path = DEFAULT_STORAGE_ROOT) -> list[SavedBookRecord]:
    """Return all locally persisted textbooks whose original PDFs still exist, newest first."""
    library = _load_library(storage_root)
    records: list[SavedBookRecord] = []
    for raw in library.values():
        try:
            rec = SavedBookRecord.from_dict(raw)
        except Exception:
            continue
        if (storage_root / rec.original_relpath).is_file():
            records.append(rec)
    records.sort(key=lambda r: r.last_used, reverse=True)
    return records


def find_saved_book_by_url(
    canonical_url: str,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
) -> SavedBookRecord | None:
    """Find a saved textbook previously downloaded from `canonical_url`."""
    for rec in list_saved_books(storage_root):
        if canonical_url in rec.source_urls:
            return rec
    return None


def open_saved_book(
    book_id: str,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
) -> tuple[StoredBook, SavedBookRecord] | None:
    """Create a fresh session `StoredBook` pointing at an already-saved library PDF."""
    library = _load_library(storage_root)
    raw = library.get(book_id)
    if not raw:
        return None
    try:
        rec = SavedBookRecord.from_dict(raw)
    except Exception:
        return None

    original_path = storage_root / rec.original_relpath
    if not original_path.is_file():
        return None
    output_dir = storage_root / rec.exports_relpath
    output_dir.mkdir(parents=True, exist_ok=True)

    rec.last_used = _now_iso()
    library[book_id] = rec.to_dict()
    _write_library(storage_root, library)

    stored = StoredBook(
        session_id=uuid.uuid4().hex[:12],
        original_filename=rec.filename,
        original_path=original_path,
        output_dir=output_dir,
        sha256=rec.sha256,
    )
    return stored, rec


def delete_saved_book(book_id: str, storage_root: Path = DEFAULT_STORAGE_ROOT) -> bool:
    """Remove a book from the saved library index (and delete its folder if managed under `library/`)."""
    library = _load_library(storage_root)
    raw = library.pop(book_id, None)
    if raw is None:
        return False
    _write_library(storage_root, library)

    lib_root = (storage_root / "library").resolve()
    try:
        orig_path = (storage_root / raw["original_relpath"]).resolve()
        if orig_path.is_relative_to(lib_root):
            book_dir = lib_root / book_id
            if book_dir.is_dir():
                shutil.rmtree(book_dir, ignore_errors=True)
    except Exception:
        pass
    return True


def discover_legacy_books(
    storage_root: Path,
    inspect_fn: Callable[[Path], tuple[int, bool]],
) -> int:
    """Register existing legacy PDFs in `storage_root/*/original/*.pdf` into `library.json` once."""
    if not storage_root.is_dir():
        return 0

    library = _load_library(storage_root)
    known_hashes = {str(v.get("sha256", "")) for v in library.values()}
    skip_dirs = {"library", "remote_cache", "ocr_cache", "_samples", "_syllabus_tmp"}
    added = 0

    for session_dir in sorted(storage_root.iterdir()):
        if not session_dir.is_dir() or session_dir.name in skip_dirs:
            continue
        orig_dir = session_dir / "original"
        if not orig_dir.is_dir():
            continue
        for pdf_path in sorted(orig_dir.glob("*.pdf")):
            if pdf_path.name == "sample_scanned_textbook_25p.pdf":
                continue
            try:
                digest = file_sha256(pdf_path)
            except Exception:
                continue
            book_id = digest[:12]
            if digest in known_hashes or book_id in library:
                continue
            try:
                page_count, has_text = inspect_fn(pdf_path)
            except Exception:
                continue

            exports_dir = session_dir / "exports"
            exports_dir.mkdir(parents=True, exist_ok=True)
            mtime = datetime.fromtimestamp(pdf_path.stat().st_mtime, tz=timezone.utc).isoformat(
                timespec="seconds"
            )
            rec = SavedBookRecord(
                book_id=book_id,
                sha256=digest,
                filename=pdf_path.name,
                original_relpath=pdf_path.relative_to(storage_root).as_posix(),
                exports_relpath=exports_dir.relative_to(storage_root).as_posix(),
                page_count=page_count,
                size_bytes=pdf_path.stat().st_size,
                has_text_layer=has_text,
                source_urls=[],
                last_used=mtime,
            )
            library[book_id] = rec.to_dict()
            known_hashes.add(digest)
            added += 1

    if added:
        _write_library(storage_root, library)
    return added


def _remote_cache_paths(canonical_url: str, storage_root: Path) -> tuple[Path, Path]:
    key = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:16]
    cache_dir = storage_root / "remote_cache"
    return cache_dir / f"{key}.meta.json", cache_dir / f"{key}.bin"


def get_cached_remote_file(
    canonical_url: str,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
) -> tuple[str, bytes, str] | None:
    """Return cached `(filename, content, content_type)` for a previously fetched URL, or None."""
    meta_path, bin_path = _remote_cache_paths(canonical_url, storage_root)
    if not meta_path.is_file() or not bin_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return str(meta["filename"]), bin_path.read_bytes(), str(meta.get("content_type", ""))
    except Exception:
        return None


def save_cached_remote_file(
    canonical_url: str,
    filename: str,
    content: bytes,
    content_type: str,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
) -> None:
    """Cache a fetched remote syllabus file so repeated link loads are instant."""
    meta_path, bin_path = _remote_cache_paths(canonical_url, storage_root)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    bin_path.write_bytes(content)
    meta_path.write_text(
        json.dumps(
            {
                "url": canonical_url,
                "filename": filename,
                "content_type": content_type,
                "saved_at": _now_iso(),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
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
