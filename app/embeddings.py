"""Embedding provider interface. The default is a local, free fastembed model (ONNX, no API key).

To add another provider implement `embed(texts) -> list[list[float]]` with the same dimension (models.EMBED_DIM)
and return it from get_embedder().
"""

from functools import lru_cache
from typing import Protocol

from app.config import get_settings
from app.models import EMBED_DIM


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class FastEmbedProvider:
    def __init__(self, model: str):
        from fastembed import TextEmbedding

        self.model = TextEmbedding(model_name=model)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vecs = [v.tolist() for v in self.model.embed(texts)]
        if vecs and len(vecs[0]) != EMBED_DIM:
            raise RuntimeError(f"embedding dimension {len(vecs[0])} != schema dimension {EMBED_DIM}")
        return vecs


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.embeddings_provider == "fastembed":
        return FastEmbedProvider(s.embeddings_model)
    raise RuntimeError(f"unknown embeddings provider: {s.embeddings_provider}")
