from time import struct_time

from alfa_parser.normalize import canonical_url, clean_text, strip_html, utc_iso


def test_clean_text_strips_tags_and_collapses_whitespace():
    raw = "<p>Привет,   <b>мир</b>!</p>\n<script>alert(1)</script>"
    assert clean_text(raw) == "Привет, мир!"


def test_strip_html_unescapes_entities():
    assert strip_html("A &amp; B &nbsp; C") == "A & B   C"


def test_canonical_url_drops_tracking_and_anchor():
    url = "HTTPS://Example.COM/a/b?utm_source=x&id=7&fbclid=y#top"
    assert canonical_url(url) == "https://example.com/a/b?id=7"


def test_canonical_url_keeps_plain_url():
    assert canonical_url("https://example.com/news") == "https://example.com/news"


def test_utc_iso_converts_struct_time():
    value = struct_time((2026, 10, 20, 9, 0, 0, 0, 0, 0))
    assert utc_iso(value) == "2026-10-20T09:00:00+00:00"


def test_utc_iso_handles_none():
    assert utc_iso(None) is None
