"""Локальное состояние: какие GUID уже отправлены в backend."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .models import RawItem
from .normalize import now_iso
from .utils import chunked

_SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
    source_slug TEXT NOT NULL,
    guid        TEXT NOT NULL,
    seen_at     TEXT NOT NULL,
    PRIMARY KEY (source_slug, guid)
);
"""


class SeenStore:
    """SQLite-хранилище отправленных GUID.

    Нужно, чтобы каждый цикл не гонять через backend всю ленту целиком.
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.execute(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "SeenStore":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def filter_new(self, source_slug: str, items: list[RawItem]) -> list[RawItem]:
        if not items:
            return []

        known: set[str] = set()
        guids = [item.raw_meta["guid"] for item in items]
        for batch in chunked(guids, 500):
            placeholders = ",".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT guid FROM seen WHERE source_slug = ? AND guid IN ({placeholders})",
                (source_slug, *batch),
            )
            known.update(row[0] for row in rows)

        return [item for item in items if item.raw_meta["guid"] not in known]

    def mark_seen(self, source_slug: str, items: list[RawItem]) -> None:
        if not items:
            return
        seen_at = now_iso()
        self._conn.executemany(
            "INSERT OR IGNORE INTO seen (source_slug, guid, seen_at) VALUES (?, ?, ?)",
            [(source_slug, item.raw_meta["guid"], seen_at) for item in items],
        )
        self._conn.commit()
