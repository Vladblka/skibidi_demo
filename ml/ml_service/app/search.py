"""Поиск похожих событий: pgvector в БД alfa-meganews или локальный JSON-фолбэк.

В БД события лежат в таблице events с вектором embedding_search (312, префикс search_document:).
Локальный фолбэк нужен, чтобы сервис можно было запустить без Postgres на демо-данных.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

log = logging.getLogger(__name__)


@dataclass
class Hit:
    event_id: str
    title: str
    summary: str
    url: str = ""
    matched_to: dict[str, float] = field(default_factory=dict)
    score: float = 0.0


class EventSearch(Protocol):
    def search(self, vectors: np.ndarray, topic_ids: list[str], k: int,
               min_similarity: float, exclude_id: str | None = None) -> list[Hit]:
        ...


class InMemoryEventSearch:
    """Фолбэк: JSON со списком событий и готовыми векторами (как их таблица events, но в файле)."""

    def __init__(self, path: str | Path, dim: int):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = data["events"] if isinstance(data, dict) else data
        self.rows = rows
        vectors = [r.get("embedding") for r in rows]
        for r, v in zip(rows, vectors):
            if not v or len(v) != dim:
                raise ValueError(
                    f"событие {r.get('id')!r}: ожидался вектор длиной {dim}, "
                    f"получено {len(v) if v else 0}. Пересчитайте файл скриптом "
                    f"scripts/build_ml_events.py")
        self.matrix = np.asarray(vectors, dtype=np.float32)
        log.info("[search] in-memory события: %d, dim=%d", len(rows), dim)

    def search(self, vectors, topic_ids, k, min_similarity, exclude_id=None,
               allowed_ids: set[str] | None = None) -> list[Hit]:
        merged: dict[int, dict[str, float]] = {}
        for vec, tid in zip(vectors, topic_ids):
            scores = self.matrix @ vec
            idx = np.argsort(-scores)[:k]
            for i in idx:
                if float(scores[i]) < min_similarity:
                    break
                if exclude_id is not None and str(self.rows[i].get("id")) == str(exclude_id):
                    continue
                if allowed_ids is not None and str(self.rows[i].get("id")) not in allowed_ids:
                    continue
                merged.setdefault(int(i), {})[tid] = round(float(scores[i]), 4)
        hits = []
        for i, matched in merged.items():
            row = self.rows[i]
            hits.append(Hit(event_id=str(row.get("id")), title=row.get("title", ""),
                            summary=row.get("summary", ""), url=row.get("url", ""),
                            matched_to=matched, score=round(sum(matched.values()), 4)))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits


class PgVectorEventSearch:
    """Поиск по таблице events в Postgres (pgvector) — боевой путь alfa-meganews."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._register_checked = False

    def _connect(self):
        import psycopg
        from pgvector.psycopg import register_vector

        conn = psycopg.connect(self.dsn)
        if not self._register_checked:
            log.info("[search] pgvector: %s", self.dsn.split("@")[-1])
            self._register_checked = True
        register_vector(conn)
        return conn

    def search(self, vectors, topic_ids, k, min_similarity, exclude_id=None,
               allowed_ids: set[str] | None = None) -> list[Hit]:
        merged: dict[str, dict[str, float]] = {}
        meta: dict[str, tuple] = {}
        allowed = sorted(str(x) for x in allowed_ids) if allowed_ids is not None else None
        with self._connect() as conn, conn.cursor() as cur:
            for vec, tid in zip(vectors, topic_ids):
                cur.execute(
                    """
                    SELECT e.id, e.title, e.summary, COALESCE(r.url, '') AS url,
                           1 - (e.embedding_search <=> %s::vector) AS cosine
                    FROM events e
                    LEFT JOIN raw_items r ON r.id = e.primary_raw_item_id
                    WHERE e.embedding_search IS NOT NULL
                      AND (%s::bigint IS NULL OR e.id <> %s::bigint)
                      AND (%s::text[] IS NULL OR e.id::text = ANY(%s::text[]))
                    ORDER BY e.embedding_search <=> %s::vector
                    LIMIT %s
                    """,
                    (vec.tolist(), exclude_id, exclude_id, allowed, allowed, vec.tolist(), k),
                )
                for eid, title, summary, url, cosine in cur.fetchall():
                    if float(cosine) < min_similarity:
                        continue
                    key = str(eid)
                    merged.setdefault(key, {})[tid] = round(float(cosine), 4)
                    meta.setdefault(key, (title, summary, url))
        hits = [Hit(event_id=k_, title=meta[k_][0], summary=meta[k_][1], url=meta[k_][2] or "",
                    matched_to=v, score=round(sum(v.values()), 4)) for k_, v in merged.items()]
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits


def build_search(dim: int) -> EventSearch:
    dsn = os.getenv("ML_DATABASE_URL") or os.getenv("DATABASE_URL")
    if dsn:
        return PgVectorEventSearch(dsn)
    path = os.getenv("ML_EVENTS_JSON", str(Path(__file__).resolve().parent.parent / "data" / "events_demo.json"))
    return InMemoryEventSearch(path, dim)
