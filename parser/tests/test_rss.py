from pathlib import Path

import httpx

from alfa_parser.fetchers.rss import fetch_rss
from alfa_parser.models import Source

FIXTURE = Path(__file__).parent / "fixtures" / "rss_sample.xml"


class StubFetcher:
    def get(self, url: str) -> httpx.Response:
        return httpx.Response(200, content=FIXTURE.read_bytes())


def test_fetch_rss_normalizes_items():
    source = Source(slug="test", name="Test", url="https://example.com/rss")

    items = fetch_rss(source, StubFetcher())  # type: ignore[arg-type]

    assert len(items) == 2
    first = items[0]
    assert first.source_slug == "test"
    assert first.title == "ЦБ сохранил ставку & курс"
    assert first.url == "https://example.com/news/1"
    assert first.body == "Полный текст новости про ставку."
    assert first.published_at == "2026-10-20T09:00:00+00:00"
    assert first.raw_meta["guid"] == "news-1"
    assert first.raw_meta["tags"] == ["экономика"]
    assert first.raw_meta["author"] == "Иван"
    assert first.raw_meta["source_name"] == "Test"


def test_fetch_rss_falls_back_to_description_and_link():
    source = Source(slug="test", name="Test", url="https://example.com/rss")

    items = fetch_rss(source, StubFetcher())  # type: ignore[arg-type]

    second = items[1]
    assert second.body == "Описание второй новости."
    assert second.published_at is None
    assert second.raw_meta["guid"]
