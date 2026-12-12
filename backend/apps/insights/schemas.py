from typing import Literal

from ninja import Schema


class FeedItemOut(Schema):
    id: int
    relevance_score: float
    relevance_reasons: list[str]
    event: dict
    bank_view: dict
    ai_interpretation: dict
    feedback: int | None
    created_at: str


class FeedOut(Schema):
    items: list[FeedItemOut]
    total: int
    note: str


class CandidateOut(Schema):
    kind: str # "event" | "raw_item"
    id: int
    title: str
    event_type: str
    importance: float
    topics: list[str]
    source_raw_item_id: int


class RawCandidateOut(Schema):
    id: int
    title: str
    source: str
    status: str
    created_at: str

class FeedbackIn(Schema):
    value: Literal[-1, 0, 1]


class FeedbackOut(Schema):
    insight_id: int
    feedback: int | None
    removed: bool = False


class AskIn(Schema):
    question: str


class AskOut(Schema):
    answer: str
    sources: list[dict]
    insight_id: int
    trace: list[dict] = []
    llm_usage: list[dict] = []


class InsightDetailOut(Schema):
    """Полная карточка инсайта: 6 блоков + источники + трассировка + расход LLM."""
    id: int
    status: str
    relevance_score: float
    relevance_reasons: list[str]
    event: dict
    bank_view: dict
    ai_interpretation: dict
    feedback: int | None
    sources: list[dict]
    trace: list[dict]
    llm_usage: list[dict]
    created_at: str
    updated_at: str
