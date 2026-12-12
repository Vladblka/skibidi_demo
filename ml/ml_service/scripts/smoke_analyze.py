"""Смоук ML-сервиса без HTTP: собирает AnalyzeRequest из примеров и печатает результат.

  ML_MOCK=1 python -m ml_service.scripts.smoke_analyze
  python -m ml_service.scripts.smoke_analyze          # живой LLM (нужен DEEPSEEK_API_KEY)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ml_service.app.schemas import AnalyzeRequest  # noqa: E402
from ml_service.app.service import Service  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"


def main() -> int:
    ctx = json.loads((DATA / "sample_client_context.json").read_text(encoding="utf-8"))
    event = json.loads((DATA / "sample_event.json").read_text(encoding="utf-8"))
    svc = Service()
    resp = svc.analyze(AnalyzeRequest(request_id="smoke-1", client_context=ctx, event=event))

    print("relevance:", resp.relevance.score, "|", "; ".join(resp.relevance.reasons[:3]))
    print("what_happened:", resp.ai_interpretation.what_happened[:160])
    print("why:", resp.ai_interpretation.why_for_this_company[:200])
    print("risks:", resp.ai_interpretation.risks[:2])
    print("actions:", resp.ai_interpretation.possible_actions[:2])
    print("confidence:", resp.ai_interpretation.confidence)
    print("sources:", [(s.type, s.ref_id) for s in resp.sources][:4])
    print("trace:", [(t.step, t.ok, t.duration_ms) for t in resp.trace])
    print("warnings:", [w for t in resp.trace for w in t.warnings])
    print("usage:", [(u.model, u.stage, u.prompt_tokens, u.completion_tokens) for u in resp.llm_usage])
    print("валидация контракта: ok (pydantic)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
