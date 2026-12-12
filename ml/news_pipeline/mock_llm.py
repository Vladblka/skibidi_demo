"""Мок LLM для офлайн-тестов и demo --mock: без сети и ключа, ответы детерминированы по новости.

Новость определяется по заголовку в пользовательском сообщении (article_id в промпты не передаётся).
Сценарии сбоев задаются при создании: fail_ids, bad_json_first, truncate_first, overrides.
"""
from __future__ import annotations

import asyncio
import json
from collections import Counter, defaultdict
from typing import Any, Iterable

from llm_client import LLMError, LLMResult

# id новостей из data/news_db.json
RERANK_TABLE: dict[str, dict[str, bool]] = {
    "1650": dict(c1=True, c2=False, c3=True, c4=True, c5=True),     # пошлины
    "1651": dict(c1=True, c2=False, c3=True, c4=True, c5=True),     # маркировка
    "1652": dict(c1=True, c2=False, c3=False, c4=True, c5=True),    # курс
    "1653": dict(c1=False, c2=True, c3=True, c4=True, c5=True),     # регион
    "1654": dict(c1=True, c2=False, c3=False, c4=True, c5=False),   # спрос
    "1655": dict(c1=True, c2=True, c3=False, c4=True, c5=True),     # топливо
}

NONE_OPINION = {"impact": "none", "impact_strength": "low", "summary": "Прямого влияния на компанию нет.",
                "factors": [], "actions": [], "confidence": "high"}


def _op(impact: str, strength: str, summary: str, factors: list[tuple], actions: list[str],
        confidence: str = "medium") -> dict:
    return {"impact": impact, "impact_strength": strength, "summary": summary,
            "factors": [{"type": t, "description": d, "basis": b, "quote": q} for t, d, b, q in factors],
            "actions": actions, "confidence": confidence}


ANALYSIS_TABLE: dict[str, dict] = {
    "1650": _op("negative", "high", "Пошлина 15% на ноутбуки и серверы удорожит закупки компании с декабря 2026 года.",
                [("risk", "Новая ввозная пошлина повысит закупочные цены", "fact",
                  "С 1 декабря 2026 года ставка на ноутбуки, настольные компьютеры и серверы составит 15% от таможенной стоимости."),
                 ("risk", "Ожидается рост закупочных цен в первом квартале 2027 года", "assumption",
                  "ожидают роста закупочных цен на 10-18% уже в первом квартале 2027 года")],
                ["Закупить складской запас до 1 декабря 2026 года",
                 "Пересмотреть прайс-листы и договоры с клиентами"]),
    "1651": _op("negative", "medium", "Маркировка и сертификация увеличат административные расходы оптового продавца.",
                [("risk", "Обязанность вносить сведения о каждой единице техники", "fact",
                  "оптовые продавцы обязаны вносить сведения о каждой единице техники в систему прослеживаемости"),
                 ("risk", "Дополнительные сроки на сертификацию серверов", "fact",
                  "срок оформления составит до 30 рабочих дней")],
                ["Подготовить учётную систему к маркировке к 1 марта 2027 года"]),
    "1652": _op("negative", "high", "Ослабление рубля удорожает импортные закупки и давит на маржу.",
                [("risk", "Рост себестоимости импортных поставок", "fact",
                  "Компании, закупающие технику за рубежом, отмечают рост себестоимости поставок")],
                ["Рассмотреть валютное хеджирование или предоплату по фиксированному курсу",
                 "Ввести валютную привязку в прайс-листах"]),
    "1653": _op("positive", "medium", "Региональная программа даёт доступ к льготным займам и субсидированию аренды.",
                [("growth", "Льготное финансирование для компаний до 15 сотрудников", "fact",
                  "льготные займы под 4% годовых и субсидирование аренды офисов")],
                ["Подготовить заявку на льготный займ к 15 января 2027 года"]),
    "1654": _op("positive", "medium", "Рост корпоративного спроса на ПО и оборудование расширяет рынок сбыта.",
                [("growth", "Увеличение корпоративных закупок ПО и серверов", "fact",
                  "увеличили закупки программного обеспечения и серверного оборудования на 22%")],
                ["Усилить работу с корпоративными клиентами по рабочим станциям и лицензиям"]),
    "1655": _op("negative", "low", "Подорожание дизельного топлива повысит расходы на доставку.",
                [("risk", "Рост цен на дизельное топливо в регионе", "fact",
                  "дизельное горючее подорожало на 8% за неделю")],
                ["Пересмотреть тарифы на доставку и договоры с перевозчиками"], "medium"),
}

# 10 смежных тем, которые мок генерирует под клиента (рядом с ними retrieval находит новости фикстуры).
TOPICS_REPLY = {"topics": [
    {"id": "g1", "text": "пошлины и ограничения на ввоз компьютерной техники", "type": "topic", "axis": "импорт"},
    {"id": "g2", "text": "обязательная маркировка и сертификация ИТ-оборудования", "type": "risk", "axis": "регуляторика"},
    {"id": "g3", "text": "курс доллара и стоимость импортных закупок", "type": "risk", "axis": "валюта"},
    {"id": "g4", "text": "льготные займы и субсидии для малого бизнеса в Новосибирской области", "type": "topic", "axis": "регион"},
    {"id": "g5", "text": "корпоративный спрос на программное обеспечение и серверы", "type": "topic", "axis": "спрос"},
    {"id": "g6", "text": "рост цен на бензин и дизтопливо", "type": "risk", "axis": "логистика"},
    {"id": "g7", "text": "налоги и отчётность для оптовой торговли", "type": "risk", "axis": "налоги"},
    {"id": "g8", "text": "конкуренция и цены на компьютерную технику", "type": "topic", "axis": "конкуренция"},
    {"id": "g9", "text": "кадры и зарплаты в ИТ-рознице", "type": "risk", "axis": "кадры"},
    {"id": "g10", "text": "аренда складов и коммерческой недвижимости", "type": "risk", "axis": "недвижимость"},
]}


class MockLLM:
    """Совместим с LLMClient.call: ``await mock.call(task, system, user, max_tokens, response_format)``."""

    def __init__(self, articles: Iterable[Any] | None = None, *,
                 fail_ids: set[str] | None = None, fail_all: dict[str, bool] | None = None,
                 bad_json_first: dict[str, int] | None = None, truncate_first: dict[str, int] | None = None,
                 distort_quote_ids: set[str] | None = None, overrides: dict[str, dict] | None = None,
                 topics_reply: dict | None = None, topics_fail: bool = False,
                 latency_ms: float = 12.0, model_names: dict[str, str] | None = None):
        titles: dict[str, str] = {}
        for a in articles or []:
            title = getattr(a, "title", None) if not isinstance(a, dict) else a.get("title")
            aid = getattr(a, "id", None) if not isinstance(a, dict) else a.get("id")
            if title and aid is not None:
                titles[title] = str(aid)
        self.titles = titles
        self.fail_ids = fail_ids or set()
        self.fail_all = fail_all or {}
        self.bad_json_first = dict(bad_json_first or {})
        self.truncate_first = dict(truncate_first or {})
        self.distort_quote_ids = distort_quote_ids or set()
        self.overrides = overrides or {}
        self.topics_reply = dict(topics_reply or TOPICS_REPLY)
        self.topics_fail = topics_fail
        self.latency_ms = latency_ms
        self.model_names = model_names or {"reranker": "mock/reranker", "analysis": "mock/analysis",
                                           "topics": "mock/topics", "digest": "mock/digest"}
        self.calls: list[dict[str, Any]] = []
        self.calls_by_task: Counter = Counter()
        self.calls_by_article: dict[tuple[str, str], int] = defaultdict(int)

    def article_id(self, user: str) -> str | None:
        for title, aid in self.titles.items():
            if f"Заголовок: {title}\n" in user:
                return aid
        return None

    async def call(self, task: str, system: str, user: str, max_tokens: int,
                   response_format: dict | None = None, *, model: str | None = None, **_: Any) -> LLMResult:
        await asyncio.sleep(0)
        aid = self.article_id(user) if task in ("reranker", "analysis") else None
        self.calls.append(dict(task=task, system=system, user=user, max_tokens=max_tokens,
                               response_format=response_format, article_id=aid))
        self.calls_by_task[task] += 1
        if aid:
            self.calls_by_article[(task, aid)] += 1
        if self.fail_all.get(task) or (task == "topics" and self.topics_fail):
            raise LLMError(f"mock: сервис недоступен ({task})", status_code=503, retryable=False)
        if aid and aid in self.fail_ids and task in ("reranker", "analysis"):
            raise LLMError(f"mock: сервис недоступен ({task}, {aid})", status_code=503, retryable=False)

        text = self._reply(task, aid)
        finish = "stop"
        if aid:
            k = (task, aid)
            n_trunc = self.truncate_first.get(f"{task}:{aid}", 0)
            n_bad = self.bad_json_first.get(f"{task}:{aid}", 0)
            seen = self.calls_by_article[k]
            if seen <= n_trunc:
                text, finish = text[: max(10, len(text) // 3)], "length"
            elif seen <= n_trunc + n_bad:
                text = "Конечно! Вот мой ответ: {это не JSON"
        toks_in = max(1, len(system + user) // 4)
        toks_out = max(1, len(text) // 3)
        return LLMResult(text=text, finish_reason=finish,
                         usage={"prompt_tokens": toks_in, "completion_tokens": toks_out,
                                "total_tokens": toks_in + toks_out},
                         model=model or self.model_names[task], latency_ms=self.latency_ms,
                         requested_model=model or self.model_names[task])

    def _reply(self, task: str, aid: str | None) -> str:
        if task == "topics":
            return json.dumps(self.topics_reply, ensure_ascii=False)
        if task == "digest":
            return json.dumps({"summary": "Главные факторы: пошлины и курс валют.",
                               "key_risks": ["Пошлины на технику", "Ослабление рубля"],
                               "key_opportunities": ["Региональные субсидии"],
                               "recommended_actions": ["Сделать запас до 1 декабря"]}, ensure_ascii=False)
        if task == "reranker":
            return json.dumps(RERANK_TABLE.get(aid or "", dict(c1=False, c2=False, c3=False, c4=False, c5=False)))
        op = self.overrides.get(aid or "") or ANALYSIS_TABLE.get(aid or "", NONE_OPINION)
        op = json.loads(json.dumps(op))
        if aid in self.distort_quote_ids:
            for f in op["factors"]:
                f["quote"] = f["quote"].replace("15%", "25%").replace("на 22%", "на 42%")
        return "```json\n" + json.dumps(op, ensure_ascii=False) + "\n```"
