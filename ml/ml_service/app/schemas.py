"""Контракт ML-сервиса — копия backend/apps/ml_gateway/schemas.py.

Держим копию, чтобы сервис можно было проверять отдельно от Django,
но имена и типы полей обязаны совпадать: backend валидирует ответ этими же моделями.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SourceRef(BaseModel):
    type: Literal["news", "analytics", "client_feature"]
    ref_id: str
    title: str = ""
    url: str = ""
    quote: str = ""


class TraceStep(BaseModel):
    step_order: int
    step: str
    tool: str
    ok: bool = True
    duration_ms: int | None = None
    sources: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class LLMUsage(BaseModel):
    model: str
    stage: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_rub: float = 0.0


# ---------- classify ----------

class ClassifyRequest(BaseModel):
    raw_item: dict
    known_companies_hint: list[dict] = Field(default_factory=list)


class ClassifyResponse(BaseModel):
    topics: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    event_type: str = ""
    importance: float = 0.5
    companies: list[str] = Field(default_factory=list)
    summary: str = ""
    trace: list[TraceStep] = Field(default_factory=list)
    llm_usage: list[LLMUsage] = Field(default_factory=list)


# ---------- analyze ----------

class BankView(BaseModel):
    text: str = ""
    label: str = "Позиция Альфа-Банка"
    sources: list[str] = Field(default_factory=list)
    quotes: list[dict] = Field(default_factory=list)


class AIInterspretation(BaseModel):
    what_happened: str = ""
    why_for_this_company: str = ""
    risks: list[str] = Field(default_factory=list)
    opportunities: list[str] = Field(default_factory=list)
    possible_actions: list[str] = Field(default_factory=list)
    confidence: float = 0.5


class Relevance(BaseModel):
    score: float = 0.0
    reasons: list[str] = Field(default_factory=list)


class AnalyzeRequest(BaseModel):
    request_id: str
    client_context: dict
    event: dict
    budget: dict = Field(default_factory=dict)


class AnalyzeResponse(BaseModel):
    request_id: str
    event: dict
    relevance: Relevance
    bank_view: BankView
    ai_interpretation: AIInterspretation
    sources: list[SourceRef] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    llm_usage: list[LLMUsage] = Field(default_factory=list)


# ---------- analyze_batch ----------

class AnalyzeBatchRequest(BaseModel):
    """Пачка кандидатов после косинусного поиска: реранкер → анализ → отсечка по скору."""
    request_id: str
    client_context: dict
    events: list[dict] = Field(default_factory=list)
    budget: dict = Field(default_factory=dict)
    min_score: int | None = None      # None = порог из конфига реранкера
    top_k: int | None = None          # None = top_n из конфига
    include_rejected: bool = True


class AnalyzedEvent(BaseModel):
    event: dict
    relevance: Relevance
    bank_view: BankView
    ai_interpretation: AIInterspretation
    sources: list[SourceRef] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    llm_usage: list[LLMUsage] = Field(default_factory=list)
    rerank_score: int = 0
    max_score: int = 11
    criteria: dict[str, bool] = Field(default_factory=dict)
    passed: bool = True


class RejectedEvent(BaseModel):
    event_id: str
    title: str = ""
    rerank_score: int = 0
    reason: str = ""


class AnalyzeBatchResponse(BaseModel):
    request_id: str
    items: list[AnalyzedEvent] = Field(default_factory=list)
    rejected: list[RejectedEvent] = Field(default_factory=list)
    meta: dict = Field(default_factory=dict)
    trace: list[TraceStep] = Field(default_factory=list)
    llm_usage: list[LLMUsage] = Field(default_factory=list)


# ---------- select ----------

class Candidate(BaseModel):
    event_id: str
    title: str
    score: float
    matched_topics: list[str] = Field(default_factory=list)


class SelectRequest(BaseModel):
    request_id: str = ""
    client_context: dict
    # окно, внутри которого выбираем: id событий (например, последние 30 новостей).
    # пустой список = искать по всей базе
    candidate_ids: list[str] = Field(default_factory=list)
    limit: int = 5
    min_similarity: float | None = None


class SelectResponse(BaseModel):
    request_id: str = ""
    candidates: list[Candidate] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)


# ---------- ask ----------

class InsightContext(BaseModel):
    """Уже посчитанная карточка инсайта: чат обсуждает её, а не пересчитывает анализ."""
    id: int | None = None
    relevance: Relevance = Field(default_factory=Relevance)
    bank_view: BankView = Field(default_factory=BankView)
    ai_interpretation: AIInterspretation | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    event: dict = Field(default_factory=dict)


class AskRequest(BaseModel):
    request_id: str
    insight_id: int
    client_context: dict
    event: dict
    # backend/apps/insights/api.py шлёт и строки, и словари — принимаем оба варианта.
    history: list[dict | str] = Field(default_factory=list)
    budget: dict = Field(default_factory=dict)
    insight: InsightContext | None = None


class AskResponse(BaseModel):
    request_id: str
    answer: str
    sources: list[SourceRef] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    llm_usage: list[LLMUsage] = Field(default_factory=list)
