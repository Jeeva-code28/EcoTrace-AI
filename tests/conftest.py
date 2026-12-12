"""Global pytest fixtures ensuring test artifacts stay isolated from workspace runtime folders."""

from __future__ import annotations

from pathlib import Path
import pytest

from core.config import get_settings


@pytest.fixture(autouse=True)
def _isolate_test_storage(
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Route UPLOADS_DIR and REPORTS_DIR to temporary directories during automated tests."""
    test_root: Path = tmp_path_factory.mktemp("ecotrace_runtime")
    uploads_dir = test_root / "uploads"
    reports_dir = test_root / "reports"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("UPLOADS_DIR", str(uploads_dir))
    monkeypatch.setenv("REPORTS_DIR", str(reports_dir))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
