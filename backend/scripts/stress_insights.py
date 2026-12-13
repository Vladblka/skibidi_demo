"""Изолированный стресс-тест ленты: 100 пользователей, 5000 событий.

ML-слой замокан: реальные LLM/embedder не вызываются. Вся запись в БД
происходит внутри одной транзакции, в конце она откатывается.

Запуск:
    docker compose exec -T backend python scripts/stress_insights.py --users 100 --events 5000
    docker compose exec -T backend python scripts/stress_insights.py --users 20 --events 1000
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
sys.path.insert(0, "/app")

import django  # noqa: E402

django.setup()

from django.core.management import call_command  # noqa: E402
from django.db import connection, transaction  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.accounts.models import DemoUser  # noqa: E402
from apps.clients.models import Company  # noqa: E402
from apps.insights.analysis_key import build_analysis_key  # noqa: E402
from apps.insights.models import Insight, LLMUsageLog  # noqa: E402
from apps.news.models import Event, RawItem, Source  # noqa: E402

INDUSTRIES = [
    "manufacturing", "construction", "transport_logistics", "agriculture",
    "retail", "it_telecom", "wholesale", "other",
]
VECTOR = [0.01] * 312
PASSED_COMPANY_IDS: set[int] = set()
SELECT_CALLS = 0
BATCH_CALLS = 0
BATCH_CANDIDATES = 0


def _company_id(ctx: dict) -> int:
    raw = str((ctx.get("company") or {}).get("synthetic_u") or "")
    try:
        return int(raw.removeprefix("client_"))
    except ValueError:
        return 0


def fake_select(client_context, candidate_ids, limit=5, min_similarity=None):
    global SELECT_CALLS
    SELECT_CALLS += 1
    return [
        {"event_id": str(event_id), "title": f"stress {event_id}", "score": 0.5,
         "matched_topics": ["g1"]}
        for event_id in candidate_ids[: max(0, limit)]
    ]


def _rejected(event: dict, reason: str = "score<5"):
    return SimpleNamespace(
        event_id=str(event.get("id")),
        title=str(event.get("title", ""))[:200],
        rerank_score=4,
        reason=reason,
        model_dump=lambda: {"event_id": str(event.get("id")), "reason": reason},
    )


def _passed(event: dict):
    return SimpleNamespace(
        event=event,
        relevance=SimpleNamespace(score=0.55, reasons=["stress"]),
        bank_view=SimpleNamespace(model_dump=lambda: {"text": "stress"}),
        ai_interpretation=SimpleNamespace(model_dump=lambda: {"what_happened": "stress"}),
        sources=[],
        trace=[],
        llm_usage=[],
        rerank_score=6,
        max_score=11,
        criteria={"c1": True},
        passed=True,
    )


def fake_analyze_batch(client_context, events, budget, min_score=None, top_k=None,
                       include_rejected=True):
    global BATCH_CALLS, BATCH_CANDIDATES
    BATCH_CALLS += 1
    BATCH_CANDIDATES += len(events)
    passed = 5 if _company_id(client_context) in PASSED_COMPANY_IDS else 0
    items = [_passed(event) for event in events[:passed]]
    rejected = [_rejected(event) for event in events[passed:]]
    return SimpleNamespace(
        items=items,
        rejected=rejected,
        llm_usage=[],
        meta={"max_score": 11},
        trace=[],
    )


def make_data(users: int, events_count: int):
    now = timezone.now()
    source = Source.objects.create(slug="stress_src", name="Stress", type="manual")
    raw = RawItem.objects.create(
        source=source,
        title="Stress raw",
        body="Stress body",
        content_hash=f"stress-{timezone.now().timestamp()}",
        status="processed",
    )
    companies = []
    for idx in range(users):
        companies.append(Company.objects.create(
            name=f"Stress Company {idx:03d}",
            industry=INDUSTRIES[idx % len(INDUSTRIES)],
            org_type="ooo",
            region="moscow",
            city="Москва",
            revenue_company=100_000_000 + idx,
        ))
    for idx, company in enumerate(companies):
        DemoUser.objects.create(
            username=f"stress_{idx:03d}",
            company=company,
            role="cfo",
            last_seen=now,
        )
    # 70% пользователей получают 5 карточек, 30% — ноль (сценарий пустой ленты).
    PASSED_COMPANY_IDS.update(company.pk for idx, company in enumerate(companies) if idx % 10 < 7)

    created = Event.objects.bulk_create([
        Event(
            primary_raw_item=raw,
            title=f"Stress event {idx:04d}",
            summary=f"Stress summary {idx}",
            event_type="stress",
            importance=0.5,
            embedding_dedup=VECTOR,
            embedding_search=VECTOR,
            embedding_model="stress",
            embedded_at=now,
        )
        for idx in range(events_count)
    ], batch_size=500)
    # auto_now_add ставит одинаковое время; разносим события, чтобы окно было упорядочено.
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE events SET created_at = now() - (id * interval '1 second') "
            "WHERE id = ANY(%s)",
            [[event.pk for event in created]],
        )

    # Изолируем стресс-данные от демо-пользователей и их insights.
    DemoUser.objects.exclude(username__startswith="stress_").update(
        last_seen=now - timedelta(days=30)
    )
    return companies


def metrics(label: str, users: int, events_count: int) -> dict:
    stress_users = DemoUser.objects.filter(username__startswith="stress_")
    ready = Insight.objects.filter(user__in=stress_users, status="ready")
    deferred = Insight.objects.filter(user__in=stress_users, status="deferred")
    zero = sum(
        1 for user in stress_users
        if not Insight.objects.filter(user=user, status="ready").exists()
    )
    avg_ready = sum(ready.values_list("relevance_score", flat=True)) / max(1, ready.count())
    avg_deferred = sum(deferred.values_list("relevance_score", flat=True)) / max(1, deferred.count())
    window = min(1000, events_count)
    alerts = []
    if zero:
        alerts.append(f"users_zero={zero}")
    if events_count and window / events_count < 0.5:
        alerts.append(f"window_covers={window / events_count:.0%}")
    if deferred.count() and avg_deferred < 0.2:
        alerts.append(f"avg_deferred_score={avg_deferred:.2f}")
    return {
        "label": label,
        "users": users,
        "events": events_count,
        "ready": ready.count(),
        "deferred": deferred.count(),
        "users_zero": zero,
        "avg_ready": round(avg_ready, 3),
        "avg_deferred": round(avg_deferred, 3),
        "window": window,
        "alerts": alerts,
    }


def run_cycle(label: str, **opts) -> dict:
    global SELECT_CALLS, BATCH_CALLS, BATCH_CANDIDATES
    SELECT_CALLS = BATCH_CALLS = BATCH_CANDIDATES = 0
    t0 = time.perf_counter()
    with CaptureQueriesContext(connection) as queries:
        call_command("analyze_feed", verbosity=0, **opts)
    elapsed = time.perf_counter() - t0
    return {
        "label": label,
        "seconds": round(elapsed, 2),
        "select_calls": SELECT_CALLS,
        "batch_calls": BATCH_CALLS,
        "candidates": BATCH_CANDIDATES,
        "queries": len(queries),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=100)
    ap.add_argument("--events", type=int, default=5000)
    ap.add_argument("--stage", choices=["a", "ab"], default="ab")
    ap.add_argument("--full-repeat", action="store_true",
                    help="дополнительно прогнать второй цикл с окном 1000")
    args = ap.parse_args()

    with transaction.atomic():
        make_data(args.users, args.events)
        out = {"config": {"users": args.users, "events": args.events, "stage": args.stage}}

        with patch(
            "apps.insights.management.commands.analyze_feed.ml_gateway.select",
            side_effect=fake_select,
        ), patch(
            "apps.insights.management.commands.analyze_feed.ml_gateway.analyze_batch",
            side_effect=fake_analyze_batch,
        ):
            out["a_first_cycle"] = run_cycle(
                "A: первый цикл", window=1000, select=50, min_similarity=0.0,
                min_score=5, top_k=5, active_days=7,
            )
            out["a_metrics"] = metrics("A: после первого цикла", args.users, args.events)

            # Фиксированное окно 50: все последние 50 событий уже обработаны,
            # поэтому второй цикл должен быть пустым (проверка идемпотентности).
            out["a_second_cycle"] = run_cycle(
                "A: повторный цикл без изменений", window=50, select=50,
                min_similarity=0.0, min_score=5, top_k=5, active_days=7,
                retry_limit=0,
            )
            out["a_second_metrics"] = metrics("A: после второго цикла", args.users, args.events)

            if args.full_repeat:
                out["a_full_window_second_cycle"] = run_cycle(
                    "A: второй цикл с окном 1000", window=1000, select=50,
                    min_similarity=0.0, min_score=5, top_k=5, active_days=7,
                )
                out["a_full_window_metrics"] = metrics(
                    "A: после второго полного окна", args.users, args.events
                )

            if args.stage == "ab":
                # B3: меняем профиль у 10 пустых пользователей. Старые deferred
                # должны пересмотреться автоматически по analysis_key, без ручного сброса.
                zero_companies = [
                    c for c in Company.objects.filter(name__startswith="Stress Company")
                    if not Insight.objects.filter(company=c, status="ready").exists()
                ][:10]
                for company in zero_companies:
                    company.industry = "manufacturing"
                    company.save(update_fields=["industry"])
                    PASSED_COMPANY_IDS.add(company.pk)
                changed_company_ids = {c.pk for c in zero_companies}
                # Для неизменившихся профилей фиксируем новый ключ окна 50,
                # чтобы B3 не считал их старыми и не пересматривал всю базу.
                for user in DemoUser.objects.filter(username__startswith="stress_"):
                    if user.company_id in changed_company_ids:
                        continue
                    key = build_analysis_key(
                        user, user.company, window=50, select=50,
                        min_similarity=0.0, min_score=5, top_k=5,
                    )
                    Insight.objects.filter(user=user).update(analysis_key=key)
                out["b3_retry_cycle"] = run_cycle(
                    "B3: retry изменившихся профилей", window=50, select=50,
                    min_similarity=0.0, min_score=5, top_k=5, active_days=7,
                    retry_limit=10, retry_min_relevance=0.35,
                )
                out["b3_metrics"] = metrics("B3: после retry", args.users, args.events)

            # B4-прототип: бюджет не должен ломать цикл молча.
            LLMUsageLog.objects.create(
                insight=None, user=None, model="stress", stage="budget",
                prompt_tokens=0, completion_tokens=0, cost_rub=500,
            )
            out["budget_cycle"] = run_cycle(
                "B4: цикл при исчерпанном бюджете", window=50, select=50,
                min_similarity=0.0, min_score=5, top_k=5, active_days=7,
            )

        print(__import__("json").dumps(out, ensure_ascii=False, indent=2))
        transaction.set_rollback(True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
