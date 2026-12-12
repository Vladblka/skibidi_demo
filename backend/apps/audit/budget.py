"""Контроль дневного бюджета LLM (500 ₽)."""
from datetime import date

from django.db.models import Sum

from apps.insights.models import LLMUsageLog

DAILY_LIMIT_RUB = float(__import__("os").getenv("LLM_DAILY_BUDGET_RUB", "500"))


def get_budget_snapshot(day: date | None = None) -> dict:
    day = day or date.today()
    spent = (
        LLMUsageLog.objects.filter(created_at__date=day)
        .aggregate(s=Sum("cost_rub"))["s"] or 0
    )
    spent = float(spent)
    ratio = spent / DAILY_LIMIT_RUB if DAILY_LIMIT_RUB else 0
    return {
        "date": day.isoformat(),
        "spent_rub": round(spent, 2),
        "limit_rub": DAILY_LIMIT_RUB,
        "ratio": round(ratio, 3),
        "allow_large_model": ratio < 0.9,
        "exhausted": ratio >= 1.0,
    }
