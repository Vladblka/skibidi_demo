"""Бизнес-логика инсайтов: выдача ленты, сохранение результата ML."""
import logging
import os

from django.db import transaction

from apps.audit.budget import get_budget_snapshot
from apps.audit.pricing import usage_cost
from apps.clients.context import build_client_context
from apps.clients.models import Company
from apps.ml_gateway import client as ml_gateway
from apps.ml_gateway.schemas import AnalyzeResponse
from apps.news.models import Event, RawItem

from .analysis_key import build_analysis_key
from .models import Insight, InsightSource, LLMUsageLog, ToolCallLog

logger = logging.getLogger(__name__)

# Минимальная нормализованная релевантность (балл реранкера / max_score), при которой
# инсайт вообще становится кандидатом в ленте. По умолчанию 5/11 ≈ 0.455:
# ниже порога статья не сохраняется и не показывается.
MIN_RELEVANCE = float(os.getenv("ML_MIN_RELEVANCE", "0.45"))


def save_insight(
    user,
    company: Company,
    event: Event,
    resp: AnalyzeResponse,
    *,
    analysis_key: str | None = None,
) -> Insight:
    """
    Сохраняет результат ML в одной транзакции:
    Insight + ToolCallLog* + LLMUsageLog* + InsightSource*.
    Идемпотентно по (user, event).
    """
    key = analysis_key or build_analysis_key(user, company)
    with transaction.atomic():
        # company обязательна: при первом создании карточки её нужно передать сразу,
        # иначе INSERT упадёт на NOT NULL constraint.
        insight, _created = Insight.objects.get_or_create(
            user=user, event=event,
            defaults={"company": company, "analysis_key": key},
        )

        insight.company = company
        insight.analysis_key = key
        # «Не интересует» — осознанное решение пользователя, пересчёт ленты его не отменяет.
        if insight.status != "dismissed":
            insight.status = "ready"
        insight.relevance_score = resp.relevance.score
        insight.relevance_reasons = resp.relevance.reasons
        insight.event_data = {
            "title": resp.event.get("title", ""),
            "summary": resp.event.get("summary", ""),
            "facts": resp.event.get("facts", []),
            "sources": resp.event.get("sources", []),
        }
        insight.bank_view = resp.bank_view.model_dump()
        insight.ai_interpretation = resp.ai_interpretation.model_dump()
        insight.save()

        # Пересоздаём связанные записи (проще, чем diff). Историю чата и её расход не трогаем:
        # пересчёт инсайта не должен стирать диалог пользователя с ассистентом.
        insight.tool_calls.exclude(tool_name="ask").delete()
        insight.sources.all().delete()
        # Расход LLM не удаляем: это аудит уже потраченных денег. Раньше здесь стояло
        # llm_usage.exclude(stage="ask").delete(), из-за чего budget.py видел только
        # последний цикл и дневной лимит никогда не срабатывал.

        ToolCallLog.objects.bulk_create([
            ToolCallLog(
                insight=insight,
                user=user,
                step_order=t.step_order,
                step_name=t.step,
                tool_name=t.tool,
                ok=t.ok,
                duration_ms=t.duration_ms,
                output_data={"sources": t.sources, "warnings": t.warnings},
            )
            for t in resp.trace
        ])

        LLMUsageLog.objects.bulk_create([
            LLMUsageLog(
                insight=insight,
                user=user,
                model=u.model,
                stage=u.stage,
                prompt_tokens=u.prompt_tokens,
                completion_tokens=u.completion_tokens,
                cost_rub=usage_cost(u),
            )
            for u in resp.llm_usage
        ])

        InsightSource.objects.bulk_create([
            InsightSource(
                insight=insight,
                source_type=s.type,
                ref_id=s.ref_id,
                title=s.title,
                url=s.url,
                quote=s.quote,
            )
            for s in resp.sources
        ])

    return insight


def build_event_payload(event: Event) -> dict:
    """Единый payload события для ML: всё, что нужно реранкеру и аналитику.

    `published_at` — дата первоисточника, иначе дата создания события: без неё критерий
    свежести c4 всегда false и релевантность занижается.
    """
    primary = event.primary_raw_item
    published = primary.published_at or event.created_at
    raws = list(event.raw_items.all()[:5]) or [primary]
    facts = [event.summary] if event.summary else []
    facts += [r.title for r in raws if r.title and r.title != event.title][:2]
    return {
        "id": event.id,
        "title": event.title,
        "summary": event.summary,
        "event_type": event.event_type,
        "topics": event.topics,
        "industries": event.industries,
        "regions": event.regions,
        "importance": event.importance,
        "published_at": published.isoformat() if published else None,
        "source": primary.source.name if primary.source_id else "",
        "facts": facts,
        "sources": [
            {
                "type": "news",
                "ref_id": f"raw_{r.id}",
                "title": r.title[:200],
                "url": r.url,
                "quote": r.title[:200],
            }
            for r in raws
        ],
    }


def log_llm_usage(usage, user=None, insight: Insight | None = None) -> None:
    """Пишет расход LLM, не привязанный к конкретной карточке (темы, реранк отсеянных статей)."""
    LLMUsageLog.objects.bulk_create([
        LLMUsageLog(
            insight=insight, user=user, model=u.model, stage=u.stage or "unknown",
            prompt_tokens=u.prompt_tokens, completion_tokens=u.completion_tokens,
            cost_rub=usage_cost(u),
        )
        for u in usage
    ])


def analyze_event_for_user(user, company: Company, event: Event,
                           force: bool = False) -> Insight | None:
    """
    Полный цикл: build_context → ML → save_insight.
    Возвращает None, если бюджет исчерпан, ML недоступен или событие ниже порога.
    `force=True` сохраняет инсайт даже ниже порога (только для ручного разбора в админке).
    """
    budget = get_budget_snapshot()
    if budget["exhausted"]:
        logger.warning("[analyze] daily budget exhausted")
        return None

    ctx = build_client_context(company, user.role)
    event_payload = build_event_payload(event)

    try:
        resp = ml_gateway.analyze(ctx, event_payload, budget)
    except ml_gateway.MLUnavailable as e:
        logger.error("[analyze] ML unavailable: %s", e)
        return None
    except ml_gateway.MLValidationError as e:
        logger.error("[analyze] ML bad response: %s", e)
        return None

    if not force and resp.relevance.score + 1e-9 < MIN_RELEVANCE:
        logger.info("[analyze] event=%s user=%s ниже порога %.2f (score=%.2f) — не сохраняем",
                    event.id, user.username, MIN_RELEVANCE, resp.relevance.score)
        return None
    return save_insight(user, company, event, resp)


def save_batch_results(user, company: Company, events_by_id: dict[int, Event],
                       resp, *, analysis_key: str | None = None
                       ) -> tuple[list[Insight], list[dict], int]:
    """Сохраняет пачку прошедших реранкер статей и прячет кандидатов ниже порога.

    Возвращает (сохранённые инсайты, отклонённые кандидаты, сколько карточек скрыто).
    """
    key = analysis_key or build_analysis_key(user, company)
    saved: list[Insight] = []
    weak_hidden = 0
    for item in resp.items:
        event = events_by_id.get(int(item.event.get("id") or 0))
        if event is None:
            logger.warning("[batch] ML вернул неизвестное событие: %s", item.event.get("id"))
            continue
        # Порог релевантности — как в одиночном прогоне analyze_event_for_user: слабые
        # карточки не делаем ready, иначе они то появляются, то прячутся от цикла к циклу.
        # Но и «выбрасывать без следа» нельзя: статья ниже порога получает строку
        # Insight(status="deferred"), чтобы следующий цикл не заплатил за неё ещё раз.
        if item.relevance.score + 1e-9 < MIN_RELEVANCE:
            insight, created = Insight.objects.get_or_create(
                user=user, event=event,
                defaults={"company": company, "status": "deferred",
                          "relevance_score": item.relevance.score,
                          "relevance_reasons": item.relevance.reasons,
                          "analysis_key": key},
            )
            if not created:
                changed = []
                if insight.status in ("failed", "deferred"):
                    insight.status = "deferred"
                    insight.relevance_score = item.relevance.score
                    insight.relevance_reasons = item.relevance.reasons
                    changed += ["status", "relevance_score", "relevance_reasons"]
                if insight.analysis_key != key:
                    insight.analysis_key = key
                    changed.append("analysis_key")
                if changed:
                    insight.save(update_fields=changed)
            # LLM по этой статье уже заплачен, а инсайта нет: расход пишем отдельной строкой,
            # иначе бюджет недосчитает часть затрат.
            log_llm_usage(getattr(item, "llm_usage", []) or [], user=user)
            weak_hidden += 1
            continue
        saved.append(save_insight(user, company, event, item, analysis_key=key))

    # Интерпретации сохранённых карточек уже учтены в save_insight (строки привязаны к
    # инсайту). Здесь пишем только overhead батча — темы и реранк, иначе расход считается
    # дважды и бюджет «съедается» вдвое быстрее реального.
    log_llm_usage([u for u in (getattr(resp, "llm_usage", []) or [])
                   if u.stage != "generate_interpretation"], user=user)

    # Пустой ответ без отклонённых = сбой ML, а не «всё ниже порога»:
    # в этом случае текущую ленту не трогаем, иначе один таймаут скроет все карточки.
    if not resp.items and not resp.rejected:
        logger.warning("[batch] user=%s: ML вернул пустой ответ без причин — ленту не меняем",
                       user.username)
        return saved, [], 0

    # Отклонённые реранкером статьи тоже не должны возвращаться в следующий цикл: отказ по
    # баллу детерминирован, повторять его — платить за то же решение. Им ставим
    # Insight(status="deferred"), как и слабым проанализированным.
    # Исключения — то, что имеет смысл пересмотреть позже:
    #   outside_top_N   — статья прошла порог, но не влезла в top-k цикла;
    #   rerank_failed / reranker_degraded — транзиентный сбой LLM, а не решение.
    max_score = int((getattr(resp, "meta", None) or {}).get("max_score") or 11)
    hidden = weak_hidden
    for rejected in resp.rejected:
        reason = getattr(rejected, "reason", "") or ""
        try:
            event = events_by_id.get(int(rejected.event_id))
        except (TypeError, ValueError):
            continue
        if event is None:
            continue
        if reason.startswith("outside_top_"):
            # Статья оценена текущим контекстом, просто не влезла в top-k.
            # Фиксируем analysis_key, чтобы B3 не гонял её каждый цикл;
            # при смене профиля/окна ключ изменится и она снова станет кандидатом.
            Insight.objects.filter(user=user, event=event).update(analysis_key=key)
            continue
        if reason.startswith(("rerank_failed", "reranker_degraded")):
            # Транзиентный сбой LLM — ключ не фиксируем, нужен повтор.
            continue
        score = round(float(getattr(rejected, "rerank_score", 0) or 0) / max_score, 3)
        insight, created = Insight.objects.get_or_create(
            user=user, event=event,
            defaults={"company": company, "status": "deferred",
                      "relevance_score": score, "analysis_key": key},
        )
        if created:
            hidden += 1
        elif insight.status == "dismissed":
            # «Не интересует» сильнее любого пересчёта.
            continue
        elif insight.status in ("ready", "failed", "deferred"):
            was_visible = insight.status in ("ready", "failed")
            # ready → deferred: карточка была показана по прошлому прогону, а свежий
            # детерминированный вердикт реранкера — «не показывать».
            insight.status = "deferred"
            insight.relevance_score = score
            insight.analysis_key = key
            insight.save(update_fields=["status", "relevance_score", "analysis_key"])
            if was_visible:
                hidden += 1

    if hidden:
        logger.info("[batch] user=%s скрыто ниже порога: %d", user.username, hidden)
    return saved, [r.model_dump() for r in resp.rejected], hidden


def _event_sources(event: Event) -> list[dict]:
    primary = event.primary_raw_item
    return [{
        "type": "news",
        "ref_id": f"raw_{primary.id}",
        "url": primary.url,
        "quote": primary.title,
    }]


# ---------- read-модели для фронта ----------

def get_feed_for_user(user, limit: int = 30) -> list[dict]:
    qs = Insight.objects.filter(user=user, status="ready") \
                        .select_related("event", "company") \
                        .order_by("-relevance_score", "-created_at")[:limit]
    return [_insight_to_card(i) for i in qs]


def _insight_to_card(insight: Insight) -> dict:
    ai = insight.ai_interpretation or {}
    return {
        "id": insight.id,
        "relevance_score": insight.relevance_score,
        "relevance_reasons": insight.relevance_reasons,
        "feedback": insight.feedback,
        "event": {
            "id": insight.event_id,
            "title": insight.event.title,
            "url": insight.event.primary_raw_item.url,
            "event_type": insight.event.event_type,
        },
        "bank_view": insight.bank_view,
        "ai_interpretation": {
            "what_happened": ai.get("what_happened", ""),
            "why_for_this_company": ai.get("why_for_this_company", ""),
            "risks": ai.get("risks", []),
            "opportunities": ai.get("opportunities", []),
            "possible_actions": ai.get("possible_actions", []),
            "confidence": ai.get("confidence", 0.0),
        },
        "created_at": insight.created_at.isoformat(),
    }


def get_insight_detail(user, insight_id: int) -> dict | None:
    """Карточка инсайта для GET /api/insights/{id}: все блоки + трассировка + расход LLM."""
    insight = (Insight.objects
               .select_related("event", "company", "event__primary_raw_item")
               .filter(pk=insight_id, user=user)
               .first())
    if insight is None:
        return None
    card = _insight_to_card(insight)
    card.update({
        "status": insight.status,
        "event": {
            **card["event"],
            "summary": insight.event.summary,
            "published_at": (
                insight.event.primary_raw_item.published_at or insight.event.created_at
            ).isoformat(),
            "source": insight.event.primary_raw_item.source.name
            if insight.event.primary_raw_item.source_id else "",
        },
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
        "trace": [
            {
                "step_order": t.step_order,
                "step": t.step_name,
                "tool": t.tool_name,
                "ok": t.ok,
                "duration_ms": t.duration_ms,
                "sources": (t.output_data or {}).get("sources", []),
                "warnings": (t.output_data or {}).get("warnings", []),
            }
            for t in insight.tool_calls.all()
        ],
        "llm_usage": [
            {
                "model": u.model,
                "stage": u.stage,
                "prompt_tokens": u.prompt_tokens,
                "completion_tokens": u.completion_tokens,
                "cost_rub": float(u.cost_rub),
            }
            for u in insight.llm_usage.all()
        ],
        "updated_at": insight.updated_at.isoformat(),
    })
    return card


def get_chat_history(insight: Insight, limit: int = 8) -> list[dict]:
    """История чата по инсайту из журнала вызовов (user_msg → answer)."""
    logs = list(
        ToolCallLog.objects
        .filter(insight=insight, tool_name="ask")
        .order_by("-created_at")
        .values("input_data", "output_data")[: max(1, limit // 2)]
    )
    messages: list[dict] = []
    for row in reversed(logs):
        question = (row.get("input_data") or {}).get("user_msg", "")
        answer = (row.get("output_data") or {}).get("answer", "")
        if question:
            messages.append({"role": "user", "content": question})
        if answer:
            messages.append({"role": "assistant", "content": answer})
    return messages


def record_ask(insight: Insight, user, question: str, answer: str,
               resp) -> None:
    """Сохраняет ход чата и аудит вызова ML в одной транзакции."""
    with transaction.atomic():
        ToolCallLog.objects.create(
            insight=insight, user=user,
            step_order=0, step_name="chat", tool_name="ask", ok=True,
            input_data={"user_msg": question},
            output_data={
                "answer": answer,
                "sources": [s.model_dump() for s in resp.sources],
                "warnings": [w for t in resp.trace for w in t.warnings],
            },
        )
        for t in resp.trace:
            ToolCallLog.objects.create(
                insight=insight, user=user,
                step_order=t.step_order, step_name=t.step, tool_name=t.tool,
                ok=t.ok, duration_ms=t.duration_ms,
                output_data={"sources": t.sources, "warnings": t.warnings},
            )
        for u in resp.llm_usage:
            LLMUsageLog.objects.create(
                insight=insight, user=user,
                model=u.model, stage=u.stage,
                prompt_tokens=u.prompt_tokens,
                completion_tokens=u.completion_tokens,
                cost_rub=usage_cost(u),
            )


def get_candidates_for_user(user, limit: int = 20) -> list[dict]:
    if not user.company_id:
        return []
    company = Company.objects.get(pk=user.company_id)

    out = []
    events = Event.objects.all().order_by("-importance", "-created_at")[:limit]
    for ev in events:
        if ev.companies.filter(pk=company.pk).exists() or _matches_company(ev, company):
            out.append({
                "kind": "event",
                "id": ev.id,
                "title": ev.title,
                "event_type": ev.event_type,
                "importance": ev.importance,
                "topics": ev.topics,
                "source_raw_item_id": ev.id,
            })
        if len(out) >= limit:
            return out

    raw = RawItem.objects.filter(status="new").order_by("-created_at")[:limit]
    for r in raw:
        out.append({
            "kind": "raw_item",
            "id": r.id,
            "title": r.title[:200],
            "event_type": "",
            "importance": 0.0,
            "topics": [],
            "source_raw_item_id": r.id,
        })
    return out[:limit]


def _matches_company(event: Event, company: Company) -> bool:
    if company.industry and event.industries:
        if company.industry_label in event.industries:
            return True
    if company.region and event.regions:
        if company.region in event.regions:
            return True
    return False