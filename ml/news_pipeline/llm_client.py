"""Асинхронный клиент OpenAI-совместимого API.

Единая точка входа: ``await call_llm(task, system, user, max_tokens, response_format=None) -> LLMResult``.

Что делает клиент:
* выбирает модель по задаче из конфига (основная -> запасная);
* temperature=0, system -> {"role": "system"}, данные -> {"role": "user"};
* 429 / 5xx / таймаут / обрыв соединения -> ретраи с экспоненциальной паузой (до max_retries);
  4xx (кроме 429) не ретраятся, но запрос уходит на запасную модель;
* response_format={"type": "json_object"}: если API его не принимает (400/422), клиент один раз
  запоминает это для модели и дальше работает в режиме «промпт + парсинг» (см. extract_json);
* отключение рассуждений через extra_body из конфига; если провайдер параметр отвергает, он тоже
  запоминается; если игнорирует, это видно по usage (reasoning_tokens / completion_tokens) и пишется в лог;
* reasoning_effort из конфига отправляется только задачам, где рассуждения разрешены;
* текст рассуждений (<think>…</think>, reasoning_content) в LLMResult.text не попадает.
Ключ API берётся только из окружения и нигде не логируется.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, TypeVar

from config import ROOT, Settings, load_config

log = logging.getLogger("newsai.llm")

JSON_OBJECT: dict[str, str] = {"type": "json_object"}
T = TypeVar("T")


# ───────────────────────── Типы ─────────────────────────

class LLMError(Exception):
    """Ошибка вызова LLM. retryable=True для 429/5xx/таймаутов/сетевых сбоев."""

    def __init__(self, message: str, status_code: int | None = None, retryable: bool = False,
                 kind: str = "api"):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.kind = kind  # api | timeout | network | config | empty


class FormatError(ValueError):
    """Ответ модели не удалось разобрать / он не прошёл схему."""


@dataclass
class LLMResult:
    text: str
    finish_reason: str | None
    usage: dict[str, float]
    model: str
    latency_ms: float
    requested_model: str | None = None
    fallback_used: bool = False
    attempts: int = 1
    json_mode: bool = False
    reasoning_chars: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def truncated(self) -> bool:
        """finish_reason == 'length': ответ оборван и считается непригодным."""
        return self.finish_reason == "length"


LLMCallable = Callable[..., Awaitable[LLMResult]]


# ───────────────────────── Разбор JSON из текста ─────────────────────────

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_reasoning(text: str) -> str:
    text = _THINK_RE.sub("", text)
    # незакрытый <think> (ответ оборван посреди рассуждений)
    idx = text.lower().find("<think>")
    if idx != -1:
        text = text[:idx]
    return text.strip()


def extract_json(text: str) -> Any:
    """Достаёт JSON из ответа: чистый JSON, ```json-ограждения или JSON внутри прозы."""
    if not text or not text.strip():
        raise FormatError("пустой ответ")
    text = strip_reasoning(text)
    candidates = [text.strip()]
    candidates += [m.strip() for m in _FENCE_RE.findall(text)]
    for cand in candidates:
        try:
            return json.loads(cand)
        except (json.JSONDecodeError, ValueError):
            pass
    dec = json.JSONDecoder()
    for src in candidates[::-1] + [text]:
        for m in re.finditer(r"[\{\[]", src):
            try:
                obj, _ = dec.raw_decode(src[m.start():])
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(obj, (dict, list)):
                return obj
    raise FormatError("в ответе нет валидного JSON")


# ───────────────────────── Окружение ─────────────────────────

def load_env(settings: Settings) -> Path | None:
    """Подгружает .env: путь из ENV_PATH, иначе default_env_path — рядом с пакетом или в корне проекта.
    Секреты не логируются."""
    from dotenv import load_dotenv

    raw = os.getenv(settings.llm.env_path_var) or settings.llm.default_env_path
    # .env может лежать как внутри news_pipeline/, так и в корне проекта рядом с другими сервисами
    for p in (Path(raw), ROOT / raw, ROOT.parent / raw):
        if p.is_file():
            load_dotenv(p, override=False)
            return p
    return None


def _status_of(exc: BaseException) -> int | None:
    for attr in ("status_code", "status"):
        v = getattr(exc, attr, None)
        if isinstance(v, int):
            return v
    resp = getattr(exc, "response", None)
    v = getattr(resp, "status_code", None)
    return v if isinstance(v, int) else None


def _usage_dict(usage: Any) -> dict[str, float]:
    if usage is None:
        return {}
    get = (lambda k: usage.get(k)) if isinstance(usage, dict) else (lambda k: getattr(usage, k, None))
    out = {k: int(get(k)) for k in ("prompt_tokens", "completion_tokens", "total_tokens") if get(k) is not None}
    det = get("completion_tokens_details")
    if det is not None:
        rt = det.get("reasoning_tokens") if isinstance(det, dict) else getattr(det, "reasoning_tokens", None)
        if rt is not None:
            out["reasoning_tokens"] = int(rt)
    # OpenCode возвращает фактическую стоимость запроса в usage.cost (USD).
    # Поле opencode несёт list_cost/allowance — по нему считаем стоимость Go-запросов,
    # у которых cost=0 (использование в пределах подписки).
    cost = get("cost")
    if cost is not None:
        try:
            out["cost"] = float(cost)
        except (TypeError, ValueError):
            pass
    oc = get("opencode")
    if isinstance(oc, dict):
        out["opencode"] = oc
    elif oc is not None:
        fields = ("billing_source", "list_cost", "allowance", "estimated")
        out["opencode"] = {k: getattr(oc, k, None) for k in fields if getattr(oc, k, None) is not None}
    return out


# ───────────────────────── Клиент ─────────────────────────

class LLMClient:
    def __init__(self, settings: Settings | None = None, sdk: Any = None,
                 sleep: Callable[[float], Awaitable[None]] | None = None):
        self.settings = settings or load_config()
        self._sdk = sdk
        self._sleep = sleep or asyncio.sleep
        self.usd_rub_rate = float(os.getenv("LLM_USD_RUB_RATE", self.settings.llm.usd_rub_rate))
        # Go просит стабильный идентификатор сессии для маршрутизации и prompt caching.
        self.session_id = os.getenv("OPENCODE_SESSION_ID") or uuid.uuid4().hex
        # кэши возможностей по модели: True/False; нет ключа = ещё не определено
        self.json_mode_supported: dict[str, bool] = {}
        self.extra_body_supported: dict[str, bool] = {}
        self.reasoning_effort_supported: dict[str, bool] = {}
        self._detect_lock = asyncio.Lock()
        self._warned: set[str] = set()

    # --- SDK ---
    def _get_sdk(self) -> Any:
        if self._sdk is None:
            from openai import AsyncOpenAI

            load_env(self.settings)
            self.usd_rub_rate = float(os.getenv("LLM_USD_RUB_RATE", self.usd_rub_rate))
            key = os.getenv(self.settings.llm.api_key_env)
            if not key:
                raise LLMError(
                    f"Не задан ключ API: переменная окружения {self.settings.llm.api_key_env} пуста. "
                    f"Создайте .env по образцу .env.example или укажите путь в {self.settings.llm.env_path_var}.",
                    kind="config")
            headers: dict[str, str] = {}
            if "opencode.ai" in self.settings.llm.base_url:
                # OpenCode Go: свой User-Agent и стабильная сессия для маршрутизации/кэша.
                headers = {
                    "User-Agent": "alfa-insights/0.1",
                    "x-opencode-session": self.session_id,
                }
            # max_retries=0: ретраями управляем сами
            self._sdk = AsyncOpenAI(
                api_key=key,
                base_url=self.settings.llm.base_url,
                max_retries=0,
                default_headers=headers,
            )
        return self._sdk

    # --- публичный API ---
    async def call(self, task: str, system: str, user: str, max_tokens: int,
                   response_format: dict | None = None, *, model: str | None = None,
                   fallback: bool = True) -> LLMResult:
        """model=... принудительно выбирает модель (для бенчмарка); fallback=False отключает запасную."""
        if task not in self.settings.tasks:
            raise LLMError(f"Неизвестная задача {task!r}", kind="config")
        models = [model] if model else self.settings.models_for(task)
        if model and fallback:
            fb = self.settings.tasks[task].fallback
            if fb and fb != model:
                models.append(fb)
        if not model and not fallback:
            models = models[:1]
        for m in models:
            if m not in self.settings.allowed_models:
                raise LLMError(f"Модель {m!r} не входит в список разрешённых", kind="config")
        last: LLMError | None = None
        for idx, m in enumerate(models):
            try:
                res = await self._call_with_retries(task, m, system, user, max_tokens, response_format)
                res.fallback_used = idx > 0
                res.requested_model = models[0]
                return res
            except LLMError as e:
                last = e
                if e.kind == "config" or e.status_code == 401:
                    raise
                if idx + 1 < len(models):
                    log.warning("task=%s модель %s недоступна (%s); переключаюсь на запасную %s",
                                task, m, e, models[idx + 1])
        raise LLMError(f"task={task}: все модели недоступны ({', '.join(models)}): {last}",
                       status_code=last.status_code if last else None, kind="unavailable")

    async def detect_json_mode(self, models: list[str] | None = None) -> dict[str, bool]:
        """Один раз при старте определяет, понимает ли модель response_format=json_object."""
        if models is None:
            models = sorted({m for t in self.settings.tasks for m in self.settings.models_for(t)})
        todo = [m for m in models if m not in self.json_mode_supported]
        task_for = {m: next(t for t in self.settings.tasks if m in self.settings.models_for(t)) for m in todo
                    if any(m in self.settings.models_for(t) for t in self.settings.tasks)}

        async def probe(m: str) -> None:
            try:
                await self._request(m, task_for.get(m, "reranker"), 'Верни JSON {"ok": true}.',
                                    "ping", 40, JSON_OBJECT, timeout=20, probing=True)
            except LLMError as e:
                log.info("проба json_object для %s не удалась (%s): определим при первом вызове", m, e)

        await asyncio.gather(*(probe(m) for m in todo))
        res = {m: self.json_mode_supported.get(m, True) for m in models}
        log.info("поддержка response_format=json_object: %s", res)
        return res

    # --- внутренности ---
    async def _call_with_retries(self, task, model, system, user, max_tokens, response_format) -> LLMResult:
        cfg = self.settings.llm
        timeout = self.settings.tasks[task].timeout_s
        for attempt in range(cfg.max_retries + 1):
            try:
                res = await self._request(model, task, system, user, max_tokens, response_format, timeout)
                res.attempts = attempt + 1
                return res
            except LLMError as e:
                if not e.retryable or attempt >= cfg.max_retries:
                    raise
                delay = min(cfg.backoff_max_s, cfg.backoff_base_s * (2 ** attempt)) + random.uniform(0, cfg.jitter_s)
                log.warning("task=%s model=%s попытка %d/%d: %s; пауза %.1f с",
                            task, model, attempt + 1, cfg.max_retries + 1, e, delay)
                await self._sleep(delay)
        raise AssertionError("unreachable")

    def _classify(self, exc: BaseException) -> LLMError:
        if isinstance(exc, LLMError):
            return exc
        if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
            return LLMError("таймаут запроса", retryable=True, kind="timeout")
        status = _status_of(exc)
        name = type(exc).__name__
        msg = f"{name}: {str(exc)[:300]}"
        if status is not None:
            return LLMError(msg, status_code=status, retryable=(status == 429 or status >= 500))
        if "Timeout" in name:
            return LLMError(msg, retryable=True, kind="timeout")
        if "Connection" in name or "Network" in name or isinstance(exc, (ConnectionError, OSError)):
            return LLMError(msg, retryable=True, kind="network")
        return LLMError(msg, kind="api")

    async def _request(self, model: str, task: str, system: str, user: str, max_tokens: int,
                       response_format: dict | None, timeout: float, probing: bool = False) -> LLMResult:
        sdk = self._get_sdk()
        want_json = bool(response_format) and response_format.get("type") == "json_object"
        use_json = want_json and self.json_mode_supported.get(model, True)
        extra_body = self.settings.extra_body_for(task, model) if self.extra_body_supported.get(model, True) else None
        reasoning_effort = (self.settings.reasoning_effort_for(task, model)
                            if self.reasoning_effort_supported.get(model, True) else None)
        tentative_json = want_json and model not in self.json_mode_supported
        tentative_extra = bool(extra_body) and model not in self.extra_body_supported
        tentative_effort = bool(reasoning_effort) and model not in self.reasoning_effort_supported

        for _ in range(4):  # до трёх «снижений» совместимости
            kwargs: dict[str, Any] = dict(
                model=model, temperature=0, max_tokens=max_tokens,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            )
            if use_json:
                kwargs["response_format"] = JSON_OBJECT
            elif response_format and not want_json:
                kwargs["response_format"] = response_format
            if extra_body:
                kwargs["extra_body"] = extra_body
            if reasoning_effort:
                kwargs["reasoning_effort"] = reasoning_effort
            t0 = time.perf_counter()
            try:
                resp = await asyncio.wait_for(sdk.chat.completions.create(**kwargs), timeout=timeout)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                err = self._classify(exc)
                if err.status_code in (400, 422) and (use_json or extra_body or reasoning_effort):
                    low = str(exc).lower()
                    json_hint = "response_format" in low or "json" in low
                    effort_hint = "reasoning_effort" in low or "effort" in low
                    extra_hint = any(w in low for w in ("thinking", "extra", "unknown", "unsupported",
                                                        "not support", "unrecognized", "additional"))
                    if use_json and json_hint:
                        log.warning("модель %s не принимает response_format=json_object (%s): "
                                    "режим «промпт + парсинг»", model, err)
                        use_json = False
                        self.json_mode_supported[model] = False
                        continue
                    if reasoning_effort and (effort_hint or not (json_hint or extra_hint)):
                        log.warning("модель %s отвергла reasoning_effort=%s (%s): запрос повторён без параметра",
                                    model, reasoning_effort, err)
                        reasoning_effort = None
                        self.reasoning_effort_supported[model] = False
                        continue
                    if extra_body:
                        log.warning("модель %s отвергла extra_body %s (%s): запрос повторён без параметра",
                                    model, extra_body, err)
                        extra_body = None
                        self.extra_body_supported[model] = False
                        continue
                    if use_json:
                        log.warning("модель %s не принимает response_format=json_object (%s): "
                                    "режим «промпт + парсинг»", model, err)
                        use_json = False
                        self.json_mode_supported[model] = False
                        continue
                    if reasoning_effort:
                        log.warning("модель %s отвергла reasoning_effort=%s (%s): запрос повторён без параметра",
                                    model, reasoning_effort, err)
                        reasoning_effort = None
                        self.reasoning_effort_supported[model] = False
                        continue
                raise err from exc
            latency_ms = (time.perf_counter() - t0) * 1000
            # запрос прошёл: фиксируем определённые возможности
            if tentative_json and use_json:
                self.json_mode_supported[model] = True
            if tentative_extra and extra_body:
                self.extra_body_supported[model] = True
            if tentative_effort and reasoning_effort:
                self.reasoning_effort_supported[model] = True
            return self._build_result(resp, model, task, latency_ms, use_json, bool(extra_body), max_tokens)
        raise LLMError("не удалось подобрать совместимые параметры запроса", status_code=400)

    def _build_result(self, resp: Any, model: str, task: str, latency_ms: float, json_mode: bool,
                      reasoning_off_requested: bool, max_tokens: int) -> LLMResult:
        choices = getattr(resp, "choices", None)
        if not choices:
            raise LLMError("провайдер вернул ответ без choices", retryable=True, kind="empty")
        ch = choices[0]
        msg = getattr(ch, "message", None)
        content = getattr(msg, "content", None) or ""
        reasoning = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None) or ""
        text = strip_reasoning(content) if "<think" in content.lower() else content.strip()
        usage = _usage_dict(getattr(resp, "usage", None))
        # OpenCode отдаёт стоимость в USD. Для Go cost может быть 0 (в пределах подписки),
        # поэтому для учёта расхода берём list_cost. В контракт backend кладём рубли.
        cost_usd = usage.get("cost")
        oc_usage = usage.get("opencode") or {}
        if (cost_usd is None or float(cost_usd) == 0) and oc_usage.get("list_cost") is not None:
            cost_usd = oc_usage.get("list_cost")
        if cost_usd is not None:
            try:
                usage["cost_usd"] = float(cost_usd)
                usage["cost_rub"] = round(float(cost_usd) * self.usd_rub_rate, 6)
            except (TypeError, ValueError):
                pass
        warnings: list[str] = []
        if self.settings.tasks[task].disable_reasoning:
            rt = usage.get("reasoning_tokens", 0) or 0
            ct = usage.get("completion_tokens", 0) or 0
            if rt > 0 or reasoning:
                warnings.append(f"reasoning_not_disabled(reasoning_tokens={rt}, chars={len(reasoning)})")
            elif ct > 30 + 3 * (len(text) / 2.5):
                warnings.append(f"possible_hidden_reasoning(completion_tokens={ct}, answer_chars={len(text)})")
            if warnings and model not in self._warned:
                self._warned.add(model)
                log.warning("task=%s model=%s: %s — параметр отключения рассуждений игнорируется или неизвестен "
                            "(extra_body=%s)", task, model, warnings[0], reasoning_off_requested)
        elif not text.strip() and usage.get("reasoning_tokens"):
            # бюджет кончился на рассуждениях: видно в логе и в LLMResult.warnings
            warnings.append(f"empty_content_reasoning(reasoning_tokens={usage['reasoning_tokens']})")
        return LLMResult(
            text=text, finish_reason=getattr(ch, "finish_reason", None), usage=usage,
            model=getattr(resp, "model", None) or model, latency_ms=round(latency_ms, 1),
            json_mode=json_mode, reasoning_chars=len(reasoning), warnings=warnings,
        )


# ───────────────────────── Модульный API ─────────────────────────

_default: Any = None


def get_client() -> Any:
    global _default
    if _default is None:
        _default = LLMClient()
    return _default


def set_client(client: Any) -> None:
    """Подменить клиент по умолчанию (тесты, мок)."""
    global _default
    _default = client


async def call_llm(task: str, system: str, user: str, max_tokens: int,
                   response_format: dict | None = None) -> LLMResult:
    """Единая функция вызова LLM. task: reranker | analysis | digest | topics."""
    return await get_client().call(task, system, user, max_tokens, response_format)


# ───────────────────────── Вызов + разбор с повтором ─────────────────────────

@dataclass
class CallTrace:
    attempts: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    reasoning_tokens: int = 0
    latency_ms: float = 0.0
    model: str | None = None
    fallback_used: bool = False
    cost_rub: float = 0.0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add(self, r: LLMResult) -> None:
        self.attempts += 1
        self.tokens_in += int(r.usage.get("prompt_tokens", 0))
        self.tokens_out += int(r.usage.get("completion_tokens", 0))
        self.reasoning_tokens += int(r.usage.get("reasoning_tokens", 0))
        self.cost_rub += float(r.usage.get("cost_rub", 0) or 0)
        self.latency_ms += r.latency_ms
        self.model = r.model
        self.fallback_used = self.fallback_used or r.fallback_used
        for w in r.warnings:
            if w not in self.warnings:
                self.warnings.append(w)

    def merge(self, other: "CallTrace") -> None:
        """Склеивает трассы двух вызовов (например, основной ответ + повтор на риски/возможности)."""
        self.attempts += other.attempts
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.reasoning_tokens += other.reasoning_tokens
        self.cost_rub += other.cost_rub
        self.latency_ms += other.latency_ms
        self.model = other.model or self.model
        self.fallback_used = self.fallback_used or other.fallback_used
        for w in other.warnings:
            if w not in self.warnings:
                self.warnings.append(w)
        self.errors.extend(other.errors)

    def as_dict(self) -> dict[str, Any]:
        return {"model": self.model, "attempts": self.attempts, "latency_ms": round(self.latency_ms, 1),
                "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "reasoning_tokens": self.reasoning_tokens, "cost_rub": round(self.cost_rub, 6),
                "fallback_used": self.fallback_used,
                "errors": list(self.errors), "warnings": list(self.warnings)}


class CallFailed(Exception):
    def __init__(self, reason: str, trace: CallTrace):
        super().__init__(reason)
        self.reason = reason
        self.trace = trace


async def call_json(call: LLMCallable, task: str, system: str, user: str, max_tokens: int,
                    parse: Callable[[LLMResult], T], *, parse_retries: int = 2,
                    length_factor: float = 1.5,
                    response_format: dict | None = JSON_OBJECT) -> tuple[T, CallTrace]:
    """Вызов LLM + разбор. Повторяет при невалидном JSON и при finish_reason='length'
    (во втором случае увеличивая max_tokens). Ошибки транспорта уже обработаны в клиенте."""
    trace = CallTrace()
    mt = max_tokens
    for _ in range(parse_retries + 1):
        try:
            res = await call(task, system, user, mt, response_format)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            trace.errors.append(f"llm_error: {str(e)[:200]}")
            raise CallFailed(f"llm_error: {str(e)[:200]}", trace) from e
        trace.add(res)
        if res.truncated:
            rt = int(res.usage.get("reasoning_tokens", 0) or 0)
            trace.errors.append(f"truncated(max_tokens={mt}, text_chars={len(res.text)}, reasoning_tokens={rt})")
            grow = mt * length_factor
            # рассуждения съели весь бюджет и текст пустой: 1.5x не хватит, растём от реального расхода
            if not res.text.strip() and rt:
                grow = max(grow, rt * 4 + 100)
            mt = int(grow) + 1
            continue
        try:
            return parse(res), trace
        except FormatError as e:
            trace.errors.append(f"format: {e}")
    raise CallFailed(trace.errors[-1] if trace.errors else "unknown", trace)
