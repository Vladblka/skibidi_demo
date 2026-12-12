"""Отчёт по расходу LLM: по дням и этапам + самые дорогие инсайты.

Нужен для замеров «до/после» каждой фазы и для сверки бюджета с фактом:

    python manage.py llm_report --days 7
    python manage.py llm_report --days 1 --top 5
    python manage.py llm_report --days 30 --no-insights

День считается в UTC (TIME_ZONE проекта), как и в ``apps.audit.budget``.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.audit.budget import DAILY_LIMIT_RUB, get_budget_snapshot
from apps.insights.models import Insight, LLMUsageLog

STAGE_WIDTH = 24


def _rub(value) -> str:
    return f"{(value or 0):.2f}"


def _int(value) -> str:
    return f"{int(value or 0):,}".replace(",", " ")


class Command(BaseCommand):
    help = "Расход LLM по дням и этапам (calls, токены, ₽) + top-N самых дорогих инсайтов"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7, help="глубина отчёта, дней")
        parser.add_argument("--top", type=int, default=10,
                            help="сколько самых дорогих инсайтов показать (0 = не показывать)")
        parser.add_argument("--no-insights", dest="no_insights", action="store_true",
                            help="только разбивка по этапам, без топа инсайтов")

    def handle(self, *args, **opts):
        days = max(1, opts["days"])
        since = timezone.now() - timedelta(days=days)
        rows = list(
            LLMUsageLog.objects.filter(created_at__gte=since)
            .annotate(day=TruncDate("created_at"))
            .values("day", "stage")
            .annotate(calls=Count("id"), tin=Sum("prompt_tokens"),
                      tout=Sum("completion_tokens"), rub=Sum("cost_rub"))
            .order_by("day", "-rub")
        )

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Расход LLM за {days} дн. (UTC, с {since:%Y-%m-%d %H:%M})"))
        if not rows:
            self.stdout.write("  записей в llm_usage_logs нет")
        else:
            self.stdout.write(
                f"{'день':<12}{'этап':<{STAGE_WIDTH}}{'вызовов':>9}{'токены in':>12}"
                f"{'токены out':>12}{'₽':>10}")
            self._table(rows, self.stdout)

        if opts["no_insights"]:
            return

        top_n = max(0, opts["top"])
        if not top_n:
            return
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Самые дорогие инсайты (топ-{top_n} за {days} дн.)"))
        top = list(
            Insight.objects
            .filter(llm_usage__created_at__gte=since)
            .annotate(rub=Sum("llm_usage__cost_rub"),
                      calls=Count("llm_usage__id"))
            .select_related("user", "event")
            .order_by("-rub")[:top_n]
        )
        if not top:
            self.stdout.write("  нет инсайтов с учтённым расходом")
            return
        self.stdout.write(f"{'#':>8}  {'пользователь':<18}{'вызовов':>9}{'₽':>10}  новость")
        for insight in top:
            title = (insight.event.title if insight.event_id else "")[:50]
            self.stdout.write(
                f"{insight.pk:>8}  {insight.user.username:<18}"
                f"{insight.calls:>9}{_rub(insight.rub):>10}  {title}")

    def _table(self, rows, out) -> None:
        total = {"calls": 0, "tin": 0, "tout": 0, "rub": 0}
        day_totals: dict = {}
        for row in rows:
            out.write(
                f"{row['day']!s:<12}{row['stage'] or '-':<{STAGE_WIDTH}}"
                f"{row['calls']:>9}{_int(row['tin']):>12}{_int(row['tout']):>12}"
                f"{_rub(row['rub']):>10}")
            for key in total:
                total[key] += row[key] or 0
            day = day_totals.setdefault(row["day"], {"calls": 0, "tin": 0, "tout": 0, "rub": 0})
            for key in day:
                day[key] += row[key] or 0
        out.write("-" * (12 + STAGE_WIDTH + 9 + 12 + 12 + 10))
        for day, sums in day_totals.items():
            out.write(
                f"{day!s:<12}{'итого за день':<{STAGE_WIDTH}}"
                f"{sums['calls']:>9}{_int(sums['tin']):>12}{_int(sums['tout']):>12}"
                f"{_rub(sums['rub']):>10}")
        out.write(
            f"{'':<12}{'ИТОГО':<{STAGE_WIDTH}}{total['calls']:>9}"
            f"{_int(total['tin']):>12}{_int(total['tout']):>12}{_rub(total['rub']):>10}")
        self._budget_line()

    def _budget_line(self) -> None:
        snapshot = get_budget_snapshot()
        self.stdout.write(
            f"бюджет сегодня (UTC): {snapshot['spent_rub']} ₽ из {DAILY_LIMIT_RUB} ₽ "
            f"({snapshot['ratio']:.0%})")
