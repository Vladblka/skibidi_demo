"""HTTP-клиент с повторами для сетевых сбоев и 5xx."""
from __future__ import annotations

import logging
import time

import httpx

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 alfa-insights-parser/0.1"
)


class HttpFetcher:
    def __init__(
        self,
        timeout: float = 20.0,
        retries: int = 3,
        backoff: float = 1.0,
    ) -> None:
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        self._retries = max(1, retries)
        self._backoff = backoff

    def get(self, url: str) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(self._retries):
            try:
                response = self._client.get(url)
            except httpx.TransportError as exc:
                last_error = exc
            else:
                if response.status_code < 500:
                    response.raise_for_status()
                    return response
                last_error = httpx.HTTPStatusError(
                    f"server error {response.status_code}",
                    request=response.request,
                    response=response,
                )
            if attempt + 1 < self._retries:
                time.sleep(self._backoff * (2**attempt))

        assert last_error is not None
        raise last_error

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "HttpFetcher":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
