"""Ручки одного инсайта: детальная карточка и онлайн-чат с LLM.

GET  /api/insights/{id}       — карточка: новость, позиция банка, AI-интерпретация,
                                релевантность, источники, трассировка, расход LLM.
POST /api/insights/{id}/ask   — чат по инсайту. ML получает контекст клиента, карточку,
                                историю диалога и RAG по аналитике банка; ответ сохраняется
                                в журнал (ToolCallLog), чтобы история не терялась.
POST /api/insights/{id}/feedback — оценка инсайта пользователем: 1 — понравился,
                                -1 — не понравился, 0 — сбросить оценку.
"""
from ninja import Router
from ninja.errors import HttpError

from apps.accounts.auth import TokenAuth
from apps.audit.budget import get_budget_snapshot
from apps.clients.context import build_client_context
from apps.ml_gateway import client as ml_gateway

from .models import Insight
from .schemas import AskIn, AskOut, FeedbackIn, FeedbackOut, InsightDetailOut
from .services import build_event_payload, get_chat_history, get_insight_detail, record_ask

router = Router(tags=["insights"])
auth = TokenAuth()


def _get_insight(user, insight_id: int) -> Insight:
    insight = (Insight.objects
               .select_related("event", "company", "event__primary_raw_item")
               .filter(pk=insight_id, user=user)
               .first())
    if insight is None:
        raise HttpError(404, "Insight not found")
    return insight


@router.get("/{insight_id}", auth=auth, response=InsightDetailOut)
def insight_detail(request, insight_id: int):
    detail = get_insight_detail(request.auth, insight_id)
    if detail is None:
        raise HttpError(404, "Insight not found")
    return detail


@router.post("/{insight_id}/feedback", auth=auth, response=FeedbackOut)
def set_feedback(request, insight_id: int, payload: FeedbackIn):
    """Оценка инсайта.

    «Не интересует» (-1) убирает карточку из персональной подборки: инсайт получает
    статус dismissed и больше не отдаётся в /api/feed. Повторная оценка 0/1 возвращает
    карточку в ленту. Пересчёт ленты анализатором скрытие не отменяет.
    """
    insight = _get_insight(request.auth, insight_id)

    if payload.value == -1:
        insight.feedback = -1
        insight.status = "dismissed"
    else:
        insight.feedback = payload.value or None
        if insight.status == "dismissed":
            insight.status = "ready"

    insight.save(update_fields=["feedback", "status", "updated_at"])
    return {
        "insight_id": insight.id,
        "feedback": insight.feedback,
        "removed": insight.status == "dismissed",
    }


@router.post("/{insight_id}/ask", auth=auth, response=AskOut)
def ask_insight(request, insight_id: int, payload: AskIn):
    """Чат: отвечаем только по данным инсайта, клиента и аналитики Альфа-Банка."""
    user = request.auth
    question = (payload.question or "").strip()
    if len(question) < 2:
        raise HttpError(422, "Question is too short")

    insight = _get_insight(user, insight_id)

    budget = get_budget_snapshot()
    if budget["exhausted"]:
        raise HttpError(429, "Daily LLM budget exhausted")

    ctx = build_client_context(insight.company, user.role)
    event_payload = build_event_payload(insight.event)
    history = get_chat_history(insight, limit=8)
    insight_payload = {
        "id": insight.id,
        "relevance": {
            "score": insight.relevance_score,
            "reasons": insight.relevance_reasons or [],
        },
        "bank_view": insight.bank_view or {},
        "ai_interpretation": insight.ai_interpretation or {},
        "sources": [
            {
                "type": s.source_type,
                "ref_id": s.ref_id,
                "title": s.title,
                "url": s.url,
                "quote": s.quote,
            }
            for s in insight.sources.all()
        ],
        "event": event_payload,
    }

    try:
        resp = ml_gateway.ask(
            insight.id, ctx, event_payload, history + [{"role": "user", "content": question}],
            budget, insight=insight_payload,
        )
    except ml_gateway.MLValidationError as e:
        raise HttpError(502, f"ML bad response: {e}")
    except ml_gateway.MLUnavailable as e:
        raise HttpError(503, f"ML unavailable: {e}")

    record_ask(insight, user, question, resp.answer, resp)

    return {
        "answer": resp.answer,
        "sources": [s.model_dump() for s in resp.sources],
        "insight_id": insight.id,
        "trace": [t.model_dump() for t in resp.trace],
        "llm_usage": [u.model_dump() for u in resp.llm_usage],
    }
