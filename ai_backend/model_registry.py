"""Local GGUF model discovery and hardware-matched recommendations.

This module NEVER auto-downloads large model weights. Users download or copy a
quantized ``.gguf`` file into ``ai_backend/models/`` (or ``JARVIS_MODELS_DIR``)
and the registry discovers, validates its GGUF header, and estimates RAM usage.
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .memory_monitor import BYTES_PER_MB, estimate_model_ram_mb
from .security import inspect_gguf_header, resolve_model_path

_QUANT_RE = re.compile(
    r"(Q[2-8]_[01K](?:_[SML])?|IQ[1-4]_(?:XXS|XS|S|M|NL)|F16|BF16|F32)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LocalModelInfo:
    id: str
    name: str
    relative_path: str
    size_bytes: int
    size_mb: float
    quantization: Optional[str]
    gguf_valid: bool
    gguf_version: Optional[int]
    gguf_error: Optional[str]
    estimated_ram_mb: float
    modified_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RecommendedModelSpec:
    id: str
    display_name: str
    parameters: str
    quantization: str
    approx_disk_gb: float
    approx_ram_gb: float
    expected_cpu_tok_s_i7_1185g7: str
    recommended_ctx: int
    license: str
    role: str
    suggested_filename: str
    notes: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


RECOMMENDED_MODELS_I7_1185G7: List[RecommendedModelSpec] = [
    RecommendedModelSpec(
        id="qwen2.5-3b-instruct-q4_k_m",
        display_name="Qwen2.5-3B-Instruct (Recommended Default)",
        parameters="3B",
        quantization="Q4_K_M",
        approx_disk_gb=2.0,
        approx_ram_gb=2.9,
        expected_cpu_tok_s_i7_1185g7="8-14 tok/s",
        recommended_ctx=4096,
        license="Qwen Research / Apache-2.0 (3B)",
        role="general_default",
        suggested_filename="qwen2.5-3b-instruct-q4_k_m.gguf",
        notes="Best speed-to-quality balance for 16 GB RAM CPU-only laptops running Three.js & MediaPipe alongside JARVIS.",
    ),
    RecommendedModelSpec(
        id="qwen2.5-coder-3b-instruct-q4_k_m",
        display_name="Qwen2.5-Coder-3B-Instruct",
        parameters="3B",
        quantization="Q4_K_M",
        approx_disk_gb=2.0,
        approx_ram_gb=2.9,
        expected_cpu_tok_s_i7_1185g7="8-14 tok/s",
        recommended_ctx=4096,
        license="Qwen / Apache-2.0 (3B)",
        role="coding_specialist",
        suggested_filename="qwen2.5-coder-3b-instruct-q4_k_m.gguf",
        notes="Stronger code generation, refactoring, and debugging for JARVIS Dev Studio tasks.",
    ),
    RecommendedModelSpec(
        id="llama-3.2-3b-instruct-q4_k_m",
        display_name="Llama-3.2-3B-Instruct",
        parameters="3B",
        quantization="Q4_K_M",
        approx_disk_gb=2.0,
        approx_ram_gb=3.0,
        expected_cpu_tok_s_i7_1185g7="8-14 tok/s",
        recommended_ctx=4096,
        license="Llama 3.2 Community License",
        role="conversational",
        suggested_filename="llama-3.2-3b-instruct-q4_k_m.gguf",
        notes="Natural conversational tone and reliable instruction following.",
    ),
    RecommendedModelSpec(
        id="phi-3.5-mini-instruct-q4_k_m",
        display_name="Phi-3.5-mini-instruct",
        parameters="3.8B",
        quantization="Q4_K_M",
        approx_disk_gb=2.4,
        approx_ram_gb=3.6,
        expected_cpu_tok_s_i7_1185g7="6-11 tok/s",
        recommended_ctx=4096,
        license="MIT",
        role="reasoning_math",
        suggested_filename="Phi-3.5-mini-instruct-Q4_K_M.gguf",
        notes="Stronger analytical and math reasoning; slightly heavier RAM and slower CPU generation than 3B models.",
    ),
    RecommendedModelSpec(
        id="smollm2-1.7b-instruct-q4_k_m",
        display_name="SmolLM2-1.7B-Instruct (Low-RAM Fast Mode)",
        parameters="1.7B",
        quantization="Q4_K_M",
        approx_disk_gb=1.1,
        approx_ram_gb=1.8,
        expected_cpu_tok_s_i7_1185g7="16-24 tok/s",
        recommended_ctx=4096,
        license="Apache-2.0",
        role="low_ram_fast",
        suggested_filename="smollm2-1.7b-instruct-q4_k_m.gguf",
        notes="Use when memory is tight; faster latency but noticeably weaker on complex math and multi-step coding.",
    ),
    RecommendedModelSpec(
        id="qwen2.5-7b-instruct-q4_k_m",
        display_name="Qwen2.5-7B-Instruct (Heavy Quality Mode)",
        parameters="7B",
        quantization="Q4_K_M",
        approx_disk_gb=4.7,
        approx_ram_gb=6.3,
        expected_cpu_tok_s_i7_1185g7="3-6 tok/s",
        recommended_ctx=4096,
        license="Apache-2.0",
        role="high_quality_heavy",
        suggested_filename="qwen2.5-7b-instruct-q4_k_m.gguf",
        notes="Higher quality reasoning when heavy browser tabs/IDEs are closed; slower interactive streaming on CPU.",
    ),
]


def detect_quantization_tag(filename: str) -> Optional[str]:
    match = _QUANT_RE.search(filename)
    return match.group(1).upper() if match else None


class ModelRegistry:
    """Discovers and inspects local ``.gguf`` files strictly inside ``models_dir``."""

    def __init__(self, models_dir: Path, default_ctx: int = 4096) -> None:
        self.models_dir = models_dir.resolve()
        self.default_ctx = default_ctx

    def ensure_directory(self) -> None:
        self.models_dir.mkdir(parents=True, exist_ok=True)

    def list_models(self, n_ctx: Optional[int] = None) -> List[LocalModelInfo]:
        ctx = n_ctx or self.default_ctx
        if not self.models_dir.exists() or not self.models_dir.is_dir():
            return []

        base_prefix = str(self.models_dir) + os.sep
        discovered: List[LocalModelInfo] = []

        for root, dirs, files in os.walk(self.models_dir, followlinks=False):
            # Ignore hidden directories such as .cache or .git
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for fname in sorted(files):
                if not fname.lower().endswith(".gguf"):
                    continue
                full_path = Path(root) / fname
                try:
                    resolved = full_path.resolve()
                except OSError:
                    continue
                if not str(resolved).startswith(base_prefix):
                    continue
                if not resolved.is_file():
                    continue
                try:
                    stat = resolved.stat()
                except OSError:
                    continue

                rel = resolved.relative_to(self.models_dir).as_posix()
                valid, version, err = inspect_gguf_header(resolved)
                modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
                discovered.append(
                    LocalModelInfo(
                        id=rel,
                        name=resolved.stem,
                        relative_path=rel,
                        size_bytes=stat.st_size,
                        size_mb=round(stat.st_size / BYTES_PER_MB, 2),
                        quantization=detect_quantization_tag(resolved.name),
                        gguf_valid=valid,
                        gguf_version=version,
                        gguf_error=err,
                        estimated_ram_mb=estimate_model_ram_mb(stat.st_size, ctx),
                        modified_at=modified,
                    )
                )

        return discovered

    def get_model(self, model_id_or_path: str, n_ctx: Optional[int] = None) -> Optional[LocalModelInfo]:
        """Resolve a single model safely inside ``models_dir``."""
        resolved = resolve_model_path(self.models_dir, model_id_or_path)
        if not resolved.exists() or not resolved.is_file():
            return None
        rel = resolved.relative_to(self.models_dir).as_posix()
        stat = resolved.stat()
        valid, version, err = inspect_gguf_header(resolved)
        modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
        return LocalModelInfo(
            id=rel,
            name=resolved.stem,
            relative_path=rel,
            size_bytes=stat.st_size,
            size_mb=round(stat.st_size / BYTES_PER_MB, 2),
            quantization=detect_quantization_tag(resolved.name),
            gguf_valid=valid,
            gguf_version=version,
            gguf_error=err,
            estimated_ram_mb=estimate_model_ram_mb(stat.st_size, n_ctx or self.default_ctx),
            modified_at=modified,
        )

    @staticmethod
    def get_recommendations() -> List[Dict[str, Any]]:
        return [spec.to_dict() for spec in RECOMMENDED_MODELS_I7_1185G7]
