"""Read-only эксперимент: какие кандидаты и баллы реранкера дают разные окна/пороги.

Запуск в контейнере:
    docker compose exec -T backend python scripts/experiment_insights.py

Скрипт НЕ создаёт и не меняет Insight: /analyze_batch вызывается с top_k=0,
поэтому анализ не запускается, а возвращаются только баллы реранкера.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import timedelta

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
sys.path.insert(0, "/app")

import django  # noqa: E402

django.setup()

from django.utils import timezone  # noqa: E402

from apps.accounts.models import DemoUser  # noqa: E402
from apps.clients.context import build_client_context  # noqa: E402
from apps.insights.services import build_event_payload, get_budget_snapshot  # noqa: E402
from apps.ml_gateway import client as ml_gateway  # noqa: E402
from apps.news.models import Event  # noqa: E402

USERS = [
    "ceo_demo",
    "cfo_demo",
    "treasurer_demo",
    "owner_demo",
    "accountant_demo",
    "admin_demo",
]

# (метка, размер окна, порог косинуса, сколько кандидатов просить у /select)
SCENARIOS = [
    ("w200_sim0", 200, 0.0, 20),
    ("w200_simneg1", 200, -1.0, 30),
    ("w1000_sim0", 1000, 0.0, 30),
    ("w1000_sim0_50", 1000, 0.0, 50),
    ("w1000_simneg1", 1000, -1.0, 50),
]


def ranked_scores(selected_ids: list[int], scores: dict[int, int], threshold: int,
                  top_k: int = 5) -> tuple[int, int, list[int]]:
    values = sorted((scores[i] for i in selected_ids if i in scores), reverse=True)
    eligible = [s for s in values if s >= threshold]
    return len(values), min(top_k, len(eligible)), eligible[:top_k]


def main() -> int:
    now = timezone.now()
    events = list(
        Event.objects.filter(
            embedding_search__isnull=False,
            created_at__gte=now - timedelta(days=30),
        )
        .select_related("primary_raw_item", "primary_raw_item__source")
        .order_by("-created_at")[:1000]
    )
    by_id = {e.pk: e for e in events}
    windows = {
        200: [e.pk for e in events[:200]],
        1000: [e.pk for e in events[:1000]],
    }
    budget = get_budget_snapshot()

    for username in USERS:
        user = (
            DemoUser.objects.exclude(company__isnull=True)
            .select_related("company")
            .filter(username=username)
            .first()
        )
        if user is None:
            print(json.dumps({"user": username, "error": "not found"}, ensure_ascii=False))
            continue

        ctx = build_client_context(user.company, user.role)
        selected: dict[str, list[int]] = {}
        union: set[int] = set()

        for label, size, min_similarity, limit in SCENARIOS:
            ids = [str(x) for x in windows[size]]
            try:
                candidates = ml_gateway.select(
                    ctx, ids, limit=limit, min_similarity=min_similarity
                )
            except Exception as exc:  # noqa: BLE001
                print(json.dumps(
                    {"user": username, "scenario": label, "select_error": str(exc)[:300]},
                    ensure_ascii=False,
                ))
                continue
            picked = []
            for candidate in candidates:
                try:
                    event_id = int(candidate.get("event_id") or 0)
                except (TypeError, ValueError):
                    continue
                if event_id in by_id:
                    picked.append(event_id)
                    union.add(event_id)
            selected[label] = picked

        scores: dict[int, int] = {}
        batch_error = None
        if union:
            payloads = [build_event_payload(by_id[event_id]) for event_id in sorted(union)[:80]]
            try:
                resp = ml_gateway.analyze_batch(
                    ctx,
                    payloads,
                    budget,
                    min_score=1,
                    top_k=0,          # ничего не анализируем: нужны только баллы реранкера
                    include_rejected=True,
                )
                scores = {
                    int(item.event_id): int(item.rerank_score)
                    for item in resp.rejected
                }
            except Exception as exc:  # noqa: BLE001
                batch_error = str(exc)[:300]

        result = {
            "user": username,
            "company": user.company.name,
            "industry": user.company.industry_label,
            "role": user.role,
            "events_total": len(events),
            "scenarios": {},
        }
        for label, _size, _min_similarity, _limit in SCENARIOS:
            ids = selected.get(label, [])
            values = sorted((scores[i] for i in ids if i in scores), reverse=True)
            result["scenarios"][label] = {
                "selected": len(ids),
                "scored": len(values),
                "scores": values,
                "pass_5": min(5, sum(s >= 5 for s in values)),
                "pass_4": min(5, sum(s >= 4 for s in values)),
                "pass_3": min(5, sum(s >= 3 for s in values)),
                "pass_1": min(5, sum(s >= 1 for s in values)),
            }
        if batch_error:
            result["batch_error"] = batch_error
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
