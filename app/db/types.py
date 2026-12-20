"""Cross-dialect SQLAlchemy vector column type and pure-Python vector math."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy import JSON, Dialect, Float
from sqlalchemy.types import TypeDecorator

DEFAULT_EMBEDDING_DIM = 1536

_PGVector: Any
try:
    from pgvector.sqlalchemy import Vector as _ImportedPGVector

    _PGVector = _ImportedPGVector
except ImportError:  # pragma: no cover - optional fallback when pgvector is absent
    _PGVector = None


class EmbeddingVector(TypeDecorator[list[float] | None]):
    """Store embeddings as pgvector ``vector(dim)`` on PostgreSQL and JSON on SQLite."""

    impl = JSON
    cache_ok = True

    class Comparator(TypeDecorator.Comparator[list[float] | None]):
        def cosine_distance(self, other: object) -> Any:
            return self.op("<=>", return_type=Float())(other)

        def l2_distance(self, other: object) -> Any:
            return self.op("<->", return_type=Float())(other)

        def max_inner_product(self, other: object) -> Any:
            return self.op("<#>", return_type=Float())(other)

    comparator_factory = Comparator

    def __init__(self, dim: int = DEFAULT_EMBEDDING_DIM) -> None:
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect: Dialect) -> Any:
        if dialect.name == "postgresql" and _PGVector is not None:
            return dialect.type_descriptor(_PGVector(self.dim))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: Sequence[float] | None, dialect: Dialect) -> list[float] | None:
        if value is None:
            return None
        return [float(x) for x in value]

    def process_result_value(self, value: Any, dialect: Dialect) -> list[float] | None:
        if value is None:
            return None
        return [float(x) for x in value]


def normalize_vector(values: Sequence[float]) -> list[float]:
    """L2-normalize a vector; return a float list copy if norm is zero."""

    floats = [float(v) for v in values]
    norm = math.sqrt(sum(v * v for v in floats))
    if norm <= 0.0:
        return floats
    return [v / norm for v in floats]


def cosine_similarity(left: Sequence[float] | None, right: Sequence[float] | None) -> float | None:
    """Compute bounded cosine similarity in [-1, 1], returning None if invalid."""

    if not left or not right or len(left) != len(right):
        return None
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right, strict=True):
        fa, fb = float(a), float(b)
        dot += fa * fb
        left_norm += fa * fa
        right_norm += fb * fb
    if left_norm <= 0.0 or right_norm <= 0.0:
        return None
    score = dot / (math.sqrt(left_norm) * math.sqrt(right_norm))
    return max(-1.0, min(1.0, score))


def update_centroid(
    current: Sequence[float] | None,
    addition: Sequence[float],
    *,
    existing_count: int,
) -> list[float]:
    """Incrementally update an L2-normalized centroid with one new vector."""

    new_vec = normalize_vector(addition)
    if not current or len(current) != len(new_vec) or existing_count <= 0:
        return new_vec
    base = normalize_vector(current)
    merged = [
        (base[i] * existing_count + new_vec[i]) / (existing_count + 1)
        for i in range(len(new_vec))
    ]
    return normalize_vector(merged)


__all__ = [
    "DEFAULT_EMBEDDING_DIM",
    "EmbeddingVector",
    "cosine_similarity",
    "normalize_vector",
    "update_centroid",
]
