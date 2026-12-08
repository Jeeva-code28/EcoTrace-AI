# EcoTrace AI — Architecture & Workflow Design

## 1. High-Level System Architecture

```mermaid
flowchart TB
    subgraph UI["Presentation Layer (Streamlit 7-Page Dashboard)"]
        P1["Executive Dashboard"]
        P2["Document Intelligence"]
        P3["Questionnaire Intelligence"]
        P4["Agent Monitoring"]
        P5["ESG Calculation Centre"]
        P6["Compliance & Conflict Centre"]
        P7["Audit & Reporting"]
    end

    subgraph Services["Application Service Layer (services/)"]
        S1["DocumentService & EvidenceService"]
        S2["QuestionnaireService"]
        S3["WorkflowService"]
        S4["CalculationService"]
        S5["ReportService"]
    end

    subgraph CoreEngines["Deterministic & Hybrid Engines"]
        ING["Ingestion (pypdf, openpyxl, python-docx, optional Tesseract)"]
        RET["Hybrid RAG (SQLite FTS5 + FastEmbed BGE-Small + NumPy)"]
        CALC["Decimal Emissions Engine (Scope 1/2/3 + Sourced Factors)"]
        COMP["Compliance Engine (BRSR + Extensible Frameworks)"]
        VER["Verification & Conflict Detector"]
    end

    subgraph Agents["12-Agent Orchestration Layer (agents/)"]
        REG["AgentRegistry + Typed Pydantic Schemas"]
        ORCH["1. Orchestrator"]
        PLN["2. Planner"]
        RES["3. Research"]
        WS["4. Web Search"]
        WSC["5. Web Scraping"]
        DOC["6. Document Extraction"]
        MAP["7. ESG Mapping"]
        RAG["8. RAG"]
        CAL["9. Calculation"]
        CMP["10. Compliance"]
        VRF["11. Verification"]
        REP["12. Report Generation"]
    end

    subgraph Storage["Persistence Layer (SQLite + Local Artifacts)"]
        DB[("SQLite DB + FTS5\n(15 Core Tables)")]
        VEC["NumPy Vector Cache\n(data/processed/embeddings/)"]
        RAW["Uploaded & Demo Docs\n(data/uploads/, data/demo/)"]
    end

    UI --> Services
    Services --> Agents
    Services --> CoreEngines
    Agents --> CoreEngines
    CoreEngines --> Storage
    Agents --> DB
```

---

## 2. Twelve-Agent Execution DAG & Checkpoint Flow

```mermaid
flowchart LR
    A1["1. Orchestrator\n(Checkpoints & Retries)"] --> A2["2. Planner\n(Task DAG)"]
    A2 --> A3["3. Research\n(Evidence Gap Plan)"]
    A3 -->|Optional Web| A4["4. Web Search"]
    A4 --> A5["5. Web Scraping"]
    A3 -->|Local Docs| A6["6. Document Extraction"]
    A5 --> A6
    A2 --> A7["7. ESG Mapping"]
    A6 --> A8["8. RAG Retrieval"]
    A7 --> A8
    A8 --> A9["9. Calculation"]
    A8 --> A10["10. Compliance"]
    A8 --> A11["11. Verification"]
    A9 --> A11
    A10 --> A11
    A11 --> A12["12. Report Generation"]
```

---

## 3. SQLite Relational Schema (15 Required Tables + FTS5)

```mermaid
erDiagram
    documents ||--o{ evidence : contains
    questionnaires ||--o{ questions : has
    questions ||--o{ answers : receives
    workflow_runs ||--o{ agent_runs : executes
    agent_registry ||--o{ agent_runs : defines
    workflow_runs ||--o{ answers : produces
    emission_factors ||--o{ calculations : parameterizes
    workflow_runs ||--o{ calculations : computes
    compliance_rules ||--o{ compliance_results : evaluates
    workflow_runs ||--o{ compliance_results : records
    questions ||--o{ conflicts : triggers
    conflicts ||--o{ approvals : resolved_by
    answers ||--o{ approvals : approved_by
    workflow_runs ||--o{ audit_events : logs
```

### Persistence Rules
- Foreign keys enabled (`PRAGMA foreign_keys = ON`) on every SQLite connection.
- File deduplication enforced via `UNIQUE` constraint on `documents.file_hash` (SHA-256).
- `evidence_fts` virtual FTS5 table indexes extracted evidence text, metric names, and source references for fast BM25 keyword retrieval.
- Dense embeddings (384-dim `BAAI/bge-small-en-v1.5`) are stored cleanly in chunked `.npy` index files rather than monolithic SQLite BLOBs.
- Checkpoints persist after every agent step in `workflow_runs` + `agent_runs` + `audit_events`, enabling exact resume from the last completed agent on transient failures.
