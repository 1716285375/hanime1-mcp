from __future__ import annotations

import importlib.util
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ..config import Settings
from ..models import VectorHit
from .embeddings import Embedder


@dataclass
class VectorRecord:
    id: str
    text: str
    metadata: dict[str, Any]


class VectorStore:
    def __init__(self, settings: Settings, embedder: Embedder):
        self.settings = settings
        self.embedder = embedder
        self.vector_dir = Path(settings.vector_dir)
        self.records_path = self.vector_dir / "records.json"
        self.numpy_path = self.vector_dir / "matrix.npy"
        self.faiss_path = self.vector_dir / "index.faiss"
        self.vector_dir.mkdir(parents=True, exist_ok=True)

        self.records: dict[str, VectorRecord] = {}
        self.order: list[str] = []
        self.matrix = np.zeros((0, self.embedder.dim), dtype=np.float32)
        self.faiss = None
        self.index = None
        self.backend = self._select_backend(settings.vector_backend)
        self.load()

    def _select_backend(self, requested: str) -> str:
        if requested == "numpy":
            return "numpy"
        if requested in {"auto", "faiss"} and importlib.util.find_spec("faiss"):
            import faiss

            self.faiss = faiss
            return "faiss"
        if requested == "faiss":
            raise RuntimeError("FAISS backend requested but faiss is not installed.")
        return "numpy"

    def load(self) -> None:
        if self.records_path.exists():
            data = json.loads(self.records_path.read_text(encoding="utf-8"))
            records = [VectorRecord(**item) for item in data.get("records", [])]
            self.records = {record.id: record for record in records}
            self.order = [record.id for record in records]

        if not self.records:
            return

        if self.backend == "faiss" and self.faiss_path.exists():
            self.index = self.faiss.read_index(str(self.faiss_path))
            return

        if self.backend == "numpy" and self.numpy_path.exists():
            self.matrix = np.load(self.numpy_path)
            if self.matrix.shape[0] == len(self.order):
                return

        self._rebuild()

    def upsert(self, record_id: str, text: str, metadata: dict[str, Any] | None = None) -> None:
        self.records[record_id] = VectorRecord(id=record_id, text=text, metadata=metadata or {})
        self.order = [existing_id for existing_id in self.order if existing_id != record_id]
        self.order.append(record_id)
        self._rebuild()
        self.save()

    def upsert_many(self, records: list[VectorRecord]) -> None:
        for record in records:
            self.records[record.id] = record
        self.order = list(dict.fromkeys([item for item in self.order if item in self.records] + [record.id for record in records]))
        self._rebuild()
        self.save()

    def search(self, query: str, top_k: int = 10) -> list[VectorHit]:
        if not self.order:
            return []

        query_vector = self.embedder.embed([query])
        top_k = max(1, min(top_k, len(self.order)))

        if self.backend == "faiss" and self.index is not None:
            scores, indexes = self.index.search(query_vector, top_k)
            hits: list[VectorHit] = []
            for score, index in zip(scores[0], indexes[0]):
                if index < 0:
                    continue
                record = self.records[self.order[int(index)]]
                hits.append(VectorHit(id=record.id, score=float(score), text=record.text, metadata=record.metadata))
            return hits

        scores = self.matrix @ query_vector[0]
        indexes = np.argsort(scores)[::-1][:top_k]
        return [
            VectorHit(
                id=self.order[int(index)],
                score=float(scores[int(index)]),
                text=self.records[self.order[int(index)]].text,
                metadata=self.records[self.order[int(index)]].metadata,
            )
            for index in indexes
        ]

    def save(self) -> None:
        payload = {"records": [asdict(self.records[record_id]) for record_id in self.order]}
        self.records_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if self.backend == "faiss" and self.index is not None:
            self.faiss.write_index(self.index, str(self.faiss_path))
        else:
            np.save(self.numpy_path, self.matrix)

    def _rebuild(self) -> None:
        texts = [self.records[record_id].text for record_id in self.order]
        self.matrix = self.embedder.embed(texts) if texts else np.zeros((0, self.embedder.dim), dtype=np.float32)

        if self.backend == "faiss":
            self.index = self.faiss.IndexFlatIP(self.embedder.dim)
            if len(self.matrix):
                self.index.add(self.matrix)
