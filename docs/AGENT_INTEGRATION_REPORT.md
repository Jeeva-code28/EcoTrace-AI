# EcoTrace AI — 12-Agent Integration & Fault-Recovery Report

## 1. End-to-End 500-Question Cross-Agent Workflow (`wf_feee8e2f947648ed`)

Executed end-to-end against real ingested documents in `data/demo/` (`infosys_public_esg_summary_fy23.pdf`, `infosys_activity_metrics_fy23.xlsx`, `infosys_governance_policy_fy23.docx`) and `reference/Impactree_ESG_Questionnaire_500_Rows_draft.csv` (`500` questions) with `ENABLE_LLM=false` and **FastEmbed semantic search enabled (`BAAI/bge-small-en-v1.5`)**:

| Step | Agent | Status | Duration (ms) | Verified Output Summary |
| :---: | :--- | :--- | :---: | :--- |
| 1 | `orchestrator` | `COMPLETED` | `42,195.95` | Coordinated 12-agent DAG (`8` executed, `3` skipped, `0` failed) |
| 2 | `planner` | `COMPLETED` | `8.18` | Planned 10 worker tasks for Environmental, Social, Governance (`2` optional skipped) |
| 3 | `research` | `COMPLETED` | `23.31` | Identified `16` missing ESG metrics out of `25` scoped metrics |
| 4 | `web_search` | `SKIPPED` | `0.00` | Skipped per Planner (`ENABLE_WEB_SEARCH=false`) |
| 5 | `web_scraping` | `SKIPPED` | `0.00` | Skipped per Planner (no external URLs queued) |
| 6 | `document_extraction` | `SKIPPED` | `8.48` | Recognized 3 demo docs already indexed (`0.443s` on fresh ingestion) |
| 7 | `esg_mapping` | `COMPLETED` | `8,559.57` | Mapped `500 / 500` questions via `rules+fastembed` |
| 8 | `rag` | `COMPLETED` | `30,667.62` | `hybrid (FTS5 + FastEmbed)`: `108` grounded (`NEEDS_REVIEW`), `392` abstained (`INSUFFICIENT_EVIDENCE`) |
| 9 | `calculation` | `COMPLETED` | `128.52` | Computed `12000 MWh * 0.727 = 8724.0000 tCO2e` (CEA v20) |
| 10 | `compliance` | `COMPLETED` | `309.78` | Evaluated `9` BRSR rules (`DISCLOSED: 2`, `MISSING_DISCLOSURE: 6`, `NEEDS_HUMAN_REVIEW: 1`) |
| 11 | `verification` | `COMPLETED` | `1,592.08` | Verified `500 / 500` citations, reproduced `1 / 1` calculation, scanned conflicts |
| 12 | `report_generation` | `COMPLETED` | `321.83` | Produced MD, HTML, CSV, and `.xlsx` reports from SQLite |

---

## 2. Scaling & Load Tests (25 / 100 / 300 / 500 Questions)

- Full 12-agent workflow executed cleanly across `25`, `100`, `300`, and `500` questions (`test_part5_and_part6_e2e_500q_workflow_and_8_fault_scenarios` in [test_12_agent_audit.py](file:///d:/ECOTRACE_AI/tests/integration/test_12_agent_audit.py)).
- FTS5-only batch load timings (`test_load_and_accuracy.py`): `25Q = 0.477s`, `100Q = 1.805s`, `300Q = 5.844s`, `500Q = 10.703s`.

---

## 3. Fault-Injection & Recovery Verification (All 8 Scenarios)

| # | Scenario Tested | Verification Method | Result |
| :---: | :--- | :--- | :---: |
| 1 | Web Search failure | Fault injection + mocked `ConnectionError` raising `TransientAgentError` | `PASS` (recorded `FAILED`, retried once, recovered) |
| 2 | Web Scraping timeout | `requests.Timeout` + fault injection | `PASS` (`TIMEOUT` recorded cleanly; workflow retry recovered) |
| 3 | Document extraction failure | Missing file (`ExtractionError`) + fault injection | `PASS` (failed cleanly, retried once, recovered) |
| 4 | Embedding model unavailability | Patched `EmbeddingService._ensure_model -> False` | `PASS` (`degraded_mode=True`, fell back to `keyword (FTS5)`) |
| 5 | Gemini API quota exhaustion | Mocked `429 RESOURCE_EXHAUSTED` in `GeminiClientService` | `PASS` (retried boundedly, preserved local fallback) |
| 6 | Calculation error | Negative activity & incompatible unit + fault injection | `PASS` (`error_count=2` rejected; transient retry recovered) |
| 7 | Database / missing checkpoint error | Non-existent `workflow_run_id` resume + FK constraint test | `PASS` (raised clean error, rolled back safely) |
| 8 | Report generation failure | Controlled fault injection on `report_generation` | `PASS` (checkpoint before report preserved, retry recovered) |

---

## 4. Dashboard & Automated Test Totals

- **Automated Test Suite (`pytest tests/ -v`):** **40 / 40 passed** (`2m 13s`), including `test_all_seven_streamlit_pages_render_and_execute` (`AppTest` across all 7 UI modules).
