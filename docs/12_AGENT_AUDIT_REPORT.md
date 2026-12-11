# EcoTrace AI — 12-Agent Functionality Audit Report (Post-Rectification)

**Audit Verdict:** **12 / 12 Agents `PASS`** (`0 PARTIAL`, `0 FAIL`, `0 BLOCKED`, `0 NOT TESTED`) across **40 / 40 passing `pytest` tests** (`tests/integration/test_12_agent_audit.py` + full regression suite) and live 500-question 12-agent execution (`wf_feee8e2f947648ed`, `42.20s`).

*(Note on test boundaries: Agent 4 DDGS search & Agent 5 HTTP scraping scenarios used isolated HTTP/provider doubles for deterministic offline network/timeout/HTTP-404/JS-SPA verification, while disabled-mode, invalid-URL, live local FastEmbed, SQLite FTS5, PDF/XLSX/DOCX extraction, Decimal calculation, BRSR compliance, conflict resolution, and 500-question workflow runs executed directly against real data and libraries.)*

---

## 1. Agent-by-Agent Audit Summary

| # | Agent ID | Implementation File(s) | Genuine Functionality Verified | Status |
| :---: | :--- | :--- | :--- | :---: |
| 1 | `orchestrator` | `agents/orchestrator.py`, `services/workflow_service.py` | Validates non-empty objective, syncs registry, honors Planner skip hints, executes topological DAG, saves checkpoints per step, retries transient errors, resumes from true last completed agent (`completed_sequence[-1]`), and isolates repeated runs. | `PASS` |
| 2 | `planner` | `agents/planner.py` | Rejects blank objectives, detects target ESG pillars (`Environmental`, `Social`, `Governance`), checks indexed docs & questionnaire presence, produces ordered DAG tasks, and marks unnecessary `esg_mapping`/`rag`/`web_*` steps skipped. | `PASS` |
| 3 | `research` | `agents/research.py` | Filters existing evidence by `company` and `reporting_year`, evaluates required metrics across E/S/G, emits structured `ResearchRequirementItem`s with recommended primary sources, and generates targeted queries. | `PASS` |
| 4 | `web_search` | `agents/web_search.py` | Discloses `capability_available=False` when disabled without fabricating results; skips empty queries; deduplicates URLs, records `retrieved_at` + `published_date`, separates `official` vs `secondary` tiers, and surfaces provider errors cleanly. | `PASS` |
| 5 | `web_scraping` | `agents/web_scraping.py` | Respects `robots.txt` and rate limits, extracts cleaned text + hyperlinks, follows `rel=next` pagination, timestamps retrieval, and explicitly classifies `INVALID_URL`, `BLOCKED_BY_ROBOTS`, `HTTP_ERROR`, `TIMEOUT`, `EMPTY_PAGE`, and `JS_RENDERING_REQUIRED`. | `PASS` |
| 6 | `document_extraction` | `agents/document_extraction.py`, `ingestion/` | Extracts multi-page PDFs (flags empty/scanned pages), Excel workbooks (hidden sheets, merged cells, formulas/uncached warnings, cell refs), and Word paragraphs/tables with SHA-256 deduplication and SQLite persistence. | `PASS` |
| 7 | `esg_mapping` | `agents/esg_mapping.py`, `retrieval/semantic_mapper.py` | Combines unit/exclusion guardrails + rules + FastEmbed (`rules+fastembed`); maps equivalent electricity wordings together while strictly separating `Water withdrawal`, `Water consumption`, `Water discharge`, `Scope 1`, and `Scope 2`. | `PASS` |
| 8 | `rag` | `agents/rag.py`, `retrieval/` | Executes Hybrid RAG (SQLite FTS5 BM25 + FastEmbed `BAAI/bge-small-en-v1.5`), passes company/year/period filters, removes duplicates, abstains on unsupported questions (`392/500` on demo set), and discloses `degraded_mode` when semantic is unavailable. | `PASS` |
| 9 | `calculation` | `agents/calculation.py`, `calculations/` | Deterministic `Decimal` Scope 1 (diesel, natural gas), Scope 2 (location & contractual-gated market-based), Scope 3 (rail), unit conversions, missing-factor `INSUFFICIENT_FACTOR_DATA`, negative/incompatible unit rejection, and factor provenance. | `PASS` |
| 10 | `compliance` | `agents/compliance.py`, `compliance/` | Evaluates SEBI BRSR rules with applicability & materiality checks across all 5 classifications (`DISCLOSED`, `MISSING_DISCLOSURE`, `POTENTIAL_NON_COMPLIANCE`, `NOT_APPLICABLE`, `NEEDS_HUMAN_REVIEW`). | `PASS` |
| 11 | `verification` | `agents/verification.py`, `verification/` | Checks citation existence, citation-to-answer relevance, company/period alignment, calculation reproducibility, and pairwise conflict detection (`VALUE_CONFLICT`, `PERIOD_MISMATCH`, `BOUNDARY_MISMATCH`, `ACTUAL_ESTIMATED_MISMATCH`, `DUPLICATE_EVIDENCE`). | `PASS` |
| 12 | `report_generation` | `agents/report_generation.py`, `services/report_service.py` | Generates Markdown, HTML, formula-safe CSV, and multi-sheet Excel (`.xlsx`) audit reports filtered from genuine SQLite records including calculations, compliance, conflicts, and human approvals. | `PASS` |

---

## 2. Defects Found & Rectified

All 12 discovered defects (`D-01` through `D-12`, including the circular `agents`/`services` import uncovered during isolated agent testing) have been resolved and verified with regression tests. See [DEFECT_TRACKER.md](DEFECT_TRACKER.md).

## 3. Known Limitations Remaining

- Scanned image-only PDFs are flagged `UNREADABLE_SCANNED_PAGE` when local `tesseract` is absent.
- `openpyxl` preserves formulas without recalculating uncached formula cells (`UNCACHED_FORMULA_VALUE`).
- Lightweight HTML scraper flags client-side JS SPAs as `JS_RENDERING_REQUIRED` rather than invoking headless Chromium.
- Free Streamlit Community Cloud filesystem persistence is ephemeral across restarts.
