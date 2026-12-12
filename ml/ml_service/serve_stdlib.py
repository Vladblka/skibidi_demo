"""HTTP-сервер ML-сервиса без внешних зависимостей (stdlib).

Зачем: в песочнице pip-каталоги fastapi/starlette получили недоступные ACL, поэтому
локально поднять uvicorn нельзя. Этот сервер реализует тот же контракт
(GET /health, POST /analyze|/classify|/ask) на http.server и использует те же
pydantic-схемы и Service, что и FastAPI-версия (ml_service/app/main.py).

  .venv\\Scripts\\python -m ml_service.serve_stdlib --port 8011
  ML_MOCK=1 .venv\\Scripts\\python -m ml_service.serve_stdlib --port 8011

В Docker используется FastAPI (см. ml_service/Dockerfile) — там окружение чистое.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import socketserver
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .app.schemas import AnalyzeBatchRequest, AnalyzeRequest, AskRequest, ClassifyRequest, SelectRequest
from .app.service import Service

log = logging.getLogger("ml_service.http")


class _Server(ThreadingHTTPServer):
    """HTTPServer по умолчанию вызывает socket.getfqdn() при bind — в изолированной
    сети это зависает на DNS-таймаутах. Подставляем имя хоста без резолва."""

    allow_reuse_address = True

    def server_bind(self) -> None:  # type: ignore[override]
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

_service: Service | None = None
MAX_BODY = 4 * 1024 * 1024


def _json_response(handler: BaseHTTPRequestHandler, status: int, payload: Any) -> None:
    body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class Handler(BaseHTTPRequestHandler):
    server_version = "AlfaInsightsML/0.1"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        log.info("%s - %s", self.address_string(), fmt % args)

    # ---------- helpers ----------

    def _authorized(self) -> bool:
        expected = os.getenv("ML_SERVICE_TOKEN", "")
        if not expected:
            return True
        return self.headers.get("X-Service-Token", "") == expected

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            raise ValueError(f"некорректная длина тела запроса: {length}")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    # ---------- routes ----------

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") in ("", "/health"):
            svc = _service
            if svc is None:
                return _json_response(self, 503, {"status": "starting"})
            return _json_response(self, 200, {
                "status": "ok",
                "model": svc.settings.embed.model,
                "dim": svc.embedder.dim,
                "prefix": svc.settings.embed.prefix,
                "query_prefix": svc.settings.embed.query_prefix,
                "min_similarity": svc.min_similarity,
                "llm_mode": "mock" if svc.mock else "live",
                "analyze_model": svc.settings.tasks["analysis"].primary,
                "ask_model": svc.settings.tasks["ask"].primary,
                "reranker_model": svc.settings.tasks["reranker"].primary,
                "reranker_batch_size": svc.settings.reranker.batch_size,
                "search": type(svc.search).__name__,
                "analytics": {"status": svc.analytics.status, "chunks": svc.analytics.size},
                "server": "stdlib",
            })
        _json_response(self, 404, {"detail": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if _service is None:
            return _json_response(self, 503, {"detail": "ML service is starting"})
        if not self._authorized():
            return _json_response(self, 401, {"detail": "invalid service token"})
        route = self.path.rstrip("/")
        if route == "/analytics/rebuild":
            try:
                _service.analytics.ensure_ready(force=True)
                return _json_response(self, 200, _service.analytics.describe())
            except Exception as exc:  # noqa: BLE001
                return _json_response(self, 500, {"detail": str(exc)[:500]})
        try:
            payload = self._body()
            if route == "/analyze":
                result = _service.analyze(AnalyzeRequest.model_validate(payload))
            elif route == "/analyze_batch":
                result = _service.analyze_batch(AnalyzeBatchRequest.model_validate(payload))
            elif route == "/select":
                result = _service.select(SelectRequest.model_validate(payload))
            elif route == "/classify":
                result = _service.classify(ClassifyRequest.model_validate(payload))
            elif route == "/ask":
                result = _service.ask(AskRequest.model_validate(payload))
            else:
                return _json_response(self, 404, {"detail": "not found"})
            return _json_response(self, 200, result.model_dump())
        except json.JSONDecodeError as exc:
            _json_response(self, 400, {"detail": f"bad json: {exc}"})
        except Exception as exc:  # noqa: BLE001 — контракт: ошибка наружу, сервис живёт
            log.exception("[http] ошибка обработки %s", route)
            _json_response(self, 500, {"detail": str(exc)[:500]})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ML service (stdlib HTTP)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--log-level", default=os.getenv("ML_LOG_LEVEL", "INFO"))
    args = ap.parse_args(argv)

    logging.basicConfig(level=args.log_level.upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    global _service
    _service = Service()
    server = _Server((args.host, args.port), Handler)
    log.info("ML-сервис слушает http://%s:%d  (mock=%s)", args.host, args.port, _service.mock)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("остановка по Ctrl+C")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
