"""B4: здоровье персональной ленты.

Показывает, у скольких активных пользователей нет ready-инсайтов, сколько
deferred накопилось, какое окно событий реально покрывает последние N событий
и сколько израсходовано из дневного бюджета.

    python manage.py insight_health
    python manage.py insight_health --json
    python manage.py insight_health --fail-on-alert   # для cron/CI
"""
from __future__ import annotations

import json
import os
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import DemoUser
from apps.audit.budget import get_budget_snapshot
from apps.insights.models import Insight
from apps.news.models import Event


class Command(BaseCommand):
    help = "Метрики и алерты персональной ленты (B4)"

    def add_arguments(self, parser):
        parser.add_argument("--active-days", type=int,
                            default=int(os.getenv("ANALYZER_ACTIVE_DAYS", "7")))
        parser.add_argument("--window", type=int,
                            default=int(os.getenv("ANALYZER_WINDOW", "1000")))
        parser.add_argument("--json", action="store_true", dest="as_json")
        parser.add_argument("--fail-on-alert", action="store_true")

    def _active_users(self, days: int):
        qs = DemoUser.objects.exclude(company__isnull=True)
        if days > 0:
            cutoff = timezone.now() - timedelta(days=days)
            qs = qs.filter(
                Q(last_seen__gte=cutoff) |
                Q(last_seen__isnull=True, date_joined__gte=cutoff)
            )
        return list(qs.values_list("id", flat=True))

    def handle(self, *args, **opts):
        user_ids = self._active_users(opts["active_days"])
        users_total = len(user_ids)
        users_ready = (
            Insight.objects.filter(user_id__in=user_ids, status="ready")
            .values("user_id").distinct().count()
        )
        users_zero = max(0, users_total - users_ready)
        ready = Insight.objects.filter(user_id__in=user_ids, status="ready")
        deferred = Insight.objects.filter(user_id__in=user_ids, status="deferred")
        ready_count, deferred_count = ready.count(), deferred.count()
        avg_ready = (
            sum(ready.values_list("relevance_score", flat=True)) / ready_count
            if ready_count else 0.0
        )
        avg_deferred = (
            sum(deferred.values_list("relevance_score", flat=True)) / deferred_count
            if deferred_count else 0.0
        )

        total_events = Event.objects.filter(embedding_search__isnull=False).count()
        window = list(
            Event.objects.filter(embedding_search__isnull=False)
            .order_by("-created_at")[: max(1, opts["window"])]
        )
        window_age_hours = (
            (timezone.now() - window[-1].created_at).total_seconds() / 3600
            if window else 0.0
        )
        coverage = len(window) / total_events if total_events else 0.0
        budget = get_budget_snapshot()

        alerts: list[str] = []
        if users_zero:
            alerts.append(f"users_zero={users_zero}")
        if total_events and coverage < 0.5:
            alerts.append(f"window_covers={coverage:.0%}")
        if deferred_count and avg_deferred < 0.2:
            alerts.append(f"avg_deferred={avg_deferred:.2f}")
        if budget["ratio"] >= 0.8:
            alerts.append(f"budget_ratio={budget['ratio']:.0%}")

        data = {
            "generated_at": timezone.now().isoformat(),
            "active_days": opts["active_days"],
            "users_total": users_total,
            "users_ready": users_ready,
            "users_zero": users_zero,
            "insights_ready": ready_count,
            "insights_deferred": deferred_count,
            "avg_ready": round(avg_ready, 3),
            "avg_deferred": round(avg_deferred, 3),
            "events_total": total_events,
            "window": len(window),
            "window_covers": round(coverage, 3),
            "window_age_hours": round(window_age_hours, 2),
            "budget": budget,
            "alerts": alerts,
        }

        if opts["as_json"]:
            self.stdout.write(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            self.stdout.write(
                f"активных пользователей: {users_total}, ready у {users_ready}, "
                f"пустых: {users_zero}"
            )
            self.stdout.write(
                f"инсайтов: ready {ready_count} (avg {avg_ready:.3f}), "
                f"deferred {deferred_count} (avg {avg_deferred:.3f})"
            )
            self.stdout.write(
                f"события: {total_events}, окно {len(window)} "
                f"({coverage:.0%}), возраст окна {window_age_hours:.1f} ч"
            )
            self.stdout.write(
                f"бюджет: {budget['spent_rub']} / {budget['limit_rub']} ₽ "
                f"({budget['ratio']:.0%})"
            )
            if alerts:
                self.stdout.write(self.style.WARNING(
                    "АЛЕРТЫ: " + ", ".join(alerts)
                ))
            else:
                self.stdout.write(self.style.SUCCESS("алертов нет"))

        if opts["fail_on_alert"] and alerts:
            raise CommandError("insight_health: " + ", ".join(alerts))
