"""Stage 1 tests for environment configuration, validation, and secret safety."""

from __future__ import annotations

import logging
import pytest

from core.config import Settings
from core.exceptions import ConfigurationError, SecurityError
from core.logging_config import configure_logging
from core.security import redact_secrets, safe_resolve_path, sanitize_csv_cell, validate_upload


def test_settings_load_without_gemini_key(tmp_path) -> None:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        DATABASE_PATH=str(tmp_path / "ecotrace.db"),
    )
    assert settings.has_gemini_key is False
    assert settings.llm_active is False
    summary = settings.safe_summary()
    assert summary["gemini_key_configured"] is False
    assert "gemini_api_key" not in summary


def test_settings_never_expose_secret_in_summary(tmp_path) -> None:
    fake_secret = "AIzaSyFakeTestSecretValue1234567890"
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY=fake_secret,
        DATABASE_PATH=str(tmp_path / "ecotrace.db"),
    )
    assert settings.has_gemini_key is True
    assert fake_secret not in str(settings.safe_summary())
    assert fake_secret not in repr(settings)


def test_settings_validation_bounds() -> None:
    with pytest.raises(ConfigurationError):
        Settings(_env_file=None, MAX_UPLOAD_MB=0)
    with pytest.raises(ConfigurationError):
        Settings(_env_file=None, MAX_WORKFLOW_QUESTIONS=2000)
    with pytest.raises(ConfigurationError):
        Settings(_env_file=None, ENVIRONMENT="invalid_env")


def test_production_disables_fault_injection() -> None:
    prod = Settings(_env_file=None, ENVIRONMENT="production", ENABLE_FAULT_INJECTION=True)
    assert prod.fault_injection_allowed is False


def test_secret_redaction_and_logging_filter(caplog: pytest.LogCaptureFixture) -> None:
    secret = "AIzaSyDummySecretForFilterTest12345"
    logger = configure_logging("INFO", known_secrets=(secret,))
    assert redact_secrets(f"key={secret}", (secret,)) == "key=***REDACTED***"

    # Verify filter scrubs record message directly
    record = logging.LogRecord("ecotrace", logging.INFO, __file__, 1, f"Using {secret}", (), None)
    for f in logger.handlers[0].filters:
        f.filter(record)
    assert secret not in record.msg
    assert "***REDACTED***" in record.msg


def test_security_upload_and_path_traversal(tmp_path) -> None:
    default_cfg = Settings(_env_file=None)
    assert default_cfg.max_upload_mb == 50
    assert validate_upload("../report.pdf", 30 * 1024 * 1024, max_upload_mb=50) == "report.pdf"
    with pytest.raises(SecurityError):
        validate_upload("script.exe", 512, max_upload_mb=50)
    with pytest.raises(SecurityError):
        validate_upload("huge.pdf", 55 * 1024 * 1024, max_upload_mb=50)
    with pytest.raises(SecurityError):
        safe_resolve_path(tmp_path, "../../etc/passwd")
    assert sanitize_csv_cell("=CMD|'/C calc'!A0") == "'=CMD|'/C calc'!A0"
