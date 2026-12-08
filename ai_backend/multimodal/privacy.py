"""Phase 14 media privacy, input validation, permission gates, and temporary file cleanup.

Pure-Python stdlib magic-byte & image-header inspection so validation works
reliably even when Pillow/OpenCV are not installed.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import struct
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..security import redact_secrets

SUPPORTED_IMAGE_MIMES = {
    "image/png": "png",
    "image/jpeg": "jpeg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/bmp": "bmp",
}

SUPPORTED_AUDIO_MIMES = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
    "audio/flac": "flac",
    "audio/mpeg": "mp3",
}

SENSITIVE_DOCUMENT_PATTERNS = (
    re.compile(r"\b(?:password|passwd|passphrase)\s*[:=]", re.IGNORECASE),
    re.compile(r"\b(?:api[_\s-]?key|secret[_\s-]?key|access[_\s-]?token|bearer)\b", re.IGNORECASE),
    re.compile(r"\b(?:private\s+key|begin\s+rsa|begin\s+openssh)\b", re.IGNORECASE),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN-like pattern
    re.compile(r"\b(?:\d[ -]*?){13,16}\b"),  # Card-number-like digit sequence
    re.compile(r"\b(?:passport|driver'?s?\s+license|bank\s+account|routing\s+number)\b", re.IGNORECASE),
)

PERMISSION_TYPES = ("microphone", "camera", "screenshot", "wake_word")


class MediaValidationError(ValueError):
    """Raised when uploaded image or audio fails safety/format validation."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class MultimodalPermissionError(PermissionError):
    """Raised when a capture/recording action lacks explicit user permission."""

    def __init__(self, permission: str, message: str) -> None:
        super().__init__(message)
        self.permission = permission
        self.code = f"{permission.upper()}_PERMISSION_REQUIRED"
        self.message = message


@dataclass
class ValidatedImage:
    fmt: str
    mime_type: str
    width: int
    height: int
    size_bytes: int
    sha256: str
    aspect_ratio: float
    raw_bytes: bytes

    def metadata_dict(self) -> Dict[str, Any]:
        return {
            "format": self.fmt,
            "mime_type": self.mime_type,
            "width": self.width,
            "height": self.height,
            "size_bytes": self.size_bytes,
            "aspect_ratio": self.aspect_ratio,
            "sha256": self.sha256,
        }


@dataclass
class ValidatedAudio:
    fmt: str
    mime_type: str
    size_bytes: int
    sha256: str
    duration_sec: Optional[float]
    sample_rate: Optional[int]
    channels: Optional[int]
    raw_bytes: bytes

    def metadata_dict(self) -> Dict[str, Any]:
        return {
            "format": self.fmt,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "duration_sec": self.duration_sec,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
        }


def decode_base64_payload(data_str: str, *, max_bytes: int) -> bytes:
    """Decode raw base64 or data-URI payload safely with upfront size cap."""
    if not isinstance(data_str, str) or not data_str.strip():
        raise MediaValidationError("EMPTY_PAYLOAD", "Media payload must not be empty.")
    cleaned = data_str.strip()
    if cleaned.startswith("data:"):
        parts = cleaned.split(",", 1)
        if len(parts) != 2:
            raise MediaValidationError("INVALID_DATA_URI", "Malformed data URI payload.")
        cleaned = parts[1].strip()
    # Reject obviously oversized base64 strings before decoding.
    max_b64_len = int((max_bytes * 4) / 3) + 64
    if len(cleaned) > max_b64_len:
        raise MediaValidationError(
            "PAYLOAD_TOO_LARGE",
            f"Encoded payload exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except Exception as exc:
        raise MediaValidationError("INVALID_BASE64", f"Invalid base64 media encoding: {exc}")
    if not raw:
        raise MediaValidationError("EMPTY_PAYLOAD", "Decoded media payload is empty.")
    if len(raw) > max_bytes:
        raise MediaValidationError(
            "PAYLOAD_TOO_LARGE",
            f"Decoded payload ({len(raw)} bytes) exceeds maximum limit ({max_bytes} bytes).",
        )
    return raw


def _parse_png_size(data: bytes) -> Tuple[int, int]:
    if len(data) < 24 or data[12:16] != b"IHDR":
        raise MediaValidationError("CORRUPT_PNG", "PNG header missing IHDR chunk.")
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def _parse_gif_size(data: bytes) -> Tuple[int, int]:
    if len(data) < 10:
        raise MediaValidationError("CORRUPT_GIF", "GIF header is truncated.")
    width, height = struct.unpack("<HH", data[6:10])
    return int(width), int(height)


def _parse_bmp_size(data: bytes) -> Tuple[int, int]:
    if len(data) < 26:
        raise MediaValidationError("CORRUPT_BMP", "BMP header is truncated.")
    width, height = struct.unpack("<ii", data[18:26])
    return abs(int(width)), abs(int(height))


def _parse_jpeg_size(data: bytes) -> Tuple[int, int]:
    idx = 2
    n = len(data)
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
    }
    while idx + 4 < n:
        while idx < n and data[idx] != 0xFF:
            idx += 1
        while idx < n and data[idx] == 0xFF:
            idx += 1
        if idx >= n:
            break
        marker = data[idx]
        idx += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if idx + 2 > n:
            break
        seg_len = struct.unpack(">H", data[idx:idx + 2])[0]
        if seg_len < 2 or idx + seg_len > n:
            break
        if marker in sof_markers:
            if seg_len < 7:
                break
            height, width = struct.unpack(">HH", data[idx + 3:idx + 7])
            return int(width), int(height)
        idx += seg_len
    raise MediaValidationError("CORRUPT_JPEG", "Could not locate valid SOF dimensions in JPEG.")


def _parse_webp_size(data: bytes) -> Tuple[int, int]:
    if len(data) < 30:
        raise MediaValidationError("CORRUPT_WEBP", "WEBP header is truncated.")
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
        return w, h
    if chunk == b"VP8 " and len(data) >= 30:
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L" and len(data) >= 25:
        bits = struct.unpack("<I", data[21:25])[0]
        w = (bits & 0x3FFF) + 1
        h = ((bits >> 14) & 0x3FFF) + 1
        return w, h
    raise MediaValidationError("CORRUPT_WEBP", "Unsupported or truncated WEBP chunk header.")


def validate_image_bytes(
    raw: bytes,
    *,
    max_bytes: int = 10 * 1024 * 1024,
    max_width: int = 4096,
    max_height: int = 4096,
    max_pixels: int = 16_777_216,
) -> ValidatedImage:
    """Validate image bytes using magic bytes and dimension decompression-bomb guards."""
    if not raw:
        raise MediaValidationError("EMPTY_IMAGE", "Image bytes are empty.")
    if len(raw) > max_bytes:
        raise MediaValidationError(
            "IMAGE_TOO_LARGE",
            f"Image exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )

    head_lower = raw[:64].lstrip().lower()
    if head_lower.startswith((b"<svg", b"<?xml", b"<html", b"<!doctype", b"<script")):
        raise MediaValidationError(
            "DISALLOWED_IMAGE_FORMAT",
            "SVG/XML/HTML markup payloads are blocked for security. Use PNG, JPEG, WEBP, GIF, or BMP.",
        )

    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        fmt, mime = "png", "image/png"
        width, height = _parse_png_size(raw)
    elif raw.startswith(b"\xff\xd8\xff"):
        fmt, mime = "jpeg", "image/jpeg"
        width, height = _parse_jpeg_size(raw)
    elif raw.startswith((b"GIF87a", b"GIF89a")):
        fmt, mime = "gif", "image/gif"
        width, height = _parse_gif_size(raw)
    elif raw.startswith(b"BM"):
        fmt, mime = "bmp", "image/bmp"
        width, height = _parse_bmp_size(raw)
    elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        fmt, mime = "webp", "image/webp"
        width, height = _parse_webp_size(raw)
    else:
        raise MediaValidationError(
            "UNSUPPORTED_IMAGE_FORMAT",
            "Unrecognized image signature. Supported formats: PNG, JPEG, WEBP, GIF, BMP.",
        )

    if width <= 0 or height <= 0:
        raise MediaValidationError("INVALID_DIMENSIONS", "Image width and height must be positive.")
    if width > max_width or height > max_height or (width * height) > max_pixels:
        raise MediaValidationError(
            "IMAGE_DIMENSIONS_EXCEEDED",
            f"Image dimensions ({width}x{height}) exceed safety limit ({max_width}x{max_height}).",
        )

    digest = hashlib.sha256(raw).hexdigest()
    return ValidatedImage(
        fmt=fmt,
        mime_type=mime,
        width=width,
        height=height,
        size_bytes=len(raw),
        sha256=digest,
        aspect_ratio=round(width / float(height), 3),
        raw_bytes=raw,
    )


def validate_audio_bytes(
    raw: bytes,
    *,
    max_bytes: int = 15 * 1024 * 1024,
) -> ValidatedAudio:
    """Validate audio payload via magic bytes and basic WAV header inspection."""
    if not raw:
        raise MediaValidationError("EMPTY_AUDIO", "Audio payload is empty.")
    if len(raw) > max_bytes:
        raise MediaValidationError(
            "AUDIO_TOO_LARGE",
            f"Audio payload exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )

    duration_sec: Optional[float] = None
    sample_rate: Optional[int] = None
    channels: Optional[int] = None

    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        fmt, mime = "wav", "audio/wav"
        if len(raw) >= 44 and raw[12:16] == b"fmt ":
            channels = struct.unpack("<H", raw[22:24])[0]
            sample_rate = struct.unpack("<I", raw[24:28])[0]
            byte_rate = struct.unpack("<I", raw[28:32])[0]
            if byte_rate > 0:
                data_bytes = max(0, len(raw) - 44)
                duration_sec = round(data_bytes / float(byte_rate), 3)
    elif raw.startswith(b"OggS"):
        fmt, mime = "ogg", "audio/ogg"
    elif raw.startswith(b"fLaC"):
        fmt, mime = "flac", "audio/flac"
    elif raw.startswith(b"ID3") or (len(raw) >= 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0):
        fmt, mime = "mp3", "audio/mpeg"
    else:
        raise MediaValidationError(
            "UNSUPPORTED_AUDIO_FORMAT",
            "Unrecognized audio signature. Supported formats: WAV, OGG, FLAC, MP3.",
        )

    return ValidatedAudio(
        fmt=fmt,
        mime_type=mime,
        size_bytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        duration_sec=duration_sec,
        sample_rate=sample_rate,
        channels=channels,
        raw_bytes=raw,
    )


def detect_sensitive_text(text: str) -> Tuple[bool, List[str], str]:
    """Detect sensitive document indicators and redact secret-like tokens."""
    if not text:
        return False, [], ""
    flags: List[str] = []
    for idx, pattern in enumerate(SENSITIVE_DOCUMENT_PATTERNS):
        if pattern.search(text):
            labels = [
                "password_field",
                "api_or_secret_key",
                "private_key_material",
                "ssn_like_number",
                "card_like_number",
                "identity_or_bank_document",
            ]
            flags.append(labels[idx])
    redacted = redact_secrets(text)
    if redacted != text and "secret_token_redacted" not in flags:
        flags.append("secret_token_redacted")
    return bool(flags), flags, redacted


class TempMediaManager:
    """Confined temporary file storage with strict UUID filenames and automatic cleanup."""

    def __init__(self, base_dir: Path, *, default_ttl_sec: float = 300.0) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.default_ttl_sec = max(10.0, float(default_ttl_sec))
        self._lock = threading.Lock()
        self._records: Dict[str, Tuple[Path, float]] = {}

    def _ensure_dir(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _assert_confined(self, target: Path) -> Path:
        resolved = target.resolve()
        base_str = str(self.base_dir)
        if not (str(resolved).startswith(base_str + os.sep)):
            raise MediaValidationError("PATH_OUTSIDE_SANDBOX", "Refused temp media path outside sandbox.")
        return resolved

    def write_ephemeral(self, raw: bytes, ext: str, *, ttl_sec: Optional[float] = None) -> Tuple[str, Path]:
        safe_ext = re.sub(r"[^a-z0-9]", "", ext.lower())[:8] or "bin"
        media_id = f"mm-{uuid.uuid4().hex[:16]}"
        self._ensure_dir()
        path = self._assert_confined(self.base_dir / f"{media_id}.{safe_ext}")
        path.write_bytes(raw)
        expires_at = time.time() + (self.default_ttl_sec if ttl_sec is None else max(1.0, float(ttl_sec)))
        with self._lock:
            self._records[media_id] = (path, expires_at)
        return media_id, path

    def _secure_unlink(self, path: Path) -> bool:
        try:
            confined = self._assert_confined(path)
            if confined.exists() and confined.is_file():
                confined.unlink(missing_ok=True)
                return True
        except Exception:
            pass
        return False

    def cleanup_item(self, media_id: str) -> bool:
        with self._lock:
            rec = self._records.pop(media_id, None)
        if rec is None:
            return False
        return self._secure_unlink(rec[0])

    def cleanup_expired(self, now: Optional[float] = None) -> int:
        ts = time.time() if now is None else now
        expired_ids: List[str] = []
        with self._lock:
            for mid, (_path, exp) in self._records.items():
                if exp <= ts:
                    expired_ids.append(mid)
        removed = 0
        for mid in expired_ids:
            if self.cleanup_item(mid):
                removed += 1
        return removed

    def cleanup_all(self) -> int:
        with self._lock:
            ids = list(self._records.keys())
        removed = 0
        for mid in ids:
            if self.cleanup_item(mid):
                removed += 1
        # Also remove any stray files inside the confined temp dir.
        if self.base_dir.exists():
            for child in list(self.base_dir.iterdir()):
                if child.is_file() and child.name.startswith("mm-"):
                    if self._secure_unlink(child):
                        removed += 1
        return removed

    def active_count(self) -> int:
        with self._lock:
            return len(self._records)


class MediaPrivacyGuard:
    """Explicit permission tracking — no background recording without authorization."""

    def __init__(self, temp_dir: Path, *, default_ttl_sec: float = 300.0) -> None:
        self.temp_manager = TempMediaManager(temp_dir, default_ttl_sec=default_ttl_sec)
        self._lock = threading.Lock()
        self._permissions: Dict[str, bool] = {p: False for p in PERMISSION_TYPES}
        self._recording_active: Dict[str, bool] = {"microphone": False, "camera": False}
        self._updated_at: float = time.time()

    def set_permission(self, permission: str, granted: bool) -> Dict[str, Any]:
        if permission not in PERMISSION_TYPES:
            raise ValueError(f"Unknown permission '{permission}'. Valid: {list(PERMISSION_TYPES)}")
        with self._lock:
            self._permissions[permission] = bool(granted)
            if not granted and permission in self._recording_active:
                self._recording_active[permission] = False
            self._updated_at = time.time()
        return self.get_permissions_state()

    def is_granted(self, permission: str) -> bool:
        with self._lock:
            return bool(self._permissions.get(permission, False))

    def require_permission(self, permission: str, action: str) -> None:
        if not self.is_granted(permission):
            raise MultimodalPermissionError(
                permission,
                f"Explicit '{permission}' permission is required before {action}. No background capture is allowed.",
            )

    def set_recording_indicator(self, channel: str, active: bool) -> None:
        if channel not in self._recording_active:
            return
        if active:
            self.require_permission(channel, f"activating {channel} capture")
        with self._lock:
            self._recording_active[channel] = bool(active)
            self._updated_at = time.time()

    def get_permissions_state(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "permissions": dict(self._permissions),
                "recording_indicators": dict(self._recording_active),
                "background_recording_allowed": False,
                "temp_media_files": self.temp_manager.active_count(),
                "updated_at": self._updated_at,
            }
