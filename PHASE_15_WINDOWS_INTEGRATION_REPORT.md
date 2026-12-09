# JARVIS Phase 15 — Windows Integration Report

**Modules:** `ai_backend/devices/desktop_agent.py`, `ai_backend/devices/capability_manager.py`, `ai_backend/devices/ecosystem.py`

---

## 1. Windows Desktop Integration

- **Local Host Registration:** The Windows desktop host (`local-host`) acts as the primary orchestration center.
- **Approved Capabilities:** Filesystem operations within approved user directories (`Desktop`, `Documents`, `Downloads`), document generation (PDF, DOCX, XLSX, PPTX), controlled app launching, and allowlisted non-shell terminal commands.
- **Security Boundaries:** Strictly confines operations to user folders and blocks arbitrary shell execution (`shell=False`).
