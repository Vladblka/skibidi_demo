from alfa_parser.models import RawItem
from alfa_parser.state import SeenStore


def make_item(guid: str) -> RawItem:
    return RawItem(
        source_slug="s",
        title="title",
        url="https://example.com",
        body="",
        published_at=None,
        raw_meta={"guid": guid},
    )


def test_filter_and_mark_seen(tmp_path):
    with SeenStore(tmp_path / "state.db") as store:
        items = [make_item("a"), make_item("b")]

        assert store.filter_new("s", items) == items

        store.mark_seen("s", items)
        assert store.filter_new("s", items) == []


def test_seen_is_scoped_by_source(tmp_path):
    with SeenStore(tmp_path / "state.db") as store:
        items = [make_item("a")]
        store.mark_seen("source-one", items)

        assert store.filter_new("source-two", items) == items


def test_state_survives_reopen(tmp_path):
    path = tmp_path / "state.db"
    items = [make_item("a")]

    with SeenStore(path) as store:
        store.mark_seen("s", items)

    with SeenStore(path) as store:
        assert store.filter_new("s", items) == []
