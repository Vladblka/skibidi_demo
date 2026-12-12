"""HTTP-клиент к embedder-сервису."""
from __future__ import annotations

import logging
import os

import httpx

logger = logging.getLogger(__name__)

EMBEDDER_URL = os.getenv("EMBEDDER_URL", "http://embedder:8002").rstrip("/")
EMBEDDER_TIMEOUT = float(os.getenv("EMBEDDER_TIMEOUT", "60"))
MODEL_NAME = os.getenv("EMBEDDER_MODEL", "sergeyzh/rubert-mini-frida")
DIM = int(os.getenv("EMBEDDER_DIM", "312"))
RETRIES = 3


class EmbedderUnavailable(Exception):
    """Сервис недоступен — запись нужно вернуть в очередь."""


class EmbedderValidationError(Exception):
    """Сервис ответил невалидно — повторять бессмысленно."""


def embed(texts: list[str], prefix: str) -> list[list[float]]:
    if not texts:
        return []

    last_error: Exception | None = None
    for attempt in range(RETRIES):
        try:
            with httpx.Client(timeout=EMBEDDER_TIMEOUT) as client:
                response = client.post(
                    f"{EMBEDDER_URL}/embed",
                    json={"texts": texts, "prefix": prefix},
                )
        except httpx.HTTPError as exc:
            last_error = exc
            logger.warning("[embedder] attempt %d failed: %s", attempt + 1, exc)
            continue

        if response.status_code >= 500:
            last_error = EmbedderUnavailable(
                f"embedder {response.status_code}: {response.text[:200]}"
            )
            logger.warning("[embedder] attempt %d: %s", attempt + 1, last_error)
            continue

        if response.status_code != 200:
            raise EmbedderValidationError(
                f"embedder {response.status_code}: {response.text[:200]}"
            )

        data = response.json()
        vectors = data.get("vectors")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbedderValidationError(
                f"expected {len(texts)} vectors, got {len(vectors or [])}"
            )
        if vectors and len(vectors[0]) != DIM:
            raise EmbedderValidationError(
                f"expected dimension {DIM}, got {len(vectors[0])}"
            )
        return vectors

    raise EmbedderUnavailable(f"embedder unavailable: {last_error}")
