"""Косинусный поиск: 10 тем клиента × готовые векторы новостей → кандидаты для реранкера.

Других методов поиска нет: ни ключевых слов, ни BM25, ни регулярных выражений.
min_similarity — отсечка шума, а не второй канал поиска.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from common import ensure_aware
from config import Settings
from embedder import Embedder
from news_store import InMemoryNewsRepository, NewsArticle
from schemas import Candidate, Topic

log = logging.getLogger("newsai.retrieval")


@dataclass
class RetrievalHit:
    article: NewsArticle
    score: float
    matched_to: dict[str, float] = field(default_factory=dict)

    @property
    def best_topic(self) -> str | None:
        return max(self.matched_to, key=self.matched_to.get) if self.matched_to else None

    @property
    def top_cosine(self) -> float | None:
        return max(self.matched_to.values()) if self.matched_to else None


@dataclass
class RetrievalOutcome:
    candidates: list[Candidate]
    hits: list[RetrievalHit]
    topics_total: int = 0
    candidates_found: int = 0
    filtered_by_similarity: int = 0
    filtered_by_recency: int = 0
    filtered_by_status: int = 0
    cosine_stats: dict[str, float] = field(default_factory=dict)


def _top_k(scores: np.ndarray, k: int, threshold: float) -> list[int]:
    """Индексы top-k с косинусом >= threshold (порядок по убыванию)."""
    if scores.size == 0:
        return []
    idx = np.argsort(-scores)[:k]
    return [int(i) for i in idx if float(scores[i]) >= threshold]


def _cosine_stats(scores: np.ndarray) -> dict[str, float]:
    if scores.size == 0:
        return {}
    return {"min": round(float(scores.min()), 4), "median": round(float(np.median(scores)), 4),
            "max": round(float(scores.max()), 4)}


def _to_candidate(art: NewsArticle, hit: RetrievalHit) -> Candidate:
    return Candidate(
        article_id=art.id, title=art.title, text=art.body, url=art.url, source=art.source_name,
        published_at=art.published_at, language="ru", entities=[], matched_topics=sorted(hit.matched_to),
        rrf_score=round(hit.score, 6), duplicates_count=1)


async def search_topics(topics: list[Topic], repo: InMemoryNewsRepository, embedder: Embedder,
                        settings: Settings, now: datetime) -> RetrievalOutcome:
    """Параллельно по темам: косинус к матрице векторов новостей, затем слияние по id новости."""
    rcfg = settings.retrieval
    if not topics:
        log.warning("retrieval: нет тем — искать нечего")
        return RetrievalOutcome([], [], 0)

    articles, matrix, stats = repo.select(now, rcfg.recency_days, rcfg.status_filter,
                                          settings.naive_datetime_utc_offset_hours)
    if not articles:
        log.warning("retrieval: после фильтра (status=%s, %d дн.) новостей не осталось",
                    rcfg.status_filter, rcfg.recency_days)
        return RetrievalOutcome([], [], len(topics), 0, 0, stats["filtered_by_recency"],
                                stats["filtered_by_status"])

    # темы — это запросы: кодируем через embed_query, чтобы префикс совпал с тем,
    # с которым посчитаны векторы документов в БД (см. embed.prefix/query_prefix)
    topic_vecs = np.asarray(embedder.embed_query([t.text for t in topics]), dtype=np.float32)
    if topic_vecs.shape[1] != matrix.shape[1]:
        raise ValueError(
            f"размерность векторов тем ({topic_vecs.shape[1]}) не совпадает с векторами новостей "
            f"({matrix.shape[1]}): пересчитайте БД скриптом scripts/precompute_news_embeddings.py")

    sem = asyncio.Semaphore(rcfg.concurrency)
    merged: dict[int, dict[str, float]] = {}
    all_scores: list[np.ndarray] = []
    below_threshold = 0

    async def one_topic(t: Topic) -> None:
        nonlocal below_threshold
        async with sem:
            scores = matrix @ topic_vecs[topics.index(t)]
            all_scores.append(scores)
            picked = _top_k(scores, rcfg.per_topic_k, rcfg.min_similarity)
            below_threshold += max(0, scores.size - len(picked))
            for i in picked:
                merged.setdefault(i, {})[t.id] = round(float(scores[i]), 6)

    await asyncio.gather(*(one_topic(t) for t in topics))

    hits = [RetrievalHit(article=articles[i], score=sum(topics_map.values()), matched_to=topics_map)
            for i, topics_map in merged.items()]
    hits.sort(key=lambda h: h.score, reverse=True)
    found = len(hits)
    hits = hits[: rcfg.max_candidates]

    stacked = np.concatenate(all_scores) if all_scores else np.zeros(0, dtype=np.float32)
    cos_stats = _cosine_stats(stacked)
    log.info("retrieval topics=%d news=%d found=%d below_threshold=%d cosine min/med/max=%s",
             len(topics), len(articles), found, below_threshold,
             (cos_stats.get("min"), cos_stats.get("median"), cos_stats.get("max")))
    for h in hits:
        log.info("retrieval hit article=%s topic=%s cos=%s score=%.4f",
                 h.article.id, h.best_topic, h.top_cosine, h.score)

    return RetrievalOutcome(
        candidates=[_to_candidate(h.article, h) for h in hits], hits=hits, topics_total=len(topics),
        candidates_found=found, filtered_by_similarity=below_threshold,
        filtered_by_recency=stats["filtered_by_recency"], filtered_by_status=stats["filtered_by_status"],
        cosine_stats=cos_stats)
