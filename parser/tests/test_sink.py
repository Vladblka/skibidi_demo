import json

import httpx

from alfa_parser.models import RawItem
from alfa_parser.sink import BackendSink


def make_item(guid: str) -> RawItem:
    return RawItem(
        source_slug="s",
        title="title",
        url=f"https://example.com/{guid}",
        body="body",
        published_at=None,
        raw_meta={"guid": guid},
    )


def test_send_posts_batches_with_token():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"accepted": 2, "skipped": 0, "errors": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    sink = BackendSink(
        "http://backend:8000/", "secret", batch_size=2, client=client
    )

    result = sink.send([make_item(str(i)) for i in range(3)])

    assert len(requests) == 2
    assert requests[0].url.path == "/api/internal/raw-items"
    assert requests[0].headers["x-service-token"] == "secret"
    payload = json.loads(requests[0].content)
    assert payload[0]["source_slug"] == "s"
    assert len(payload) == 2
    assert result.accepted == 4
    assert result.skipped == 0
    assert result.errors == ()


def test_send_aggregates_backend_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"accepted": 1, "skipped": 0, "errors": ["bad item"]}
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    sink = BackendSink("http://backend:8000", "secret", client=client)

    result = sink.send([make_item("a")])

    assert result.errors == ("bad item",)
