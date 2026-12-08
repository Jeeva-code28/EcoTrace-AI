"""Lazy-loaded local ONNX embeddings (FastEmbed) with incremental NumPy index persistence."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Sequence

import numpy as np

from core.config import Settings

logger = logging.getLogger("ecotrace.embeddings")


class EmbeddingService:
    """Manages lazy FastEmbed ONNX model loading and NumPy vector index storage."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.index_dir: Path = settings.processed_dir / "embeddings"
        self.vectors_path: Path = self.index_dir / "vectors.npy"
        self.meta_path: Path = self.index_dir / "index.json"
        self._model: object | None = None
        self._init_error: str | None = None
        self._load_attempted: bool = False

    @property
    def is_available(self) -> bool:
        if not self._load_attempted:
            self._ensure_model()
        return self._model is not None

    @property
    def last_error(self) -> str | None:
        return self._init_error

    def _ensure_model(self) -> bool:
        if self._model is not None:
            return True
        if self._load_attempted:
            return False
        self._load_attempted = True
        try:
            from fastembed import TextEmbedding  # type: ignore

            cache_dir = self.settings.resolved_fastembed_cache_path
            cache_dir.mkdir(parents=True, exist_ok=True)
            self._model = TextEmbedding(
                model_name=self.settings.embedding_model,
                cache_dir=str(cache_dir),
            )
            return True
        except Exception as exc:
            self._init_error = f"FastEmbed unavailable ({type(exc).__name__}: {exc})"
            logger.warning("FastEmbed lazy init failed; falling back to keyword retrieval. %s", self._init_error)
            return False

    def embed_texts(self, texts: Sequence[str], batch_size: int = 32) -> np.ndarray | None:
        """Generate L2-normalized float32 embeddings in small batches."""
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        if not self._ensure_model() or self._model is None:
            return None

        vectors = list(self._model.embed(list(texts), batch_size=batch_size))  # type: ignore[attr-defined]
        arr = np.asarray(vectors, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1.0, norms)
        return arr / norms

    def load_index(self) -> tuple[list[str], np.ndarray]:
        """Load persisted evidence IDs and normalized vectors from disk."""
        if not self.meta_path.exists() or not self.vectors_path.exists():
            return [], np.zeros((0, 0), dtype=np.float32)
        try:
            ids: list[str] = json.loads(self.meta_path.read_text(encoding="utf-8"))
            vecs = np.load(self.vectors_path, allow_pickle=False)
            if len(ids) != len(vecs):
                return [], np.zeros((0, 0), dtype=np.float32)
            return ids, vecs.astype(np.float32, copy=False)
        except Exception:
            return [], np.zeros((0, 0), dtype=np.float32)

    def sync_evidence_vectors(self, evidence_rows: list[dict[str, object]], batch_size: int = 32) -> int:
        """Embed only newly added evidence records and persist updated NumPy index."""
        if not evidence_rows:
            return 0
        self.index_dir.mkdir(parents=True, exist_ok=True)
        existing_ids, existing_vecs = self.load_index()
        known_set = set(existing_ids)

        missing = [r for r in evidence_rows if str(r["evidence_id"]) not in known_set]
        if not missing:
            return 0

        texts = [
            f"{r.get('metric_name') or ''} {r.get('metric_category') or ''} {r.get('source_text') or ''}".strip()
            for r in missing
        ]
        new_vecs = self.embed_texts(texts, batch_size=batch_size)
        if new_vecs is None or len(new_vecs) == 0:
            return 0

        new_ids = [str(r["evidence_id"]) for r in missing]
        if existing_ids and existing_vecs.size > 0:
            combined_vecs = np.vstack([existing_vecs, new_vecs])
            combined_ids = existing_ids + new_ids
        else:
            combined_vecs = new_vecs
            combined_ids = new_ids

        np.save(self.vectors_path, combined_vecs.astype(np.float32), allow_pickle=False)
        self.meta_path.write_text(json.dumps(combined_ids), encoding="utf-8")
        return len(new_ids)
