"""Внутренние ручки для парсера. Только X-Service-Token."""
import hashlib
from datetime import datetime

from ninja import Router, Schema
from ninja.errors import HttpError

from apps.ml_gateway.auth import verify_service_token

from .models import RawItem, Source

router = Router(tags=["internal"])


class RawItemIn(Schema):
    source_slug: str
    url: str = ""
    title: str
    body: str = ""
    published_at: str | None = None
    raw_meta: dict = {}


class IngestOut(Schema):
    accepted: int
    skipped: int
    errors: list[str]


def _hash(title: str, url: str, body: str) -> str:
    return hashlib.sha256(f"{title}|{url}|{body}".encode("utf-8")).hexdigest()


@router.post("/raw-items", response=IngestOut)
def ingest_raw_items(request, items: list[RawItemIn]):
    if not verify_service_token(request):
        raise HttpError(401, "Invalid service token")

    accepted = skipped = 0
    errors = []
    for item in items:
        try:
            src, _ = Source.objects.get_or_create(
                slug=item.source_slug,
                defaults={"name": item.source_slug, "type": "rss"},
            )
            h = _hash(item.title, item.url, item.body)
            if RawItem.objects.filter(content_hash=h).exists():
                skipped += 1
                continue
            published = None
            if item.published_at:
                try:
                    published = datetime.fromisoformat(item.published_at.replace("Z", "+00:00"))
                except ValueError:
                    pass
            RawItem.objects.create(
                source=src,
                url=item.url,
                title=item.title,
                body=item.body,
                published_at=published,
                content_hash=h,
                raw_meta=item.raw_meta,
                status="new",
            )
            accepted += 1
        except Exception as e:
            errors.append(f"{item.title[:40]}: {e}")

    return {"accepted": accepted, "skipped": skipped, "errors": errors}