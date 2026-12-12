"""RSS/Atom → RawItem."""
from __future__ import annotations

import logging
from typing import Any

import feedparser

from ..http import HttpFetcher
from ..models import RawItem, Source
from ..normalize import canonical_url, clean_text, now_iso, utc_iso

logger = logging.getLogger(__name__)

MAX_TITLE = 1024
MAX_BODY = 20_000


def fetch_rss(source: Source, fetcher: HttpFetcher) -> list[RawItem]:
    response = fetcher.get(source.url)
    feed = feedparser.parse(response.content)

    if feed.bozo and not feed.entries:
        logger.warning("rss %s: parse error: %s", source.slug, feed.bozo_exception)
        return []

    fetched_at = now_iso()
    items: list[RawItem] = []
    for entry in feed.entries:
        item = _entry_to_item(source, entry, fetched_at)
        if item is not None:
            items.append(item)
    return items


def _entry_to_item(source: Source, entry: Any, fetched_at: str) -> RawItem | None:
    title = clean_text(entry.get("title", ""))
    url = canonical_url(entry.get("link", ""))
    if not title or not url:
        return None

    guid = str(entry.get("id") or entry.get("guid") or url)
    return RawItem(
        source_slug=source.slug,
        title=title[:MAX_TITLE],
        url=url,
        body=_body(entry)[:MAX_BODY],
        published_at=utc_iso(
            entry.get("published_parsed") or entry.get("updated_parsed")
        ),
        raw_meta={
            "guid": guid,
            "source_name": source.name,
            "author": clean_text(entry.get("author", "")),
            "tags": [
                str(tag["term"]) for tag in entry.get("tags", []) if tag.get("term")
            ],
            "fetched_at": fetched_at,
        },
    )


def _body(entry: Any) -> str:
    """Берёт полный текст из content:encoded, если он длиннее анонса."""
    summary = clean_text(entry.get("summary", "") or entry.get("description", ""))
    content = ""
    for block in entry.get("content", []) or []:
        candidate = clean_text(block.get("value", ""))
        if len(candidate) > len(content):
            content = candidate
    return content if len(content) > len(summary) else summary
