from __future__ import annotations

import hashlib
import importlib.util
from abc import ABC, abstractmethod

import numpy as np

from ..config import Settings


class Embedder(ABC):
    dim: int

    @abstractmethod
    def embed(self, texts: list[str]) -> np.ndarray:
        raise NotImplementedError


class HashingEmbedder(Embedder):
    def __init__(self, dim: int):
        self.dim = dim

    def embed(self, texts: list[str]) -> np.ndarray:
        matrix = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            self._embed_one(text, matrix[row])
        return matrix

    def _embed_one(self, text: str, vector: np.ndarray) -> None:
        text = (text or "").lower()
        if not text:
            return
        tokens: list[str] = []
        for n in (2, 3, 4):
            if len(text) <= n:
                tokens.append(text)
            else:
                tokens.extend(text[index : index + n] for index in range(len(text) - n + 1))
        for token in tokens:
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "little", signed=False)
            index = value % self.dim
            sign = 1.0 if (value >> 8) & 1 else -1.0
            vector[index] += sign
        norm = np.linalg.norm(vector)
        if norm > 0:
            vector /= norm


class SentenceTransformerEmbedder(Embedder):
    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model_name)
        probe = self.model.encode(["probe"], normalize_embeddings=True)
        self.dim = int(probe.shape[1])

    def embed(self, texts: list[str]) -> np.ndarray:
        vectors = self.model.encode(texts, normalize_embeddings=True)
        return np.asarray(vectors, dtype=np.float32)


class OllamaEmbedder(Embedder):
    def __init__(self, model_name: str, base_url: str):
        try:
            from langchain_ollama import OllamaEmbeddings
        except ImportError as exc:
            raise RuntimeError("Ollama embeddings require: uv sync --extra langchain") from exc

        self.model = OllamaEmbeddings(model=model_name, base_url=base_url)
        probe = self.model.embed_query("probe")
        self.dim = len(probe)

    def embed(self, texts: list[str]) -> np.ndarray:
        vectors = self.model.embed_documents(texts)
        return _normalize(np.asarray(vectors, dtype=np.float32))


def create_embedder(settings: Settings) -> Embedder:
    model = settings.embedding_model.strip()
    model_lower = model.lower()
    if model_lower.startswith("ollama:"):
        return OllamaEmbedder(model.split(":", 1)[1].strip(), settings.ollama_base_url)
    if model_lower == "nomic-embed-text":
        return OllamaEmbedder(model, settings.ollama_base_url)
    if model_lower == "hashing":
        return HashingEmbedder(settings.vector_dim)
    if model and importlib.util.find_spec("sentence_transformers"):
        return SentenceTransformerEmbedder(model)
    raise RuntimeError(
        f"Embedding model '{model}' cannot be initialized. "
        "Use 'ollama:nomic-embed-text', install the embeddings extra for sentence-transformers, "
        "or explicitly set HANIME_AGENT_EMBEDDING_MODEL=hashing for local development."
    )


def _normalize(vectors: np.ndarray) -> np.ndarray:
    if vectors.size == 0:
        return vectors
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1
    return vectors / norms
