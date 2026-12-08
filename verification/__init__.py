"""Verification and conflict detection package exports."""

from verification.citation_validation import CitationCheckResult, validate_answer_citations
from verification.conflict_detection import ConflictDetector, classify_evidence_pair
from verification.evidence_verification import VerificationService

__all__ = [
    "CitationCheckResult",
    "ConflictDetector",
    "VerificationService",
    "classify_evidence_pair",
    "validate_answer_citations",
]
