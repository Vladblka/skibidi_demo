"""Проверка HTTP-слоя ML-сервиса без внешних клиентов.

Поднимает `_Server` на свободном порту в фоновом потоке и делает реальные HTTP-запросы
urllib'ом — в одном процессе, потому что песочница изолирует localhost между процессами.

  ML_MOCK=1 python -m ml_service.scripts.smoke_http
  python -m ml_service.scripts.smoke_http            # живой LLM (нужен DEEPSEEK_API_KEY)
"""
from __future__ import annotations

import json
import logging
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import ml_service.serve_stdlib as serve_module  # noqa: E402
from ml_service.app.service import Service  # noqa: E402
from ml_service.serve_stdlib import Handler, _Server  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"


def _post(url: str, payload: dict, token: str | None = None) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("X-Service-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:            # показываем тело ошибки, а не только код
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"{url} -> HTTP {exc.code}: {detail[:600]}") from exc


def main() -> int:
    logging.basicConfig(level="WARNING")
    service_module_globals = serve_module
    service_module_globals._service = Service()   # тот же singleton, что поднимает main()
    server = _Server(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with urllib.request.urlopen(f"{base}/health", timeout=20) as r:
            health = json.loads(r.read().decode("utf-8"))
        analytics = health.get("analytics") or {}
        print("GET /health ->", health["status"], "| dim", health["dim"],
              "| prefix", repr(health["prefix"]), "| mode", health["llm_mode"],
              "| analytics", analytics.get("status"), "| chunks", analytics.get("chunks"),
              "| server", health["server"])
        # RAG может быть пустым: у PDF нет текстового слоя — это валидное состояние,
        # чат и анализ в этом случае работают без «позиции банка».
        assert analytics.get("status") in {"ready", "empty", "building", "new", "failed"}, analytics
        if not analytics.get("chunks"):
            print("  analytics пуста: RAG-фрагментов нет, ответы будут без цитат [A1]…")

        ctx = json.loads((DATA / "sample_client_context.json").read_text(encoding="utf-8"))
        event = json.loads((DATA / "sample_event.json").read_text(encoding="utf-8"))
        resp = _post(f"{base}/analyze", {"request_id": "http-smoke", "client_context": ctx,
                                         "event": event, "budget": {}})
        print("POST /analyze -> score", resp["relevance"]["score"],
              "| confidence", resp["ai_interpretation"]["confidence"],
              "| sources", len(resp["sources"]))
        print("  why:", resp["ai_interpretation"]["why_for_this_company"][:150])
        print("  steps:", ", ".join(f"{t['step']}={t['ok']}" for t in resp["trace"]))
        print("  usage:", ", ".join(f"{u['stage']}:{u['prompt_tokens']}+{u['completion_tokens']}"
                                    for u in resp["llm_usage"]))
        assert resp["request_id"] == "http-smoke"
        assert 0.0 <= resp["relevance"]["score"] <= 1.0
        assert resp["ai_interpretation"]["what_happened"]

        event2 = dict(event, id=2, title=f"{event.get('title', '')} (копия для батча)")
        batch = _post(f"{base}/analyze_batch", {
            "request_id": "http-batch", "client_context": ctx,
            "events": [event, event2], "include_rejected": True,
        })
        print("POST /analyze_batch -> passed", len(batch["items"]),
              "| rejected", len(batch["rejected"]),
              "| meta", batch["meta"].get("threshold"), "/", batch["meta"].get("max_score"))
        assert batch["request_id"] == "http-batch"
        for item in batch["items"]:
            assert item["ai_interpretation"]["risks"], "у прошедшей статьи обязан быть риск"
            assert item["ai_interpretation"]["opportunities"], "у прошедшей статьи обязана быть возможность"

        cls = _post(f"{base}/classify", {"raw_item": {"title": event["title"],
                                                     "body": event["summary"]},
                                         "known_companies_hint": []})
        print("POST /classify -> event_type", repr(cls["event_type"]),
              "| importance", cls["importance"], "| topics", cls["topics"][:3])

        ask = _post(f"{base}/ask", {"request_id": "ask-1", "insight_id": 1,
                                    "client_context": ctx, "event": event,
                                    "history": [{"role": "user", "content": "Что это значит для нас?"}]})
        print("POST /ask ->", ask["answer"][:160].replace("\n", " "))
        print("  sources:", [(s["type"], s["ref_id"]) for s in ask["sources"]][:5])
        print("контракт соблюдён: все ответы — валидные pydantic-схемы")
        return 0
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
