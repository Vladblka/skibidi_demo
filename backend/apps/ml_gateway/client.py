"""HTTP-клиент к ML. Retry, timeout, circuit breaker, mock-режим."""
import json
import logging
import os
import uuid
from pathlib import Path

import httpx
from pydantic import ValidationError

from .schemas import (
    AnalyzeBatchRequest, AnalyzeBatchResponse,
    AnalyzeRequest, AnalyzeResponse,
    AskRequest, AskResponse,
    ClassifyRequest, ClassifyResponse,
)

logger = logging.getLogger(__name__)

ML_BASE_URL = os.getenv("ML_BASE_URL", "http://ml:8001")
ML_SERVICE_TOKEN = os.getenv("ML_SERVICE_TOKEN", "")
ML_TIMEOUT = float(os.getenv("ML_TIMEOUT", "120"))
USE_MOCK_ML = os.getenv("USE_MOCK_ML", "false").lower() in {"1", "true", "yes"}

MOCK_DIR = Path(os.getenv("MOCK_ML_DIR", "/data/mock_ml"))


class MLUnavailable(Exception):
    pass


class MLValidationError(Exception):
    pass


def _headers() -> dict:
    return {
        "X-Service-Token": ML_SERVICE_TOKEN,
        "Content-Type": "application/json",
    }


def _load_mock(name: str) -> dict:
    path = MOCK_DIR / f"{name}.json"
    if not path.exists():
        raise MLUnavailable(f"Mock ML file {path} not found")
    return json.loads(path.read_text(encoding="utf-8"))


def _call(method: str, path: str, payload: dict | None = None) -> dict:
    """Синхронный вызов ML с retry."""
    if USE_MOCK_ML:
        return _load_mock(path.strip("/").replace("/", "_"))

    url = f"{ML_BASE_URL.rstrip('/')}{path}"
    last_err = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=ML_TIMEOUT) as client:
                r = client.request(method, url, json=payload, headers=_headers())
            if r.status_code >= 500:
                last_err = f"ML {r.status_code}: {r.text[:200]}"
                continue
            if r.status_code != 200:
                raise MLUnavailable(f"ML {r.status_code}: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            last_err = str(e)
            logger.warning("[ml_gateway] attempt %d failed: %s", attempt + 1, e)
            continue
    raise MLUnavailable(f"ML unavailable after 3 attempts: {last_err}")


# ---------- public API ----------

def classify(raw_item: dict, known_companies_hint: list[dict]) -> ClassifyResponse:
    req = ClassifyRequest(raw_item=raw_item, known_companies_hint=known_companies_hint)
    data = _call("POST", "/classify", req.model_dump())
    try:
        return ClassifyResponse.model_validate(data)
    except ValidationError as e:
        raise MLValidationError(f"classify: {e}")


def analyze(client_context: dict, event: dict, budget: dict) -> AnalyzeResponse:
    req = AnalyzeRequest(
        request_id=str(uuid.uuid4()),
        client_context=client_context,
        event=event,
        budget=budget,
    )
    data = _call("POST", "/analyze", req.model_dump())
    try:
        resp = AnalyzeResponse.model_validate(data)
    except ValidationError as e:
        raise MLValidationError(f"analyze: {e}")
    if resp.request_id != req.request_id:
        raise MLValidationError(
            f"analyze: request_id mismatch ({resp.request_id} != {req.request_id})"
        )
    return resp


def ask(insight_id: int, client_context: dict, event: dict,
        history: list[dict], budget: dict, insight: dict | None = None) -> AskResponse:
    req = AskRequest(
        request_id=str(uuid.uuid4()),
        insight_id=insight_id,
        client_context=client_context,
        event=event,
        history=history,
        budget=budget,
        insight=insight,
    )
    data = _call("POST", "/ask", req.model_dump())
    try:
        return AskResponse.model_validate(data)
    except ValidationError as e:
        raise MLValidationError(f"ask: {e}")


def analyze_batch(client_context: dict, events: list[dict], budget: dict,
                  min_score: int | None = None, top_k: int | None = None,
                  include_rejected: bool = True) -> AnalyzeBatchResponse:
    """Пачка кандидатов после /select: реранкер → анализ → отсечка по скору.

    Возвращаются только статьи выше порога; отклонённые — в `rejected` (для логов/трассировки).
    """
    req = AnalyzeBatchRequest(
        request_id=str(uuid.uuid4()),
        client_context=client_context,
        events=events,
        budget=budget,
        min_score=min_score,
        top_k=top_k,
        include_rejected=include_rejected,
    )
    data = _call("POST", "/analyze_batch", req.model_dump())
    try:
        resp = AnalyzeBatchResponse.model_validate(data)
    except ValidationError as e:
        raise MLValidationError(f"analyze_batch: {e}")
    if resp.request_id != req.request_id:
        raise MLValidationError(
            f"analyze_batch: request_id mismatch ({resp.request_id} != {req.request_id})"
        )
    return resp


def select(client_context: dict, candidate_ids: list[str], limit: int = 5,
           min_similarity: float | None = None) -> list[dict]:
    """Выбрать кандидатов из окна новостей: темы клиента → косинус по events.

    LLM-анализ не запускается, поэтому вызов дешёвый (темы кэшируются на клиента).
    `min_similarity=None` — порог из настроек сервиса; `0.0` — брать top-K по косинусу
    и оставить решение реранкеру.
    Возвращает список {event_id, title, score, matched_topics}.
    """
    payload = {
        "request_id": str(uuid.uuid4()),
        "client_context": client_context,
        "candidate_ids": [str(x) for x in candidate_ids],
        "limit": int(limit),
    }
    if min_similarity is not None:
        payload["min_similarity"] = float(min_similarity)
    data = _call("POST", "/select", payload)
    return list(data.get("candidates") or [])