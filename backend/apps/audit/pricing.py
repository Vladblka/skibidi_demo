"""Локальный расчёт стоимости вызова LLM.

Зачем не брать ``usage.cost`` у провайдера: DeepSeek его не отдаёт (см. ``_usage_dict``
в ``news_pipeline/llm_client.py``), поэтому ``LLMUsageLog.cost_rub`` всегда был 0,
``get_budget_snapshot()`` показывал 0 ₽ и дневной лимит не останавливал цикл никогда.

Считаем сами по токенам и настраиваемой цене за 1000 токенов. Ориентир — ``docs/METRICS.md``:
≈ 0.12 ₽ за статью анализа (≈1.5k prompt + ≈1.3k completion). Цены задаются в env, чтобы
смена тарифа провайдера не требовала пересборки образов:

    LLM_PRICE_PROMPT_RUB_PER_1K=0.02
    LLM_PRICE_COMPLETION_RUB_PER_1K=0.08

Если провайдер всё-таки вернул ``cost_rub`` > 0, используется он: факт важнее оценки.
"""
import os
from decimal import ROUND_HALF_UP, Decimal

QUANT = Decimal("0.0001")  # LLMUsageLog.cost_rub: decimal_places=4


def _price_from_env(name: str, default: str) -> Decimal:
    raw = os.getenv(name, default)
    try:
        value = Decimal(str(raw))
    except (ArithmeticError, ValueError):
        return Decimal(default)
    return value if value >= 0 else Decimal(default)


PROMPT_RUB_PER_1K = _price_from_env("LLM_PRICE_PROMPT_RUB_PER_1K", "0.02")
COMPLETION_RUB_PER_1K = _price_from_env("LLM_PRICE_COMPLETION_RUB_PER_1K", "0.08")


def estimate_cost(prompt_tokens: int, completion_tokens: int) -> Decimal:
    """Оценка стоимости вызова по токенам, ₽."""
    cost = (Decimal(int(prompt_tokens or 0)) * PROMPT_RUB_PER_1K
            + Decimal(int(completion_tokens or 0)) * COMPLETION_RUB_PER_1K) / Decimal(1000)
    return cost.quantize(QUANT, rounding=ROUND_HALF_UP)


def usage_cost(usage) -> Decimal:
    """Стоимость одного LLMUsage из ответа ML: факт от провайдера, иначе оценка по токенам."""
    reported = getattr(usage, "cost_rub", 0) or 0
    try:
        reported = Decimal(str(reported))
    except (ArithmeticError, ValueError):
        reported = Decimal(0)
    if reported > 0:
        return reported.quantize(QUANT, rounding=ROUND_HALF_UP)
    return estimate_cost(
        getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0),
    )
