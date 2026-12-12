"""Оркестрация: обойти источники, отфильтровать новое, отправить в backend."""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass

from .config import Settings
from .enrich import enrich
from .fetchers.rss import fetch_rss
from .http import HttpFetcher
from .models import Source
from .sink import BackendSink
from .state import SeenStore

logger = logging.getLogger(__name__)


@dataclass
class CycleStats:
    sources: int = 0
    fetched: int = 0
    fresh: int = 0
    accepted: int = 0
    skipped: int = 0
    failed: int = 0


def run_once(
    settings: Settings,
    sources: list[Source],
    store: SeenStore,
    fetcher: HttpFetcher,
    sink: BackendSink | None,
    dry_run: bool = False,
) -> CycleStats:
    stats = CycleStats()
    for source in sources:
        stats.sources += 1
        try:
            items = fetch_rss(source, fetcher)
        except Exception as exc:
            logger.error("source %s: fetch failed: %s", source.slug, exc)
            stats.failed += 1
            continue

        stats.fetched += len(items)
        fresh = store.filter_new(source.slug, items)
        stats.fresh += len(fresh)

        if not fresh:
            logger.info("source %s: fetched=%d, nothing new", source.slug, len(items))
            continue

        if settings.fulltext:
            before = {item.url: len(item.body) for item in fresh}
            fresh = enrich(
                fresh,
                fetcher,
                min_chars=settings.fulltext_min_chars,
                workers=settings.fulltext_workers,
            )
            gained = sum(1 for item in fresh if len(item.body) > before[item.url])
            logger.info(
                "source %s: fulltext enriched %d/%d", source.slug, gained, len(fresh)
            )

        if dry_run:
            for item in fresh:
                logger.info(
                    "[dry-run] %s | %s | %s", source.slug, item.published_at, item.title
                )
            continue

        assert sink is not None
        try:
            result = sink.send(fresh)
        except Exception as exc:
            logger.error("source %s: sink failed: %s", source.slug, exc)
            stats.failed += 1
            continue

        stats.accepted += result.accepted
        stats.skipped += result.skipped
        if result.errors:
            logger.warning("source %s: backend errors: %s", source.slug, result.errors)
        else:
            store.mark_seen(source.slug, fresh)

        logger.info(
            "source %s: fetched=%d fresh=%d accepted=%d skipped=%d",
            source.slug,
            len(items),
            len(fresh),
            result.accepted,
            result.skipped,
        )

    logger.info("cycle: %s", asdict(stats))
    return stats
