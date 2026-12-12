"""Модели данных парсера. Совпадают с контрактом internal API backend."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Source:
    """RSS-источник из config/sources.toml."""

    slug: str
    name: str
    url: str
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class RawItem:
    """Новость в том виде, в котором её принимает POST /api/internal/raw-items."""

    source_slug: str
    title: str
    url: str
    body: str
    published_at: str | None
    raw_meta: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        return {
            "source_slug": self.source_slug,
            "title": self.title,
            "url": self.url,
            "body": self.body,
            "published_at": self.published_at,
            "raw_meta": self.raw_meta,
        }
