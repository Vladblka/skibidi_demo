"""Pydantic-модели: вход, профиль, ответы LLM и итоговый контракт для backend/frontend."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Impact = Literal["positive", "negative", "mixed", "none"]
Strength = Literal["high", "medium", "low"]
Confidence = Literal["high", "medium", "low"]
FactorType = Literal["growth", "risk"]
Basis = Literal["fact", "assumption"]
CRITERIA = ("c1", "c2", "c3", "c4", "c5")


# ───────────────────────── Вход ─────────────────────────

def _empty_to_none(v: Any) -> Any:
    if isinstance(v, str) and v.strip() in ("", "null", "NULL", "None", "nan", "NaN"):
        return None
    return v


class Company(BaseModel):
    """Поля как в исходной выгрузке; пустые значения = None («неизвестно»)."""
    model_config = ConfigDict(extra="ignore")

    SYNTHETIC_U: str
    ORG_TYPE: str | None = None
    OKFS_NAME: str | None = None
    COMPANY_AGE_YEARS_GRADATION: str | None = None
    ECO_MARK_LABEL: str | None = None
    MAINOKVED_CODE: str | None = None
    MAINOKVED_NAME: str | None = None
    NEGATIVEMARK: float | None = None
    AMOUNT_WORKERS_FNS_GRADATION: str | None = None
    AMOUNT_WORKERS_SPARK_GRADATION: str | None = None
    CL_TYPE: str | None = None
    CL_PRODUCT_RKO_MARK: float | None = None
    CL_PRODUCT_GAR_MARK: float | None = None
    CL_PRODUCT_LOA_MARK: float | None = None
    CL_PRODUCT_LEA_MARK: float | None = None
    CL_PRODUCT_DEP_MARK: float | None = None
    CL_PRODUCT_ZPP_MARK: float | None = None
    FTS_FLAG: float | None = None
    FTS_COUNTRY_NAME: str | None = None
    FACTORING_MARK: float | None = None
    REVENUE_COMPANY: float | None = None
    GROUP_ID: str | None = None
    CITY: str | None = None
    REGION: str | None = None

    @field_validator("*", mode="before")
    @classmethod
    def _blank(cls, v: Any) -> Any:
        v = _empty_to_none(v)
        if isinstance(v, str):
            v = v.strip()
        return v

    @field_validator(
        "NEGATIVEMARK", "CL_PRODUCT_RKO_MARK", "CL_PRODUCT_GAR_MARK", "CL_PRODUCT_LOA_MARK",
        "CL_PRODUCT_LEA_MARK", "CL_PRODUCT_DEP_MARK", "CL_PRODUCT_ZPP_MARK", "FTS_FLAG",
        "FACTORING_MARK", "REVENUE_COMPANY", mode="before",
    )
    @classmethod
    def _num(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.replace(",", ".").replace(" ", "")
        return v


class TopicIn(BaseModel):
    id: str
    text: str = Field(min_length=1)
    type: Literal["topic", "risk"] = "topic"


class Candidate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    article_id: str
    title: str = ""
    text: str = ""
    url: str | None = None
    source: str | None = None
    published_at: datetime | None = None
    language: str | None = None
    entities: list[str] = []
    matched_topics: list[str] = []
    rrf_score: float = 0.0
    duplicates_count: int = Field(1, ge=0)

    @field_validator("title", "text", mode="before")
    @classmethod
    def _none_str(cls, v: Any) -> Any:
        return "" if v is None else v

    @field_validator("rrf_score", mode="before")
    @classmethod
    def _none_rrf(cls, v: Any) -> Any:
        return 0.0 if v is None else v

    @field_validator("duplicates_count", mode="before")
    @classmethod
    def _none_dup(cls, v: Any) -> Any:
        return 1 if v is None else v


class Branch(BaseModel):
    """Строка таблицы филиалов: SYNTHETIC_F;CITY_NAME;RC_NAME;SYNTHETIC_U."""
    synthetic_f: str
    city: str | None = None
    rc: str | None = None


class Counterparty(BaseModel):
    """Агрегат по контрагенту: только роль, доля оборота и число платежей (без ID)."""
    role: Literal["supplier", "client"]
    share: float
    payments: int


class PaymentProfile(BaseModel):
    total_amount: float = 0.0
    total_payments: int = 0
    top: list[Counterparty] = []
    skipped_rows: int = 0


class UserProfile(BaseModel):
    company: Company
    branches: list[Branch] = []
    payments: PaymentProfile = PaymentProfile()


# ───────────────────────── Профиль ─────────────────────────

class Industry(BaseModel):
    okved_code: str | None = None
    okved_name: str | None = None


class Location(BaseModel):
    city: str | None = None
    region: str | None = None


class ForeignTrade(BaseModel):
    flag: bool | None = None
    country: str | None = None


class Revenue(BaseModel):
    value: float | None = None
    unit: str | None = None


class Topic(BaseModel):
    id: str
    text: str
    type: Literal["topic", "risk"] = "topic"
    axis: str | None = None


class CompanyProfile(BaseModel):
    """Профиль без идентификаторов компании в полях, которые уходят в LLM (см. build_summary)."""
    company_id: str
    industry: Industry = Industry()
    location: Location = Location()
    size: str | None = None
    age_years_range: str | None = None
    lifecycle_stage: str | None = None
    ownership: str | None = None
    org_type: str | None = None
    revenue: Revenue = Revenue()
    foreign_trade: ForeignTrade = ForeignTrade()
    financial_products: list[str] = []
    factoring: bool | None = None
    negative_mark: float | None = None
    branch_cities: list[str] = []
    payment_summary: list[str] = []
    topics: list[Topic] = []
    version: int = 1


# ───────────────────────── Ответы LLM ─────────────────────────

class RerankAnswer(BaseModel):
    model_config = ConfigDict(extra="ignore")
    c1: bool
    c2: bool
    c3: bool
    c4: bool = False
    c5: bool


class RerankBatchRow(RerankAnswer):
    id: str | int


class RerankBatchAnswer(BaseModel):
    """Ответ батчевого реранкера: по одному объекту критериев на статью."""
    model_config = ConfigDict(extra="ignore")
    results: list[RerankBatchRow]


class GeneratedTopic(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str | None = None
    text: str = Field(min_length=3)
    type: Literal["topic", "risk"] = "topic"
    axis: str | None = None


class Factor(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: FactorType
    description: str
    basis: Basis = "fact"
    quote: str = ""


class AiOpinionRaw(BaseModel):
    """Схема, которую должна вернуть модель анализа (AiOpinion из ТЗ)."""
    model_config = ConfigDict(extra="ignore")
    impact: Impact
    impact_strength: Strength
    summary: str
    factors: list[Factor] = []
    actions: list[str] = []
    confidence: Confidence

    @field_validator("factors", "actions", mode="before")
    @classmethod
    def _null_list(cls, v: Any) -> Any:
        return [] if v is None else v


# ───────────────────────── Итоговый контракт ─────────────────────────

class NewsOut(BaseModel):
    article_id: str
    title: str
    url: str | None = None
    source: str | None = None
    published_at: datetime | None = None
    text: str
    duplicates_count: int = 1


class RelevanceOut(BaseModel):
    score: int
    max_score: int
    criteria: dict[str, bool]
    matched_topics: list[str] = []


class FactorOut(BaseModel):
    type: FactorType
    description: str
    basis: Basis
    quote: str
    quote_verified: bool


class AiOpinionOut(BaseModel):
    impact: Impact
    impact_strength: Strength
    summary: str
    factors: list[FactorOut] = []
    actions: list[str] = []
    confidence: Confidence


class ValidationOut(BaseModel):
    schema_ok: bool
    quotes_verified_ratio: float
    needs_review: bool
    warnings: list[str] = []


class ModelOut(BaseModel):
    reranker: str | None = None
    analysis: str | None = None


class RetrievalInfo(BaseModel):
    """Семантическая связь новости с темами клиента (косинус эмбеддингов)."""
    matched_to: dict[str, float] = {}
    best_topic: str | None = None
    top_cosine: float | None = None


class ItemOut(BaseModel):
    rank: int
    news: NewsOut
    relevance: RelevanceOut
    ai_opinion: AiOpinionOut
    validation: ValidationOut
    model: ModelOut
    disclaimer: str
    retrieval: RetrievalInfo | None = None


class MetaRetrieval(BaseModel):
    topics_total: int = 0
    candidates_found: int = 0
    filtered_by_similarity: int = 0
    filtered_by_recency: int = 0


class MetaOut(BaseModel):
    status: Literal["ok", "degraded", "empty"]
    candidates_total: int
    passed_rerank: int
    analyzed: int
    shown: int
    failed: int
    empty_reason: str | None = None
    retrieval: MetaRetrieval | None = None


class Digest(BaseModel):
    summary: str
    key_risks: list[str] = []
    key_opportunities: list[str] = []
    recommended_actions: list[str] = []


class PipelineResult(BaseModel):
    schema_version: str = "1.0"
    company_id: str
    profile_version: int
    generated_at: datetime
    items: list[ItemOut]
    meta: MetaOut
    digest: Digest | None = None


def export_json_schema() -> dict[str, Any]:
    return PipelineResult.model_json_schema()
