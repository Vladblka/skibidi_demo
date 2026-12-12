"""Дозагрузка полного текста статей, если RSS отдал только анонс."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace

import trafilatura

from .http import HttpFetcher
from .models import RawItem

logger = logging.getLogger(__name__)

MAX_BODY = 20_000


def enrich(
    items: list[RawItem],
    fetcher: HttpFetcher,
    *,
    min_chars: int = 600,
    workers: int = 8,
) -> list[RawItem]:
    """Докачивает текст для коротких анонсов. Ошибки не роняют цикл."""
    targets = [item for item in items if len(item.body) < min_chars]
    if not targets:
        return items

    extracted: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(_extract, item.url, fetcher): item for item in targets}
        for future in as_completed(futures):
            item = futures[future]
            try:
                text = future.result()
            except Exception as exc:
                logger.debug("fulltext %s: %s", item.url, exc)
                continue
            if text and len(text) > len(item.body):
                extracted[item.url] = text[:MAX_BODY]

    if not extracted:
        return items
    return [replace(item, body=extracted.get(item.url, item.body)) for item in items]


def _extract(url: str, fetcher: HttpFetcher) -> str:
    response = fetcher.get(url)
    text = trafilatura.extract(
        response.content,
        include_comments=False,
        include_tables=False,
    )
    return (text or "").strip()
