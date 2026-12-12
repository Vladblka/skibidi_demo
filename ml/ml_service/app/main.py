"""FastAPI-обёртка ML-сервиса под контракт alfa-meganews.

Эндпоинты:
  GET  /health              — статус, модель, режим, состояние RAG-индекса
  POST /classify            — сырая новость → темы/отрасли/регионы/тип/значимость
  POST /select              — косинусный отбор кандидатов по темам клиента (без LLM-анализа)
  POST /analyze             — один event: релевантность + интерпретация (совместимость)
  POST /analyze_batch       — пачка кандидатов: батчевый реранкер → анализ → отсечка по скору
  POST /ask                 — онлайн-чат по инсайту: контекст клиента + аналитика банка (RAG)
  POST /analytics/rebuild   — пересобрать индекс аналитики банка (внутренняя ручка)

Авторизация: заголовок X-Service-Token, если задан ML_SERVICE_TOKEN.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import Depends, FastAPI, Header, HTTPException, Response

from .schemas import (AnalyzeBatchRequest, AnalyzeBatchResponse, AnalyzeRequest, AnalyzeResponse,
                      AskRequest, AskResponse, ClassifyRequest, ClassifyResponse, SelectRequest,
                      SelectResponse)
from .service import Service

logging.basicConfig(
    level=os.getenv("ML_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("ml_service")

service: Service | None = None


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global service
    service = Service()
    log.info("[ml] сервис готов")
    yield
    service = None


app = FastAPI(title="Alfa Insights ML", version="0.2.0", lifespan=lifespan)


def require_token(x_service_token: str = Header(default="")) -> None:
    expected = os.getenv("ML_SERVICE_TOKEN", "")
    if expected and x_service_token != expected:
        raise HTTPException(status_code=401, detail="invalid service token")


def _svc() -> Service:
    if service is None:  # на случай вызова без lifespan (например, из тестов)
        raise HTTPException(status_code=503, detail="ML service is starting")
    return service


@app.get("/health")
def health(response: Response) -> dict:
    if service is None:
        response.status_code = 503
        return {"status": "starting"}
    analytics = service.analytics.describe()
    return {
        "status": "ok",
        "model": service.settings.embed.model,
        "dim": service.embedder.dim,
        "prefix": service.settings.embed.prefix,
        "query_prefix": service.settings.embed.query_prefix,
        "min_similarity": service.min_similarity,
        "llm_mode": "mock" if service.mock else "live",
        "analyze_model": service.settings.tasks["analysis"].primary,
        "ask_model": service.settings.tasks["ask"].primary,
        "reranker_model": service.settings.tasks["reranker"].primary,
        "reranker_batch_size": service.settings.reranker.batch_size,
        "reranker_min_score": service.settings.reranker.min_score,
        "search": type(service.search).__name__,
        "analytics": {
            "status": analytics["status"],
            "chunks": analytics["chunks"],
            "documents": len(analytics["documents"]),
            "error": analytics["error"],
        },
    }


@app.post("/classify", response_model=ClassifyResponse, dependencies=[Depends(require_token)])
def classify(payload: ClassifyRequest) -> ClassifyResponse:
    return _svc().classify(payload)


@app.post("/analyze", response_model=AnalyzeResponse, dependencies=[Depends(require_token)])
def analyze(payload: AnalyzeRequest) -> AnalyzeResponse:
    try:
        return _svc().analyze(payload)
    except Exception as exc:  # noqa: BLE001
        log.exception("[analyze] ошибка: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)[:500]) from exc


@app.post("/analyze_batch", response_model=AnalyzeBatchResponse,
          dependencies=[Depends(require_token)])
def analyze_batch(payload: AnalyzeBatchRequest) -> AnalyzeBatchResponse:
    """Пачка кандидатов после косинусного поиска; ниже порога — не возвращается."""
    try:
        return _svc().analyze_batch(payload)
    except Exception as exc:  # noqa: BLE001
        log.exception("[analyze_batch] ошибка: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)[:500]) from exc


@app.post("/select", response_model=SelectResponse, dependencies=[Depends(require_token)])
def select(payload: SelectRequest) -> SelectResponse:
    """Выбрать кандидатов из окна новостей (по темам клиента), без LLM-анализа."""
    try:
        return _svc().select(payload)
    except Exception as exc:  # noqa: BLE001
        log.exception("[select] ошибка: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)[:500]) from exc


@app.post("/ask", response_model=AskResponse, dependencies=[Depends(require_token)])
def ask(payload: AskRequest) -> AskResponse:
    """Онлайн-чат: отвечает только по контексту инсайта, клиента и аналитики банка."""
    try:
        return _svc().ask(payload)
    except Exception as exc:  # noqa: BLE001
        log.exception("[ask] ошибка: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)[:500]) from exc


@app.post("/analytics/rebuild", dependencies=[Depends(require_token)])
def rebuild_analytics() -> dict:
    """Пересобрать RAG-индекс аналитики (эмбеддинги по текстовому слою PDF). Блокирующая операция."""
    svc = _svc()
    svc.analytics.ensure_ready(force=True)
    return svc.analytics.describe()
