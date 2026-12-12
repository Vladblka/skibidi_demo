"""Отправка новостей во внутренний API backend."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from .models import RawItem
from .utils import chunked

logger = logging.getLogger(__name__)

INGEST_PATH = "/api/internal/raw-items"


@dataclass(frozen=True, slots=True)
class IngestResult:
    accepted: int = 0
    skipped: int = 0
    errors: tuple[str, ...] = ()


class BackendSink:
    def __init__(
        self,
        base_url: str,
        token: str,
        batch_size: int = 50,
        timeout: float = 20.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._batch_size = batch_size
        self._client = client or httpx.Client(timeout=timeout)

    def send(self, items: list[RawItem]) -> IngestResult:
        result = IngestResult()
        for batch in chunked(items, self._batch_size):
            response = self._client.post(
                f"{self._base_url}{INGEST_PATH}",
                json=[item.to_payload() for item in batch],
                headers={"X-Service-Token": self._token},
            )
            response.raise_for_status()
            data = response.json()
            result = IngestResult(
                accepted=result.accepted + int(data.get("accepted", 0)),
                skipped=result.skipped + int(data.get("skipped", 0)),
                errors=result.errors + tuple(data.get("errors", [])),
            )
        return result

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "BackendSink":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
