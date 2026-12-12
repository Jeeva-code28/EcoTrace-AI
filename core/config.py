"""Environment-based configuration with safe validation and secret isolation."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from core.exceptions import ConfigurationError

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent


def _read_streamlit_secret(key: str) -> str | None:
    """Safely read a secret from Streamlit secrets when running inside Streamlit."""
    try:
        import streamlit as st  # type: ignore

        if hasattr(st, "secrets") and key in st.secrets:
            val = str(st.secrets[key]).strip()
            return val or None
    except Exception:
        return None
    return None


class Settings(BaseSettings):
    """Validated application configuration for EcoTrace AI."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    gemini_api_key: SecretStr | None = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.8-flash", alias="GEMINI_MODEL")
    enable_llm: bool = Field(default=True, alias="ENABLE_LLM")
    database_path: str = Field(default="data/ecotrace.db", alias="DATABASE_PATH")
    max_upload_mb: int = Field(default=50, alias="MAX_UPLOAD_MB")
    max_workflow_questions: int = Field(default=500, alias="MAX_WORKFLOW_QUESTIONS")
    embedding_model: str = Field(default="BAAI/bge-small-en-v1.5", alias="EMBEDDING_MODEL")
    enable_web_search: bool = Field(default=False, alias="ENABLE_WEB_SEARCH")

    environment: str = Field(default="development", alias="ENVIRONMENT")
    enable_fault_injection: bool = Field(default=True, alias="ENABLE_FAULT_INJECTION")
    fastembed_cache_path: str = Field(
        default="data/processed/model_cache", alias="FASTEMBED_CACHE_PATH"
    )
    uploads_dir_path: str = Field(default="data/uploads", alias="UPLOADS_DIR")
    reports_dir_path: str = Field(default="reports", alias="REPORTS_DIR")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def _empty_secret_to_none(cls, value: Any) -> Any:
        if value is None:
            return _read_streamlit_secret("GEMINI_API_KEY")
        if isinstance(value, str) and not value.strip():
            return _read_streamlit_secret("GEMINI_API_KEY")
        return value

    @field_validator("max_upload_mb")
    @classmethod
    def _validate_upload_mb(cls, value: int) -> int:
        if value < 1 or value > 200:
            raise ConfigurationError("MAX_UPLOAD_MB must be between 1 and 200.")
        return value

    @field_validator("max_workflow_questions")
    @classmethod
    def _validate_workflow_questions(cls, value: int) -> int:
        if value < 1 or value > 1000:
            raise ConfigurationError("MAX_WORKFLOW_QUESTIONS must be between 1 and 1000.")
        return value

    @field_validator("environment")
    @classmethod
    def _validate_environment(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"development", "test", "production"}:
            raise ConfigurationError("ENVIRONMENT must be development, test, or production.")
        return normalized

    @property
    def resolved_database_path(self) -> Path:
        raw = Path(self.database_path)
        return raw if raw.is_absolute() else (PROJECT_ROOT / raw).resolve()

    @property
    def resolved_fastembed_cache_path(self) -> Path:
        raw = Path(self.fastembed_cache_path)
        return raw if raw.is_absolute() else (PROJECT_ROOT / raw).resolve()

    @property
    def uploads_dir(self) -> Path:
        raw = Path(self.uploads_dir_path)
        return raw if raw.is_absolute() else (PROJECT_ROOT / raw).resolve()

    @property
    def processed_dir(self) -> Path:
        return (PROJECT_ROOT / "data" / "processed").resolve()

    @property
    def reports_dir(self) -> Path:
        raw = Path(self.reports_dir_path)
        return raw if raw.is_absolute() else (PROJECT_ROOT / raw).resolve()

    @property
    def has_gemini_key(self) -> bool:
        val = self.get_gemini_secret_value()
        return bool(val and val.strip())

    @property
    def llm_active(self) -> bool:
        return self.enable_llm and self.has_gemini_key

    @property
    def fault_injection_allowed(self) -> bool:
        """Never allow controlled fault injection in production mode."""
        return self.environment != "production" and self.enable_fault_injection

    def get_gemini_secret_value(self) -> str | None:
        if self.gemini_api_key is not None:
            if isinstance(self.gemini_api_key, str):
                cleaned = self.gemini_api_key.strip()
                if cleaned:
                    return cleaned
            else:
                cleaned = self.gemini_api_key.get_secret_value().strip()
                if cleaned:
                    return cleaned
        return _read_streamlit_secret("GEMINI_API_KEY")

    def safe_summary(self) -> dict[str, Any]:
        """Return non-sensitive configuration summary safe for UI and logs."""
        return {
            "gemini_key_configured": self.has_gemini_key,
            "gemini_model": self.gemini_model,
            "enable_llm": self.enable_llm,
            "llm_active": self.llm_active,
            "database_path": str(self.resolved_database_path),
            "max_upload_mb": self.max_upload_mb,
            "max_workflow_questions": self.max_workflow_questions,
            "embedding_model": self.embedding_model,
            "enable_web_search": self.enable_web_search,
            "environment": self.environment,
            "fault_injection_allowed": self.fault_injection_allowed,
            "fastembed_cache_path": str(self.resolved_fastembed_cache_path),
        }

    def check_gemini_model_availability(self) -> tuple[bool, str]:
        """Check via google-genai whether configured model is reachable and valid."""
        api_key = self.get_gemini_secret_value()
        if not self.enable_llm:
            return False, "LLM disabled via ENABLE_LLM=false."
        if not api_key:
            return False, "GEMINI_API_KEY not configured; deterministic local mode active."
        try:
            from google import genai  # type: ignore

            client = genai.Client(api_key=api_key)
            available = []
            for model in client.models.list():
                name = getattr(model, "name", "") or ""
                short_name = name.removeprefix("models/")
                available.append(short_name)
            if self.gemini_model in available:
                return True, f"Model '{self.gemini_model}' verified available."
            return (
                False,
                f"Configured model '{self.gemini_model}' not found in available models; "
                "update GEMINI_MODEL in .env or Streamlit secrets.",
            )
        except Exception as exc:
            return False, f"Gemini availability check skipped/failed ({type(exc).__name__})."

    def ensure_runtime_directories(self) -> None:
        """Create required local directories and pin cache env vars to Drive D / project."""
        for path in (
            self.resolved_database_path.parent,
            self.resolved_fastembed_cache_path,
            self.uploads_dir,
            self.processed_dir,
            self.processed_dir / "embeddings",
            self.reports_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("FASTEMBED_CACHE_PATH", str(self.resolved_fastembed_cache_path))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated Settings instance."""
    return Settings()
