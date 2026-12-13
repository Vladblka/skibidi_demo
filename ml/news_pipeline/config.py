"""Конфигурация: pydantic-модели с значениями по умолчанию + загрузка config.yaml.

Любое значение из config.yaml переопределяет значение по умолчанию. Секретов здесь нет:
API-ключ читается только из переменной окружения (см. llm_client.py).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = ROOT / "config.yaml"

# Прод-провайдер — DeepSeek. Вторая модель оставлена для локальной проверки через
# OpenCode Go (переключается переменными LLM_BASE_URL / LLM_MODEL / LLM_API_KEY_ENV).
ALLOWED_MODELS: tuple[str, ...] = ("deepseek-flash", "deepseek-v4.1-flash")
# Модели, которые разрешены, но не должны назначаться задачам и рекомендоваться бенчмарком.
NOT_RECOMMENDED_MODELS: tuple[str, ...] = ()
TASKS: tuple[str, ...] = ("reranker", "topics", "analysis", "digest", "ask")

# Параметры рассуждений: thinking включается только для задач, где рассуждения разрешены
# (disable_reasoning: false), и явно выключается для остальных.
# Если провайдер параметр отвергнет, клиент запомнит это и повторит запрос без него.
DEFAULT_MODEL_PARAMS: dict[str, dict[str, Any]] = {
    "deepseek-flash": {
        "reasoning_effort": "high",
        "extra_body": {"thinking": {"type": "enabled"}},
        "no_reasoning_extra_body": {"thinking": {"type": "disabled"}},
    },
    "deepseek-v4.1-flash": {
        "reasoning_effort": "high",
        "extra_body": {"thinking": {"type": "enabled"}},
        "no_reasoning_extra_body": {"thinking": {"type": "disabled"}},
    },
}


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LLMSettings(_Base):
    # Прод-провайдер — DeepSeek. Для локальной проверки можно переопределить
    # LLM_BASE_URL / LLM_API_KEY_ENV / LLM_MODEL (см. load_config).
    base_url: str = "https://api.deepseek.com"
    api_key_env: str = "DEEPSEEK_API_KEY"
    env_path_var: str = "ENV_PATH"
    default_env_path: str = ".env"
    max_retries: int = Field(3, ge=0, le=3)
    backoff_base_s: float = Field(1.0, ge=0)
    backoff_max_s: float = Field(20.0, ge=0)
    jitter_s: float = Field(0.25, ge=0)
    probe_json_mode: bool = True
    # OpenCode отдаёт usage.cost в долларах; в контракте backend стоимость хранится в рублях.
    usd_rub_rate: float = Field(80.0, gt=0)


class ModelSettings(_Base):
    # Параметры запроса, когда задаче разрешены рассуждения (disable_reasoning: false).
    extra_body: dict[str, Any] | None = None
    reasoning_effort: str | None = None
    # Параметры, которыми рассуждения выключаются (disable_reasoning: true).
    no_reasoning_extra_body: dict[str, Any] | None = None


class TaskSettings(_Base):
    primary: str
    fallback: str | None = None
    timeout_s: float = Field(30, gt=0)
    disable_reasoning: bool = False


class ProfileSettings(_Base):
    revenue_unit: str = "тыс. руб."
    topics_count: int = 10
    topics_max_tokens: int = 900


class EmbedSettings(_Base):
    """Эмбеддер кодирует только 10 тем: векторы новостей всегда лежат в БД."""
    backend: str = "sentence-transformers"   # sentence-transformers | stub
    model: str = "sergeyzh/rubert-mini-frida"
    dim: int | None = None                   # None = взять из модели
    normalize: bool = True
    device: str = "cpu"
    cache_dir: str = "models/"
    batch_size: int = Field(32, ge=1)
    # Префиксы как в embedder-сервисе alfa-meganews (prompt=prefix).
    # Документы в их БД посчитаны с "search_document: ", поэтому запросы кодируются тем же префиксом.
    prefix: str = ""
    query_prefix: str | None = None          # None = использовать prefix
    max_chars: int = 2000                    # для scripts/precompute_news_embeddings.py


class RetrievalSettings(_Base):
    per_topic_k: int = Field(8, ge=1)
    min_similarity: float = Field(0.35, ge=-1, le=1)
    max_candidates: int = Field(40, ge=1)
    recency_days: int = Field(30, ge=1)
    status_filter: str = "processed"
    concurrency: int = Field(10, ge=1)


class PaymentsSettings(_Base):
    top_n: int = Field(5, ge=1)
    min_payments: int = Field(1, ge=1)
    share_round: int = Field(2, ge=0)


class RerankerSettings(_Base):
    weights: dict[str, int] = {"c1": 3, "c2": 2, "c3": 2, "c4": 1, "c5": 3}
    min_score: int = 4
    top_n: int = Field(10, ge=0)
    freshness_days: int = 14
    future_tolerance_hours: int = 24
    text_chars: int = 1200
    min_text_chars: int = 40
    max_tokens: int = 80
    concurrency: int = Field(10, ge=1)
    max_fail_ratio: float = Field(0.5, gt=0, le=1)
    parse_retries: int = Field(2, ge=0, le=3)
    # Сколько статей уходит в один вызов реранкера. Батч экономит round-trip'ы к API;
    # при ошибке разбора группа автоматически пересчитывается по одной статье.
    batch_size: int = Field(4, ge=1, le=12)
    batch_text_chars: int = Field(900, ge=200)

    @model_validator(mode="after")
    def _check_weights(self) -> "RerankerSettings":
        if set(self.weights) != {"c1", "c2", "c3", "c4", "c5"}:
            raise ValueError("reranker.weights должен содержать ровно ключи c1..c5")
        return self

    @property
    def max_score(self) -> int:
        return sum(self.weights.values())


class AnalysisSettings(_Base):
    concurrency: int = Field(5, ge=1)
    max_tokens: int = 1000
    reasoning_headroom_tokens: int = 1500
    length_retry_factor: float = Field(1.5, ge=1.0)
    text_chars: int = 6000
    parse_retries: int = Field(2, ge=0, le=3)
    # Для статьи, прошедшей реранкер, требуем минимум один риск и одну возможность.
    # Если модель их не дала — один повтор с усиленной инструкцией.
    require_risk_and_opportunity: bool = True
    strict_retry: bool = True


class ValidationSettings(_Base):
    max_quote_chars: int = 200
    min_quote_fragment_chars: int = 8
    show_impact_none: bool = False
    show_needs_review: bool = True
    injection_marks_needs_review: bool = True
    injection_patterns: list[str] = []


class DigestSettings(_Base):
    enabled: bool = False
    max_tokens: int = 600


class OutputSettings(_Base):
    schema_version: str = "1.1"
    disclaimer: str = "Рекомендации сформированы моделью и не заменяют решение специалиста."
    dir: str = "output"
    schema_path: str = "schemas/result.schema.json"


class BenchmarkSettings(_Base):
    k: int = 5
    analysis_weights: dict[str, float] = {
        "valid_json": 0.3, "quotes_verified": 0.3, "impact_direction": 0.4,
    }


class Settings(_Base):
    llm: LLMSettings = LLMSettings()
    allowed_models: list[str] = list(ALLOWED_MODELS)
    models: dict[str, ModelSettings] = {
        k: ModelSettings.model_validate(v) for k, v in DEFAULT_MODEL_PARAMS.items()}
    tasks: dict[str, TaskSettings] = {
        "reranker": TaskSettings(primary="deepseek-flash", timeout_s=20, disable_reasoning=True),
        "topics": TaskSettings(primary="deepseek-flash", timeout_s=40, disable_reasoning=True),
        "analysis": TaskSettings(primary="deepseek-flash", timeout_s=40, disable_reasoning=False),
        "digest": TaskSettings(primary="deepseek-flash", timeout_s=40, disable_reasoning=True),
        "ask": TaskSettings(primary="deepseek-flash", timeout_s=60, disable_reasoning=True),
    }
    profile: ProfileSettings = ProfileSettings()
    embed: EmbedSettings = EmbedSettings()
    retrieval: RetrievalSettings = RetrievalSettings()
    payments: PaymentsSettings = PaymentsSettings()
    reranker: RerankerSettings = RerankerSettings()
    analysis: AnalysisSettings = AnalysisSettings()
    validation: ValidationSettings = ValidationSettings()
    digest: DigestSettings = DigestSettings()
    output: OutputSettings = OutputSettings()
    benchmark: BenchmarkSettings = BenchmarkSettings()
    naive_datetime_utc_offset_hours: int = 3
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _check_models(self) -> "Settings":
        allowed = set(self.allowed_models)
        if not allowed <= set(ALLOWED_MODELS):
            raise ValueError(f"В allowed_models есть неразрешённые модели: {sorted(allowed - set(ALLOWED_MODELS))}")
        missing = [t for t in TASKS if t not in self.tasks]
        if missing:
            raise ValueError(f"Не заданы модели для задач: {missing}")
        for name, t in self.tasks.items():
            for m in (t.primary, t.fallback):
                if m is None:
                    continue
                if m not in allowed:
                    raise ValueError(f"tasks.{name}: модель {m!r} не входит в список разрешённых")
                if m in NOT_RECOMMENDED_MODELS:
                    raise ValueError(f"tasks.{name}: модель {m!r} (VL) нельзя использовать в пайплайне")
        return self

    def models_for(self, task: str) -> list[str]:
        t = self.tasks[task]
        return [t.primary] + ([t.fallback] if t.fallback and t.fallback != t.primary else [])

    def extra_body_for(self, task: str, model: str) -> dict[str, Any] | None:
        ms = self.models.get(model)
        if ms is None:
            return None
        body = ms.no_reasoning_extra_body if self.tasks[task].disable_reasoning else ms.extra_body
        return dict(body) if body else None

    def reasoning_effort_for(self, task: str, model: str) -> str | None:
        """reasoning_effort отправляется только туда, где рассуждения разрешены."""
        if self.tasks[task].disable_reasoning:
            return None
        ms = self.models.get(model)
        return ms.reasoning_effort if ms else None


def _load_env_file() -> None:
    """Подхватывает .env для локального запуска; в Docker переменные уже в окружении."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    candidates = (
        Path(os.getenv("ENV_PATH") or ".env"),
        ROOT / ".env",
        ROOT.parent / ".env",
        ROOT.parent.parent / ".env",
    )
    for path in candidates:
        if path.is_file():
            load_dotenv(path, override=False)
            return


def _apply_env_overrides(data: dict[str, Any]) -> None:
    """Необязательный локальный override провайдера без правки прод-конфига.

    Пример для OpenCode Go (значения задаются только в локальном .env):
        LLM_BASE_URL=https://opencode.ai/inference/go/openai/v1
        LLM_API_KEY_ENV=OPENCODE_API_KEY
        LLM_MODEL=deepseek-v4.1-flash
    """
    base = os.getenv("LLM_BASE_URL")
    key_env = os.getenv("LLM_API_KEY_ENV")
    model = os.getenv("LLM_MODEL")
    if base or key_env:
        llm = data.setdefault("llm", {})
        if not isinstance(llm, dict):
            llm = {}
            data["llm"] = llm
        if base:
            llm["base_url"] = base
        if key_env:
            llm["api_key_env"] = key_env
    if model:
        allowed = list(data.get("allowed_models") or ALLOWED_MODELS)
        if model not in allowed:
            allowed.append(model)
        data["allowed_models"] = allowed
        tasks = data.setdefault("tasks", {})
        if not isinstance(tasks, dict):
            tasks = {}
            data["tasks"] = tasks
        for task in TASKS:
            task_cfg = tasks.get(task)
            if not isinstance(task_cfg, dict):
                task_cfg = {}
            task_cfg["primary"] = model
            tasks[task] = task_cfg


def load_config(path: str | os.PathLike | None = None) -> Settings:
    """Читает YAML (CONFIG_PATH или config.yaml рядом с модулем). Нет файла -> значения по умолчанию."""
    _load_env_file()
    p = Path(path or os.getenv("CONFIG_PATH") or DEFAULT_CONFIG_PATH)
    data: dict[str, Any] = {}
    if p.exists():
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    elif path or os.getenv("CONFIG_PATH"):
        raise FileNotFoundError(f"Файл конфигурации не найден: {p}")
    _apply_env_overrides(data)
    return Settings.model_validate(data)
