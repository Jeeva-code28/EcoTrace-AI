"""Domain-specific exception hierarchy for EcoTrace AI."""


class EcoTraceError(Exception):
    """Base exception for all EcoTrace AI errors."""


class ConfigurationError(EcoTraceError):
    """Raised when application configuration is invalid or unsafe."""


class DatabaseError(EcoTraceError):
    """Raised on database initialization, migration, or query failure."""


class DuplicateDocumentError(EcoTraceError):
    """Raised when a document with an identical content hash already exists."""


class ValidationError(EcoTraceError):
    """Raised when input data fails schema or domain validation."""


class SecurityError(EcoTraceError):
    """Raised on path traversal, invalid upload, or unsafe input violations."""


class ExtractionError(EcoTraceError):
    """Raised when document parsing fails unrecoverably."""


class CalculationError(EcoTraceError):
    """Raised when deterministic ESG calculations encounter invalid inputs."""


class ComplianceError(EcoTraceError):
    """Raised when compliance rule loading or evaluation fails."""


class AgentExecutionError(EcoTraceError):
    """Raised when an agent fails execution."""


class TransientAgentError(AgentExecutionError):
    """Raised for retryable transient agent failures (e.g. timeouts, fault demos)."""
