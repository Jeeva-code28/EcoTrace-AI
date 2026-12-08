"""Security helpers: secret redaction, path traversal guards, upload & export safety."""

from __future__ import annotations

import hashlib
import html
import re
from pathlib import Path
from typing import Iterable

from core.exceptions import SecurityError

ALLOWED_UPLOAD_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".xlsx", ".xlsm", ".docx", ".csv"})
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"AQ\.[0-9A-Za-z\-_]{20,}"),
    re.compile(r"(?i)(GEMINI_API_KEY|GOOGLE_API_KEY|API_KEY)\s*[=:]\s*([^\s,;'\"]+)"),
)
_CSV_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")


def redact_secrets(text: str, known_secrets: Iterable[str] = ()) -> str:
    """Mask known secrets and API-key-like tokens in strings before logging or display."""
    if not text:
        return text
    sanitized = text
    for secret in known_secrets:
        if secret and len(secret) >= 4:
            sanitized = sanitized.replace(secret, "***REDACTED***")
    for pattern in _SECRET_PATTERNS:
        sanitized = pattern.sub(
            lambda m: f"{m.group(1)}=***REDACTED***" if m.lastindex and m.lastindex >= 2 else "***REDACTED***",
            sanitized,
        )
    return sanitized


def sanitize_filename(filename: str) -> str:
    """Strip directory components and unsafe characters from an uploaded filename."""
    base = Path(filename).name.strip()
    if not base or base in {".", ".."}:
        raise SecurityError("Invalid filename.")
    cleaned = re.sub(r"[^A-Za-z0-9._\- ]+", "_", base)
    cleaned = cleaned.strip(" .")
    if not cleaned:
        raise SecurityError("Filename contains no valid characters.")
    return cleaned


def safe_resolve_path(base_dir: Path, target: str | Path) -> Path:
    """Resolve `target` inside `base_dir` and block directory traversal."""
    resolved_base = base_dir.resolve()
    candidate = (resolved_base / target).resolve() if not Path(target).is_absolute() else Path(target).resolve()
    try:
        candidate.relative_to(resolved_base)
    except ValueError as exc:
        raise SecurityError(f"Path traversal detected outside allowed directory: {target}") from exc
    return candidate


def validate_upload(
    filename: str,
    size_bytes: int,
    max_upload_mb: int = 20,
    allowed_extensions: frozenset[str] = ALLOWED_UPLOAD_EXTENSIONS,
) -> str:
    """Validate upload filename extension and byte size; return sanitized filename."""
    clean_name = sanitize_filename(filename)
    ext = Path(clean_name).suffix.lower()
    if ext not in allowed_extensions:
        raise SecurityError(f"Unsupported file extension '{ext}'. Allowed: {sorted(allowed_extensions)}")
    max_bytes = max_upload_mb * 1024 * 1024
    if size_bytes <= 0:
        raise SecurityError("Uploaded file is empty (0 bytes).")
    if size_bytes > max_bytes:
        raise SecurityError(f"File size ({size_bytes} bytes) exceeds limit of {max_upload_mb} MB.")
    return clean_name


def compute_sha256_bytes(data: bytes) -> str:
    """Compute SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(path: Path, chunk_size: int = 65536) -> str:
    """Compute SHA-256 hex digest of a file incrementally."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def sanitize_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula injection in exported CSV cells."""
    text = "" if value is None else str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def escape_html(text: object) -> str:
    """Escape text safely for HTML rendering or HTML report exports."""
    return html.escape("" if text is None else str(text), quote=True)


def isolate_untrusted_evidence(text: str) -> str:
    """Wrap untrusted document or webpage text so prompts treat it strictly as data."""
    cleaned = (text or "").replace("\x00", "")
    return f"<UNTRUSTED_EVIDENCE_DATA>\n{cleaned}\n</UNTRUSTED_EVIDENCE_DATA>"
