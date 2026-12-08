"""Repository for documented, versioned emission factors stored in SQLite."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import EmissionFactorRecord

DEFAULT_FACTORS_PATH: Path = PROJECT_ROOT / "data" / "emission_factors" / "default_factors.json"


class FactorRepository:
    """Loads and queries official emission factors with provenance and versioning."""

    def __init__(self, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.db = db
        self.repo = repo

    def seed_default_factors(self, json_path: Path = DEFAULT_FACTORS_PATH) -> int:
        if not json_path.exists():
            return 0
        raw_items: list[dict[str, Any]] = json.loads(json_path.read_text(encoding="utf-8"))
        for item in raw_items:
            self.repo.insert_emission_factor(
                EmissionFactorRecord(factor_id=new_id("ef"), **item)
            )
        return len(raw_items)

    def list_factors(self, scope: str | None = None) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            if scope:
                rows = conn.execute(
                    "SELECT * FROM emission_factors WHERE LOWER(scope) = LOWER(?) ORDER BY factor_code;",
                    (scope,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM emission_factors ORDER BY scope, factor_code;"
                ).fetchall()
        return [dict(r) for r in rows]

    def get_by_code(self, factor_code: str) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM emission_factors WHERE factor_code = ? ORDER BY valid_year DESC LIMIT 1;",
                (factor_code,),
            ).fetchone()
        return dict(row) if row else None

    def find_factor(
        self,
        *,
        scope: str,
        activity_keyword: str,
        region: str | None = None,
        valid_year: str | None = None,
    ) -> dict[str, Any] | None:
        factors = self.list_factors(scope=scope)
        kw = activity_keyword.strip().lower()
        candidates = [
            f for f in factors if kw in f["activity_name"].lower() or kw in f["category"].lower()
        ]
        if not candidates:
            return None

        def _rank(f: dict[str, Any]) -> tuple[int, int]:
            reg_score = 1 if region and f["region"].lower() == region.lower() else 0
            yr_score = 1 if valid_year and str(f.get("valid_year") or "") == str(valid_year) else 0
            return (reg_score, yr_score)

        candidates.sort(key=_rank, reverse=True)
        return candidates[0]
