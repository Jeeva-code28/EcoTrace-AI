"""Stage 5 tests for BRSR compliance classifications and applicability checks."""

from __future__ import annotations

from pathlib import Path

from compliance import ApplicabilityContext, ComplianceEngine
from core.security import compute_sha256_bytes
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import DocumentRecord, EvidenceRecord


def test_brsr_compliance_classifications(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "comp.db")
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    doc = DocumentRecord(
        document_id=new_id("doc"),
        filename="brsr.pdf",
        original_filename="brsr.pdf",
        file_extension=".pdf",
        file_path=str(tmp_path / "brsr.pdf"),
        file_size_bytes=500,
        file_hash=compute_sha256_bytes(b"brsr_test"),
        company="TechCo",
        reporting_year="2024",
    )
    repo.insert_document(doc)

    # Disclose Scope 1 & 2, and disclose an explicit regulatory penalty under Water
    ev_s1 = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id=doc.document_id,
        company="TechCo",
        metric_name="Scope 1 GHG emissions",
        metric_category="Environmental",
        value_raw="100",
        value_numeric="100",
        unit="tCO2e",
        reporting_year="2024",
        source_document="brsr.pdf",
        page_number=2,
        source_text="TechCo Scope 1 GHG emissions were 100 tCO2e in FY 2024.",
        content_hash=compute_sha256_bytes(b"s1"),
        extraction_method="pypdf_digital",
        document_hash=doc.file_hash,
    )
    ev_s2 = ev_s1.model_copy(
        update={
            "evidence_id": new_id("ev"),
            "metric_name": "Scope 2 GHG emissions",
            "source_text": "TechCo Scope 2 GHG emissions were 400 tCO2e in FY 2024.",
            "content_hash": compute_sha256_bytes(b"s2"),
        }
    )
    ev_water_penalty = ev_s1.model_copy(
        update={
            "evidence_id": new_id("ev"),
            "metric_name": "Water withdrawal",
            "source_text": "State Pollution Board issued a fine imposed for water withdrawal meter violation.",
            "content_hash": compute_sha256_bytes(b"water_pen"),
        }
    )
    repo.insert_evidence_batch([ev_s1, ev_s2, ev_water_penalty])

    engine = ComplianceEngine(db, repo)
    results = engine.evaluate_framework(
        "BRSR",
        context=ApplicabilityContext(
            company="TechCo",
            reporting_year="2024",
            has_industrial_or_water_facilities=False,  # makes BRSR-P6-E4 NOT_APPLICABLE
            scope3_material_or_leadership=False,  # makes BRSR-P6-L2 NOT_APPLICABLE
        ),
    )
    by_rule = {r.rule_id: r for r in results}

    assert by_rule["rule_brsr_p6_e7"].classification == "DISCLOSED"
    assert by_rule["rule_brsr_p6_e3"].classification == "POTENTIAL_NON_COMPLIANCE"
    assert by_rule["rule_brsr_p6_e4"].classification == "NOT_APPLICABLE"
    assert by_rule["rule_brsr_p6_l2"].classification == "NOT_APPLICABLE"
    assert by_rule["rule_brsr_p6_e9"].classification == "MISSING_DISCLOSURE"
