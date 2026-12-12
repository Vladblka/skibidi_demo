"""БД новостей: у каждой новости всегда есть вектор (инвариант).

Пайплайн новости не кодирует. Единственное место, где считаются их эмбеддинги, —
scripts/precompute_news_embeddings.py. При загрузке проверяется контракт: вектор есть у всех,
длина равна размерности текущей модели. Нарушение — NewsEmbeddingError, без молчаливых пропусков.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator

from common import ensure_aware

log = logging.getLogger("newsai.news")


class NewsEmbeddingError(RuntimeError):
    """Нарушен контракт векторов новостей."""


class NewsArticle(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    source_id: int | None = None
    title: str = ""
    body: str = ""
    published_at: datetime | None = None
    status: str = "processed"
    raw_meta: dict[str, Any] = Field(default_factory=dict)
    embedding: list[float]

    @field_validator("id", mode="before")
    @classmethod
    def _id_str(cls, v: Any) -> str:
        return str(v)

    @property
    def url(self) -> str | None:
        return self.raw_meta.get("guid")

    @property
    def source_name(self) -> str | None:
        return self.raw_meta.get("source_name")

    @property
    def tags(self) -> list[str]:
        return list(self.raw_meta.get("tags") or [])


class NewsRepository(Protocol):
    def matrix(self) -> np.ndarray: ...
    def ids(self) -> list[str]: ...
    def by_ids(self, ids: Iterable[str]) -> list[NewsArticle]: ...
    def all(self) -> list[NewsArticle]: ...


def check_embedding_contract(articles: list[NewsArticle], dim: int) -> None:
    """Вектор обязателен у всех и его длина равна dim модели."""
    bad_len = [a for a in articles if len(a.embedding) != dim]
    if bad_len:
        raise NewsEmbeddingError(
            f"векторы новостей ({len(bad_len)} из {len(articles)}) не совпадают с моделью: "
            f"ожидается {dim}, например у id={bad_len[0].id} длина {len(bad_len[0].embedding)}. "
            f"Пересчитайте: python scripts/precompute_news_embeddings.py")


class InMemoryNewsRepository:
    def __init__(self, articles: list[NewsArticle], dim: int):
        if not articles:
            self._articles: list[NewsArticle] = []
            self._by_id: dict[str, NewsArticle] = {}
            self._matrix = np.zeros((0, dim), dtype=np.float32)
            self.dim = dim
            return
        check_embedding_contract(articles, dim)
        self._articles = list(articles)
        self._by_id = {a.id: a for a in self._articles}
        self.dim = dim
        self._matrix = np.asarray([a.embedding for a in self._articles], dtype=np.float32)

    @classmethod
    def from_json(cls, path: str | Path, dim: int) -> "InMemoryNewsRepository":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = data["articles"] if isinstance(data, dict) else data
        return cls([NewsArticle.model_validate(r) for r in rows], dim)

    def matrix(self) -> np.ndarray:
        return self._matrix

    def ids(self) -> list[str]:
        return [a.id for a in self._articles]

    def all(self) -> list[NewsArticle]:
        return list(self._articles)

    def by_ids(self, ids: Iterable[str]) -> list[NewsArticle]:
        return [self._by_id[i] for i in ids if i in self._by_id]

    def __len__(self) -> int:
        return len(self._articles)

    def select(self, now: datetime, recency_days: int, status: str,
               naive_offset_hours: int = 3) -> tuple[list[NewsArticle], np.ndarray, dict[str, int]]:
        """Фильтр по статусу и свежести. Возвращает статьи, матрицу векторов и статистику отсева."""
        cutoff = ensure_aware(now, naive_offset_hours) - timedelta(days=recency_days)
        keep, rows, by_status = [], [], 0
        for idx, art in enumerate(self._articles):
            if status and art.status != status:
                by_status += 1
                continue
            if art.published_at is not None:
                if ensure_aware(art.published_at, naive_offset_hours) < cutoff:
                    continue
            keep.append(art)
            rows.append(self._matrix[idx])
        matrix = np.vstack(rows) if rows else np.zeros((0, self.dim), dtype=np.float32)
        stats = {"filtered_by_recency": len(self._articles) - len(keep) - by_status,
                 "filtered_by_status": by_status}
        return keep, matrix, stats


class PgVectorNewsRepository:
    """Скелет для продакшена: pgvector + SQL. Внешних зависимостей не тянет.

    Ожидаемая схема и запрос (для реализации в backend):

        CREATE TABLE news (
            id           BIGINT PRIMARY KEY,
            source_id    BIGINT,
            title        TEXT NOT NULL,
            body         TEXT NOT NULL,
            published_at TIMESTAMPTZ NOT NULL,
            status       TEXT NOT NULL,
            raw_meta     JSONB NOT NULL DEFAULT '{}',
            embedding    vector(768) NOT NULL      -- размерность модели эмбеддингов
        );
        CREATE INDEX news_embedding_idx ON news USING ivfflat (embedding vector_cosine_ops);

        -- поиск по одной теме; :q — вектор темы, нормированный, как и значения в embedding
        SELECT id, title, body, published_at, raw_meta,
               1 - (embedding <=> :q) AS cosine
        FROM news
        WHERE status = :status AND published_at >= :cutoff
        ORDER BY embedding <=> :q
        LIMIT :k;

    Отдельный NewsRepository.matrix() для pgvector не нужен: поиск идёт на стороне БД,
    и retrieval.py использует метод search_by_vector(), который реализация может предоставить.
    """

    def __init__(self, dsn: str, dim: int):
        raise NotImplementedError(
            "PgVectorNewsRepository не реализован: используйте InMemoryNewsRepository "
            "или реализуйте SQL из docstring в backend")
