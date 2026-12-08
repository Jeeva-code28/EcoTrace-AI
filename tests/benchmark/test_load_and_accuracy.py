"""Stage 8 reproducible ground-truth benchmark and 25/100/300/500 question load tests."""

from __future__ import annotations

import time
from pathlib import Path

from core.config import PROJECT_ROOT, Settings
from database import DatabaseManager, EcoTraceRepository
from services.benchmark_service import BenchmarkService
from services.demo_loader import load_public_demo_dataset
from services.questionnaire_service import QuestionnaireService


def test_ground_truth_benchmark_and_load_scaling(tmp_path: Path, capsys) -> None:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        DATABASE_PATH=str(tmp_path / "benchmark.db"),
        FASTEMBED_CACHE_PATH=str(PROJECT_ROOT / "data" / "processed" / "model_cache"),
    )
    settings.ensure_runtime_directories()
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    t0 = time.perf_counter()
    demo_res = load_public_demo_dataset(settings, db, repo)
    ingest_sec = round(time.perf_counter() - t0, 3)
    assert demo_res["ingested_docs"] == 3
    assert demo_res["questionnaire_questions"] == 500
    qid = demo_res["questionnaire_id"]

    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    bench_svc = BenchmarkService(settings, db, repo)

    # Load scaling across 25, 100, 300, and 500 questions
    timings: dict[int, float] = {}
    for target_n in (25, 100, 300, 500):
        t_start = time.perf_counter()
        batch_res = q_svc.process_questionnaire(qid, batch_size=50, max_questions=target_n)
        timings[target_n] = round(time.perf_counter() - t_start, 3)
        assert batch_res.processed_count == target_n

    eval_res = bench_svc.evaluate_ground_truth(questionnaire_id=qid)
    db_size_kb = round(settings.resolved_database_path.stat().st_size / 1024.0, 2)

    print(
        f"\n[BENCHMARK] Ingest={ingest_sec}s | LoadTimings={timings} | DB={db_size_kb}KB | "
        f"ExtractionAcc={eval_res.extraction_accuracy_pct}% (N={eval_res.extraction_sample_size}) | "
        f"QuestionnaireAcc={eval_res.questionnaire_accuracy_pct}% (N={eval_res.benchmark_sample_size}) | "
        f"EvidenceCoverage={eval_res.evidence_coverage_pct}% | ValidationPassRate={eval_res.validation_pass_rate_pct}%"
    )

    assert eval_res.extraction_accuracy_pct == 100.0
    assert eval_res.questionnaire_accuracy_pct is not None and eval_res.questionnaire_accuracy_pct >= 80.0
    assert eval_res.evidence_coverage_pct == 100.0
    assert eval_res.validation_pass_rate_pct == 100.0

    # Clean up test uploads
    for d in repo.list_documents():
        Path(d["file_path"]).unlink(missing_ok=True)
