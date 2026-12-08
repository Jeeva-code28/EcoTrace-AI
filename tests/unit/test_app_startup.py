"""Stage 1 empty-state startup verification for app.py."""

from __future__ import annotations

from app import initialize_application
from core.config import Settings


def test_empty_state_application_startup(tmp_path) -> None:
    cfg = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        DATABASE_PATH=str(tmp_path / "empty_startup.db"),
        FASTEMBED_CACHE_PATH=str(tmp_path / "model_cache"),
    )
    resolved_cfg, db, repo = initialize_application(cfg)
    assert resolved_cfg.resolved_database_path.exists()
    assert db.verify_foreign_keys() == []
    counts = repo.get_dashboard_counts()
    assert all(value == 0 for value in counts.values())
