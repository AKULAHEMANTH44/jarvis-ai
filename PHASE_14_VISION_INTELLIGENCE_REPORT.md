# JARVIS Phase 14 — Vision Intelligence Report

**Backend Module:** `ai_backend/multimodal/vision_engine.py` (`LocalVisionEngine`)  
**Frontend Integration:** `src/components/CommandCenter/MultimodalTab.tsx`, `src/components/HUD/LeftVisionHUD.tsx`

---

## 1. Supported Input Sources & Modes

- **Sources:** `upload`, `screenshot` (requires explicit `screenshot` permission), `camera_frame` (requires explicit `camera` permission + CPU frame sampling throttle).
- **Modes:** `auto`, `metadata`, `ocr`, `detect`, `vqa`.

---

## 2. Honest Capability Levels (No Overclaiming)

`LocalVisionEngine.analyze()` always reports an explicit `capability_level` and `visual_understanding_available` flag:

| `capability_level` | `visual_understanding_available` | Meaning |
| --- | --- | --- |
| `local_vlm` | `True` | Actual local Vision-Language Model answered the visual prompt. |
| `ocr_and_detection` | `False` | Local OCR text + local object/scene labels only — no VLM ran. |
| `ocr_only` | `False` | Local OCR text extraction only — scene layout was not interpreted. |
| `object_detection_only` | `False` | Local object/scene labels only — no full visual reasoning. |
| `metadata_only` | `False` | Pure-Python header metadata (`format`, `width`, `height`, `size_bytes`, `aspect_ratio`, `sha256`) only. Includes an explicit limitation notice stating JARVIS cannot claim to see image contents. |

When an explicit mode (`ocr`, `detect`, `vqa`) lacks an installed runtime, `analyze()` returns `ok: False, analyzed: False` with `OCR_MODEL_UNAVAILABLE`, `DETECTOR_MODEL_UNAVAILABLE`, or `VISION_MODEL_UNAVAILABLE`. When inference raises an error, it returns `ok: False, analyzed: False, error_code: "VISION_INFERENCE_FAILED"` and **never** pretends the image was analyzed.

---

## 3. Local OCR Execution Safety

When the `tesseract` binary is present on PATH, `_default_tesseract_ocr()` invokes it strictly with `subprocess.run(argv, shell=False, timeout=30)` against a confined UUID temporary file that is removed in the `finally` block.
