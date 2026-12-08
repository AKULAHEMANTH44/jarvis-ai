"""Phase 9H: Real Result Verification Engine.

Reads generated artifacts back from disk and validates actual structure:
- Directory existence & file non-zero size + SHA-256
- PDF header (`%PDF-`), `/Type /Page` count, `xref`, `%%EOF`, and expected text content
- DOCX / XLSX / PPTX valid ZIP CRC integrity (`testzip()`) + XML parsing of required parts
- CSV row parsing
- HTML structural tag presence
"""

from __future__ import annotations

import csv
import hashlib
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Iterable, List, Optional

from .models import VerificationCheck, VerificationReport


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class ResultVerificationEngine:
    """Verifies real filesystem, document, and project artifacts on disk."""

    def verify_directories(self, paths: Iterable[str | Path]) -> VerificationReport:
        checks: List[VerificationCheck] = []
        for raw in paths:
            p = Path(raw)
            ok = p.exists() and p.is_dir()
            checks.append(
                VerificationCheck(
                    name="directory_exists",
                    passed=ok,
                    target=str(p),
                    message="Directory verified on disk." if ok else "Directory is missing.",
                )
            )
        all_ok = bool(checks) and all(c.passed for c in checks)
        return VerificationReport(
            verified=all_ok,
            checks=checks,
            summary=f"Verified {sum(c.passed for c in checks)}/{len(checks)} directories.",
        )

    def verify_files_exist(self, paths: Iterable[str | Path], *, require_non_empty: bool = False) -> VerificationReport:
        checks: List[VerificationCheck] = []
        for raw in paths:
            p = Path(raw)
            exists = p.exists() and p.is_file()
            size = p.stat().st_size if exists else 0
            ok = exists and (size > 0 if require_non_empty else True)
            checks.append(
                VerificationCheck(
                    name="file_exists",
                    passed=ok,
                    target=str(p),
                    message=f"Verified ({size} bytes)." if ok else "File missing or empty.",
                    metadata={"size_bytes": size, "sha256": _sha256(p) if exists else None},
                )
            )
        all_ok = bool(checks) and all(c.passed for c in checks)
        return VerificationReport(
            verified=all_ok,
            checks=checks,
            summary=f"Verified {sum(c.passed for c in checks)}/{len(checks)} files.",
        )

    def verify_document(
        self,
        file_path: str | Path,
        *,
        expected_text: Optional[str] = None,
        min_pages: int = 1,
    ) -> VerificationReport:
        p = Path(file_path)
        checks: List[VerificationCheck] = []
        if not p.exists() or not p.is_file():
            checks.append(VerificationCheck("exists", False, str(p), "Document does not exist on disk."))
            return VerificationReport(verified=False, checks=checks, summary="Document missing.")

        size = p.stat().st_size
        checks.append(VerificationCheck("non_empty", size > 0, str(p), f"File size is {size} bytes.", {"size_bytes": size}))
        ext = p.suffix.lower().lstrip(".")

        if ext == "pdf":
            raw = p.read_bytes()
            has_header = raw.startswith(b"%PDF-")
            has_eof = b"%%EOF" in raw[-128:]
            has_xref = b"xref" in raw or b"/XRef" in raw
            page_matches = re.findall(rb"/Type\s*/Page\b(?!s)", raw)
            page_count = len(page_matches)
            checks.append(VerificationCheck("pdf_header", has_header, str(p), "Valid %PDF- header." if has_header else "Missing %PDF- header."))
            checks.append(VerificationCheck("pdf_eof", has_eof and has_xref, str(p), "Valid xref/%%EOF trailer." if (has_eof and has_xref) else "Incomplete PDF trailer."))
            checks.append(
                VerificationCheck(
                    "pdf_pages",
                    page_count >= min_pages,
                    str(p),
                    f"Detected {page_count} page(s).",
                    {"page_count": page_count},
                )
            )
            if expected_text:
                import zlib

                decoded_chunks = [raw.decode("latin-1", errors="ignore")]
                for stream_body in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", raw, flags=re.DOTALL):
                    try:
                        decoded_chunks.append(zlib.decompress(stream_body).decode("latin-1", errors="ignore"))
                    except zlib.error:
                        pass
                found = any(expected_text in chunk for chunk in decoded_chunks)
                checks.append(
                    VerificationCheck(
                        "pdf_content",
                        found,
                        str(p),
                        f"Found expected text '{expected_text}'." if found else f"Text '{expected_text}' not visible in PDF streams.",
                    )
                )

        elif ext in ("docx", "xlsx", "pptx"):
            required_parts = {
                "docx": ("[Content_Types].xml", "_rels/.rels", "word/document.xml"),
                "xlsx": ("[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/worksheets/sheet1.xml"),
                "pptx": ("[Content_Types].xml", "_rels/.rels", "ppt/presentation.xml", "ppt/slides/slide1.xml"),
            }[ext]
            try:
                with zipfile.ZipFile(p, "r") as zf:
                    bad_crc = zf.testzip()
                    checks.append(VerificationCheck("zip_integrity", bad_crc is None, str(p), "ZIP CRC valid." if bad_crc is None else f"Corrupt member: {bad_crc}"))
                    names = set(zf.namelist())
                    missing = [part for part in required_parts if part not in names]
                    checks.append(VerificationCheck("ooxml_parts", not missing, str(p), "All required OOXML parts present." if not missing else f"Missing parts: {missing}"))
                    combined_xml_text = ""
                    xml_ok = True
                    for part in required_parts:
                        if part in names:
                            data = zf.read(part)
                            ET.fromstring(data)
                            combined_xml_text += data.decode("utf-8", errors="ignore")
                    checks.append(VerificationCheck("xml_wellformed", xml_ok, str(p), "All checked XML parts parse cleanly."))
                    if expected_text:
                        found = expected_text in combined_xml_text
                        checks.append(
                            VerificationCheck(
                                "ooxml_content",
                                found,
                                str(p),
                                f"Found expected text '{expected_text}'." if found else f"Expected text '{expected_text}' not found.",
                            )
                        )
            except (zipfile.BadZipFile, ET.ParseError) as exc:
                checks.append(VerificationCheck("ooxml_parse", False, str(p), f"Invalid {ext.upper()} archive: {exc}"))

        elif ext == "csv":
            with p.open("r", encoding="utf-8", newline="") as fh:
                rows = list(csv.reader(fh))
            checks.append(VerificationCheck("csv_rows", len(rows) >= 1, str(p), f"Parsed {len(rows)} CSV row(s).", {"row_count": len(rows)}))
            if expected_text:
                found = any(expected_text in " ".join(r) for r in rows)
                checks.append(VerificationCheck("csv_content", found, str(p), "Expected text found." if found else "Expected text missing."))

        else:
            text = p.read_text(encoding="utf-8", errors="replace")
            if ext == "html":
                has_tags = "<html" in text.lower() and "</html>" in text.lower()
                checks.append(VerificationCheck("html_structure", has_tags, str(p), "Valid HTML root tags." if has_tags else "Missing <html> tags."))
            if expected_text:
                found = expected_text in text
                checks.append(VerificationCheck("text_content", found, str(p), "Expected text found." if found else "Expected text missing."))

        all_ok = all(c.passed for c in checks)
        return VerificationReport(
            verified=all_ok,
            checks=checks,
            summary=f"Document {ext.upper()} verification {'PASSED' if all_ok else 'FAILED'} ({sum(c.passed for c in checks)}/{len(checks)} checks).",
        )
