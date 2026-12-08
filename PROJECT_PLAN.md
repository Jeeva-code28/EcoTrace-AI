# EcoTrace AI — Master Project Plan

**Product:** EcoTrace AI — *From scattered sustainability data to verifiable ESG intelligence*  
**Workspace:** `d:\ECOTRACE_AI`  
**Runtime:** Python 3.13.17 (Windows 11 AMD64) | Primary Hosting Target: Streamlit Community Cloud (`https://share.streamlit.io/`)

---

## Environment & Inspection Baseline (Stage 0)

- **OS / CPU:** Windows 11 (`10.0.26300`), AMD64 (64-bit)
- **Python:** `3.13.17` CPython
- **Memory:** `13.85 GB` total, `1.36 GB` available at baseline -> enforces lazy ONNX loading and lightweight dependencies
- **Storage:** `D:` ~62.5 GB free, `C:` ~388 MB free -> `.venv`, `pip` cache, and FastEmbed model cache stored on `D:`
- **Reference Inputs Verified:**
  - `reference/ESG_Assignment_Task- Impactree.ai.pdf` (3 pages)
  - `reference/Impactree_ESG_Questionnaire_500_Rows_draft.csv` (500 rows, 21 columns: 15 question-definition fields + 6 pre-existing draft columns; 3 categories, 15 subcategories, 100 metrics × 5 question types; 0 duplicate IDs/texts)
- **Local Tools:** `git`, `docker`, `uv` installed; `tesseract` NOT installed; no `.env` or API keys configured

---

## Development Stages & Milestones

| Stage | Milestone | Key Deliverables | Exit Gate |
| :--- | :--- | :--- | :--- |
| **Stage 0** | Requirement Analysis & Planning | `PROJECT_RULES.md`, `PROJECT_PLAN.md`, `TASK_TRACKER.md`, `REQUIREMENT_TRACEABILITY.md`, `ARCHITECTURE.md`, `KNOWN_LIMITATIONS.md` | User review & approval |
| **Stage 1** | Project Foundation & Database | Drive `D:` `.venv`, directory layout, `.env.example`, `core/config.py`, `database/` (15 tables + FTS5 + migrations), minimal `app.py` | Clean DB init, FK checks, config safety, empty-state startup tests pass |
| **Stage 2** | Document Intelligence & Extraction | PDF (`pypdf` + optional Tesseract adapter), Excel (`openpyxl` formulas/hidden/merged), Word (`python-docx`), normalized evidence & Evidence Viewer | 10 real-document extraction & edge-case tests pass without Gemini |
| **Stage 3** | Questionnaire Intelligence & Hybrid RAG | Dynamic CSV/XLSX importer (500 rows), SQLite FTS5 + FastEmbed `BAAI/bge-small-en-v1.5`, evidence filtering/ranking/dedup, abstention, optional `google-genai` | 500-question import, semantic mapping, hybrid retrieval & export tests pass |
| **Stage 4** | Twelve Real Agents | Agent registry, typed Pydantic I/O, DAG dependencies, sequential/bounded execution for all 12 required agents | All 12 agents registered, executed on real tasks, persisted logs/failures |
| **Stage 5** | Calculations, Compliance & Conflicts | `Decimal` Scope 1/2/3 engine + sourced factors, BRSR compliance framework, conflict classifier + human approval workflow | Arithmetic, missing factor, boundary/period conflict & approval tests pass |
| **Stage 6** | Enterprise Dashboard UI/UX | 7-page Streamlit app (`#142542`, `#176B4D`, `#8ED6A3`, `#F7F9F7`, `#E8ECEA`) wired to real services and DB records | Every control functional, zero fake metrics, real evidence lineage displayed |
| **Stage 7** | Observability & Failure Recovery | Workflow checkpoints, bounded retries, audit events, dev-only fault injection recovery demonstration | Controlled failure -> checkpoint -> retry -> recovery verified |
| **Stage 8** | Testing, Ground Truth & Performance | 26-area automated test suite, verified public-doc ground-truth benchmark, runtime/memory metrics, 25/100/300/500 load tests | Reproducible test & benchmark results recorded honestly |
| **Stage 9** | Security & Product Hardening | Upload/path/CSV-injection/HTML/SQL/prompt-injection controls, `pip-audit`, production mode disabling fault injection | Dependency audit & security test suite pass |
| **Stage 10** | Documentation & GitHub Release | Complete `README.md` with Mermaid diagrams, clean repo audit (no secrets/caches/private files) | User approval before creating/pushing public GitHub repository |
| **Stage 11** | Cloud Deployment & Acceptance | Deploy to Streamlit Community Cloud, configure Streamlit secrets & demo DB, test every live page via browser | Live public URL verified end-to-end |
