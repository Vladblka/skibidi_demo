import httpx

from alfa_parser.enrich import enrich
from alfa_parser.models import RawItem


class StubFetcher:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def get(self, url: str) -> httpx.Response:
        self.calls.append(url)
        return httpx.Response(200, content=b"<html><body>page</body></html>")


def make_item(body: str) -> RawItem:
    return RawItem(
        source_slug="s",
        title="title",
        url="https://example.com/a",
        body=body,
        published_at=None,
        raw_meta={"guid": "g"},
    )


def test_enrich_replaces_short_body(monkeypatch):
    monkeypatch.setattr(
        "alfa_parser.enrich.trafilatura.extract", lambda *a, **k: "Полный текст статьи"
    )
    fetcher = StubFetcher()

    [item] = enrich([make_item("кратко")], fetcher, min_chars=600)  # type: ignore[arg-type]

    assert item.body == "Полный текст статьи"
    assert fetcher.calls == ["https://example.com/a"]


def test_enrich_skips_long_body(monkeypatch):
    def must_not_extract(*args, **kwargs):
        raise AssertionError("extract must not be called")

    monkeypatch.setattr("alfa_parser.enrich.trafilatura.extract", must_not_extract)
    fetcher = StubFetcher()

    [item] = enrich([make_item("x" * 700)], fetcher, min_chars=600)  # type: ignore[arg-type]

    assert len(item.body) == 700
    assert fetcher.calls == []


def test_enrich_keeps_original_body_on_error(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("403 Forbidden")

    monkeypatch.setattr("alfa_parser.enrich.trafilatura.extract", boom)

    [item] = enrich([make_item("кратко")], StubFetcher(), min_chars=600)  # type: ignore[arg-type]

    assert item.body == "кратко"
