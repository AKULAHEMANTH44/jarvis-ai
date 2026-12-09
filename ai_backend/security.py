"""Security helpers for the JARVIS Local Python AI Backend.

Provides strict path confinement for GGUF model files, GGUF binary header
verification, safe session ID validation, constant-time optional bearer token
checks, loopback endpoint enforcement, and sensitive-token redaction for logs.
"""

from __future__ import annotations

import hmac
import os
import re
import struct
from pathlib import Path
from typing import Optional, Tuple

from .config import is_loopback_url

GGUF_MAGIC = b"GGUF"
VALID_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

_SENSITIVE_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}", re.IGNORECASE),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{12,}", re.IGNORECASE),
    re.compile(r"\bgsk_[A-Za-z0-9]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{16,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{12,}", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE),
)


class PathSecurityError(ValueError):
    """Raised when a requested model path escapes the configured models directory."""


def resolve_model_path(models_dir: Path, requested_path: str) -> Path:
    """Resolve *requested_path* strictly inside *models_dir* as a `.gguf` file.

    Blocks directory traversal (`..`), absolute paths outside `models_dir`,
    null bytes, non-`.gguf` extensions, and symlinks resolving outside `models_dir`.
    """
    if not requested_path or "\x00" in requested_path:
        raise PathSecurityError("Model path must be a non-empty relative path.")

    cleaned = requested_path.strip().replace("\\", "/")
    if cleaned.startswith("/") or (len(cleaned) >= 2 and cleaned[1] == ":"):
        raise PathSecurityError("Absolute model paths are not permitted; specify a path inside models_dir.")

    base = models_dir.resolve()
    candidate_unres = base / cleaned
    resolved = candidate_unres.resolve()

    base_norm = os.path.normcase(str(base)).rstrip("\\/") + os.sep
    res_norm = os.path.normcase(str(resolved))
    if not res_norm.startswith(base_norm):
        raise PathSecurityError("Requested model path escapes the approved models directory.")

    if candidate_unres.is_symlink() and not res_norm.startswith(base_norm):
        raise PathSecurityError("Symlinked model points outside the approved models directory.")

    if resolved.suffix.lower() != ".gguf":
        raise PathSecurityError("Only .gguf quantized model files are supported.")

    return resolved


def inspect_gguf_header(file_path: Path) -> Tuple[bool, Optional[int], Optional[str]]:
    """Read the first 8 bytes of a file to verify the GGUF magic header & version.

    Returns ``(is_valid, version, error_reason)``.
    """
    try:
        with file_path.open("rb") as fh:
            header = fh.read(8)
    except OSError as exc:
        return False, None, f"Unable to read model file: {exc}"

    if len(header) < 8:
        return False, None, "File is too small to be a valid GGUF model."

    magic = header[:4]
    if magic != GGUF_MAGIC:
        return False, None, "Invalid GGUF header magic bytes."

    (version,) = struct.unpack("<I", header[4:8])
    if version not in (1, 2, 3):
        return False, version, f"Unsupported GGUF format version: {version}."

    return True, version, None


def validate_session_id(session_id: str) -> str:
    """Validate and return a safe alphanumeric/dash/underscore session ID."""
    cleaned = (session_id or "").strip()
    if not VALID_SESSION_ID_RE.match(cleaned):
        raise ValueError(
            "Invalid session_id. Use 1-64 characters containing only letters, numbers, '-' or '_'."
        )
    return cleaned


def validate_loopback_endpoint(url: str) -> str:
    """Ensure a local inference server URL points exclusively to localhost loopback."""
    cleaned = (url or "").strip().rstrip("/")
    if not is_loopback_url(cleaned):
        raise ValueError("Endpoint must use http/https targeting localhost, 127.0.0.1, or ::1.")
    return cleaned


def verify_optional_bearer_token(expected_token: str, authorization_header: Optional[str]) -> bool:
    """Validate an optional Bearer token using constant-time comparison.

    When *expected_token* is empty (local unauthenticated loopback mode), returns True.
    """
    if not expected_token:
        return True
    if not authorization_header:
        return False
    parts = authorization_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    return hmac.compare_digest(parts[1].strip(), expected_token)


def check_bearer_auth(
    expected_token: str,
    authorization_header: Optional[str],
    allow_empty_token: bool = False,
) -> Tuple[bool, str]:
    """Validate Bearer authentication, failing closed when *allow_empty_token* is False.

    Returns ``(is_authorized, error_code)``.
    """
    if not expected_token:
        if allow_empty_token:
            return True, "OK"
        return False, "AUTH_NOT_CONFIGURED"
    if not authorization_header:
        return False, "UNAUTHORIZED"
    parts = authorization_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False, "UNAUTHORIZED"
    if hmac.compare_digest(parts[1].strip(), expected_token):
        return True, "OK"
    return False, "UNAUTHORIZED"


def verify_strict_bearer_token(
    expected_token: str,
    authorization_header: Optional[str],
    allow_empty_token: bool = False,
) -> bool:
    """Boolean wrapper around :func:`check_bearer_auth`."""
    ok, _ = check_bearer_auth(
        expected_token=expected_token,
        authorization_header=authorization_header,
        allow_empty_token=allow_empty_token,
    )
    return ok


def redact_secrets(text: str) -> str:
    """Replace common API key / token patterns before logging."""
    redacted = text
    for pattern in _SENSITIVE_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted
