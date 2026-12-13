# EcoTrace AI

**From scattered sustainability data to verifiable ESG intelligence.**

EcoTrace AI is a lightweight, auditable multi-agent ESG Sustainability Intelligence Platform built with Python 3.13, Streamlit, SQLite + FTS5, FastEmbed ONNX (`BAAI/bge-small-en-v1.5`), and optional Google Gemini Developer API (`google-genai`).

---

## 1. Project Overview

EcoTrace AI ingests corporate sustainability documents (PDF, Excel, Word), extracts structured ESG metrics with exact page/sheet/cell provenance, answers 500-row ESG questionnaires via Hybrid RAG with strict abstention, computes deterministic Scope 1/2/3 GHG emissions using Python `Decimal` and sourced emission factors, evaluates configurable BRSR disclosure rules, flags conflicting evidence for human review without silent selection, and generates auditable Markdown, HTML, and CSV reports.

## 2. Problem Statement

Enterprise sustainability teams face three recurring challenges across scattered reports, spreadsheets, memos, and questionnaires:
1. **Scattered Evidence:** Data is spread across PDFs, multi-sheet Excel workbooks, Word documents, and web pages, making source tracing slow and error-prone.
2. **Untrustworthy Numbers:** Inconsistent units, unsourced emission factors, and conflicting disclosures across periods or boundaries undermine auditability.
3. **Blind Compliance:** Teams struggle to separate an unindexed/missing disclosure from a genuine regulatory non-compliance finding.

## 3. Proposed Solution

EcoTrace AI acts as a verifiable digital sustainability analyst:
- **Deterministic core first:** Document extraction, SQLite FTS5 keyword search, `Decimal` emissions math, BRSR rule checks, conflict detection, and audit lineage operate 100% locally without requiring an API key.
- **Evidence-only answers:** Answers cite exact database `evidence_id`s and page/sheet/cell references, abstaining (`INSUFFICIENT_EVIDENCE`) when no supporting disclosure exists.
- **Human-in-the-loop governance:** Conflicting values are never silently resolved; both records are surfaced side-by-side for human sign-off.

## 4. Architecture

```mermaid
flowchart TB
    UI["Streamlit 7-Page Dashboard (app.py, frontend/)"] --> Services["Service Layer (services/)"]
    Services --> Agents["12-Agent Orchestration Layer (agents/)"]
    Agents --> Ingestion["Universal Extraction (pypdf, openpyxl, python-docx)"]
    Agents --> RAG["Hybrid RAG (SQLite FTS5 + FastEmbed ONNX + NumPy)"]
    Agents --> Calc["Deterministic Decimal Emissions Engine (calculations/)"]
    Agents --> Comp["Configurable Compliance Engine (BRSR)"]
    Agents --> Ver["Verification & Conflict Detection (verification/)"]
    Ingestion --> DB[("SQLite + FTS5 (15 Core Tables)")]
    RAG --> DB
    Calc --> DB
    Comp --> DB
    Ver --> DB
```

## 5. Twelve-Agent Descriptions

All 12 required agents are registered in `agents/registry.py`, persisted in `agent_registry`, typed with Pydantic input/output schemas, and executed via `OrchestratorAgent`:

| # | Agent ID | Role & Genuine Functionality |
| :---: | :--- | :--- |
| 1 | `orchestrator` | Manages DAG dependencies, saves per-agent checkpoints, handles bounded retries and resume. |
| 2 | `planner` | Converts ESG objectives into an ordered, dependency-aware task sequence. |
| 3 | `research` | Audits indexed evidence vs. questionnaire/framework requirements to identify gaps. |
| 4 | `web_search` | Optionally searches public sustainability/BRSR sources via `ddgs` when enabled. |
| 5 | `web_scraping` | Fetches HTML pages respecting `robots.txt` and rate limits; flags JS-rendered SPAs. |
| 6 | `document_extraction` | Executes PDF, Excel (hidden sheets, merged cells, formulas), and Word extraction. |
| 7 | `esg_mapping` | Maps questionnaire items to canonical ESG metrics and BRSR/GRI indicators with unit guardrails. |
| 8 | `rag` | Runs batched Hybrid RAG (FTS5 + FastEmbed), metadata filtering, deduplication, and abstention. |
| 9 | `calculation` | Executes deterministic `Decimal` Scope 1/2/3 calculations using documented emission factors. |
| 10 | `compliance` | Evaluates BRSR rules with applicability and materiality checks. |
| 11 | `verification` | Validates citations, units, boundaries, and detects conflicts without silent resolution. |
| 12 | `report_generation` | Generates auditable Markdown, HTML, and formula-safe CSV exports. |

## 6. Technology Stack

- **Language & Runtime:** Python 3.13
- **UI:** Streamlit (`#142542` Deep Navy, `#176B4D` Forest Green, `#8ED6A3` Soft Green, `#F7F9F7` Off-White, `#E8ECEA` Light Grey)
- **Database & Keyword Search:** SQLite + FTS5 (BM25) + versioned SQL migrations
- **Semantic Embeddings:** FastEmbed ONNX (`BAAI/bge-small-en-v1.5`) + NumPy
- **Document Parsers:** `pypdf`, `openpyxl`, `python-docx`, optional local Tesseract CLI adapter
- **Optional LLM:** `google-genai` SDK (with free-tier privacy notice and prompt-injection isolation)
- **Validation & Testing:** Pydantic v2, `pydantic-settings`, `pytest`, `pip-audit`

## 7. Database Design

```mermaid
erDiagram
    documents ||--o{ evidence : extracts
    questionnaires ||--o{ questions : contains
    questions ||--o{ answers : receives
    workflow_runs ||--o{ agent_runs : tracks
    agent_registry ||--o{ agent_runs : defines
    emission_factors ||--o{ calculations : parameterizes
    compliance_rules ||--o{ compliance_results : evaluates
    questions ||--o{ conflicts : flags
    conflicts ||--o{ approvals : resolved_by
    workflow_runs ||--o{ audit_events : records
```

Core tables (15 + `evidence_fts` + `schema_migrations`): `documents`, `evidence`, `questionnaires`, `questions`, `answers`, `workflow_runs`, `agent_registry`, `agent_runs`, `emission_factors`, `calculations`, `compliance_rules`, `compliance_results`, `conflicts`, `approvals`, `audit_events`.

## 8. Installation

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate
pip install -r requirements.txt
```

## 9. Environment Setup

Copy `.env.example` to `.env` and adjust values as needed:

```ini
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.8-flash
ENABLE_LLM=true
DATABASE_PATH=data/ecotrace.db
MAX_UPLOAD_MB=50
MAX_WORKFLOW_QUESTIONS=500
EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ENABLE_WEB_SEARCH=false
ENVIRONMENT=development
ENABLE_FAULT_INJECTION=true
```

> **Note:** `GEMINI_API_KEY` is optional. All core document extraction, FTS5 retrieval, `Decimal` calculations, BRSR compliance checks, conflict detection, and exports run deterministically without an API key. Treat `GEMINI_MODEL` as configurable and verify active model IDs via the Gemini API before enabling LLM synthesis.

## 10. Running the Application

```bash
streamlit run app.py
```

On Page 1 (**Executive Dashboard**), click **Load Public Demo Dataset** to ingest the curated public demo pack (`data/demo/`) and the 500-question benchmark CSV (`reference/Impactree_ESG_Questionnaire_500_Rows_draft.csv`).

## 11. Document Ingestion

- **PDF (`ingestion/pdf_reader.py`):** Extracts page-numbered digital text, metadata, and table-like rows; detects scanned/empty pages and marks unreadable pages explicitly (`UNREADABLE_SCANNED_PAGE`) when Tesseract is unavailable.
- **Excel (`ingestion/excel_reader.py`):** Dual-pass `openpyxl` extraction reading visible and hidden worksheets, merged cells, exact `A1` cell references, formulas, and cached values (explicitly recording `UNCACHED_FORMULA_VALUE` when cached values are missing).
- **Word (`ingestion/word_reader.py`):** Extracts paragraphs, structured table rows with coordinates, headers/footers, and core properties.
- **Deduplication:** SHA-256 document hashing blocks duplicate document uploads; normalized `EvidenceRecord` items preserve original `source_text` and `value_raw` untouched.

## 12. Questionnaire Processing

`services/questionnaire_service.py` dynamically imports CSV/XLSX questionnaires (preserving `question_id`, wording, and category; surfacing row-level validation errors without silent drops) and supports manual question entry. Processing runs in configurable batches (25–50 questions/batch) with progress updates, strict abstention (`INSUFFICIENT_EVIDENCE`), and human answer approval locking.

## 13. RAG Methodology

Hybrid retrieval (`retrieval/hybrid_search.py`) combines:
1. **Keyword Search:** SQLite FTS5 BM25 normalized with query-term coverage (`retrieval/keyword_search.py`).
2. **Semantic Search:** Lazy-loaded FastEmbed ONNX (`BAAI/bge-small-en-v1.5`) + NumPy cosine similarity (`retrieval/embeddings.py`, `semantic_search.py`).
3. **Reranking & Deduplication:** Filters by company, reporting year/period, facility, category, metric, and source type; boosts primary sources and numeric data; suppresses duplicate `content_hash` records (`retrieval/reranking.py`).

## 14. Calculation Methodology

`calculations/emissions.py` enforces `EMISSIONS = ACTIVITY_DATA × EMISSION_FACTOR` using Python `Decimal` and `calculations/unit_conversion.py`. Default documented factors (`data/emission_factors/default_factors.json`) include:
- **India Grid Electricity (Scope 2 Location-Based):** `0.727 tCO2e/MWh` (CEA CO2 Baseline Database v20.0, FY 2023-24) and `0.713 tCO2e/MWh` (v19.0, FY 2022-23).
- **Diesel / Natural Gas (Scope 1) & National Rail (Scope 3):** UK DESNZ / DEFRA 2024 GHG Conversion Factors.
Missing factors return `INSUFFICIENT_FACTOR_DATA`; incompatible organisational boundaries block unsafe aggregation.

## 15. Compliance Engine

`compliance/engine.py` evaluates configurable BRSR rules (`compliance/frameworks/brsr.py`, referencing SEBI BRSR & BRSR Core circulars) with applicability and materiality checks, separating `DISCLOSED`, `MISSING_DISCLOSURE`, `POTENTIAL_NON_COMPLIANCE`, `NOT_APPLICABLE`, and `NEEDS_HUMAN_REVIEW`.

## 16. Conflict Resolution

`verification/conflict_detection.py` classifies discrepancies into `VALUE_CONFLICT`, `PERIOD_MISMATCH`, `UNIT_MISMATCH`, `BOUNDARY_MISMATCH`, `ACTUAL_ESTIMATED_MISMATCH`, and `DUPLICATE_EVIDENCE`. Both conflicting evidence records are displayed side-by-side in the **Compliance & Conflict Centre** for authorised human resolution, preserving prior values in `approvals` and `audit_events`.

## 17. Agent Monitoring & Failure Recovery

`agents/orchestrator.py` persists `workflow_runs`, `agent_runs`, and `audit_events` after every agent step. In `development` mode, controlled transient fault injection (`fault_injection_agent`) can be triggered to demonstrate real failure logging, bounded retry recovery, or halting and resuming from the latest saved SQLite checkpoint. Fault injection is automatically disabled when `ENVIRONMENT=production`.

## 18. Testing

Run the full automated suite (unit, integration, benchmark, security, and 7-page Streamlit `AppTest`):

```bash
pytest tests/ -v -s
pip-audit
```

## 19. Ground-Truth Benchmark

`data/benchmark/ground_truth_benchmark.json` defines a manually curated evaluation set strictly backed by the public demo documents in `data/demo/` (`N=6` extraction fields, `N=12` questionnaire items including both verifiable disclosures and explicit abstentions). Sample sizes are disclosed transparently alongside every score.

## 20. Actual Evaluation Scores & Measured Performance

Measured on Python `3.13.17` (Windows 11 AMD64) with `ENABLE_LLM=false`:

| Metric / Benchmark | Measured Result | Scope / Notes |
| :--- | :---: | :--- |
| **Automated Test Suite (`pytest`)** | **43 / 43 passed** | Unit, integration, 12-agent audit (`docs/12_AGENT_AUDIT_REPORT.md`), strict workspace isolation (`test_workspace_isolation.py`), 500-row CSV, fault recovery, citation-gated review, security, benchmark, 7-page UI `AppTest` |
| **Dependency Audit (`pip-audit`)** | **0 known vulnerabilities** | Verified across all installed `.venv` packages |
| **Extraction Accuracy** | **100.0%** | Ground-truth sample `N=6` fields across `data/demo/` PDF/XLSX/DOCX |
| **Questionnaire Auto-Fill Accuracy** | **100.0%** | Ground-truth sample `N=12` items (6 grounded disclosures + 6 abstentions) |
| **Evidence Coverage** | **100.0%** | Answered items citing valid SQLite `evidence_id`s |
| **Citation Validation Pass Rate** | **100.0%** | All tested answers verified against DB citations |
| **Load Scaling (25 / 100 / 300 / 500 Qs)** | **0.48s / 1.81s / 5.84s / 10.70s** | Batched FTS5 Hybrid RAG (`batch_size=50`), SQLite DB size `1,088 KB` |

## 21. Deployment (Streamlit Community Cloud)

1. Push the repository to public GitHub.
2. Connect the repository at [https://share.streamlit.io/](https://share.streamlit.io/) with entrypoint `app.py`.
3. Optionally configure `GEMINI_API_KEY` and `ENVIRONMENT = "production"` in **App Settings -> Secrets**.
4. Use the in-app **Load Public Demo Dataset** button to populate the demonstration environment.

> **Persistent Storage Limitation:** Free Streamlit Community Cloud containers provide ephemeral local filesystem storage. Temporary uploads and SQLite database changes do not persist indefinitely across container sleep cycles or redeployments.

## 22. Known Limitations

See [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) for complete details:
- Scanned PDF OCR requires a local `tesseract` binary (absent on default Windows/Cloud environments; scanned pages are explicitly flagged `UNREADABLE_SCANNED_PAGE`).
- `openpyxl` preserves Excel formulas and reads cached values but cannot recalculate uncached formulas without Excel/LibreOffice (`UNCACHED_FORMULA_VALUE`).
- Lightweight HTML scraping (`requests` + `BeautifulSoup`) flags client-side JS SPAs as `JS_RENDERING_REQUIRED`.
- Streamlit Community Cloud storage is ephemeral.

## 23. Future Enhancements

- External managed PostgreSQL / object storage adapter for multi-tenant enterprise persistence.
- Expanded rule packs for GRI Universal Standards, IFRS S1/S2, and EU ESRS.
- Optional containerised headless browser / OCR worker for JavaScript-heavy portals and scanned invoice batches.
