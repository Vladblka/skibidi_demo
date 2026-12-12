"""Модуль 3. Валидация ответа анализа (код, без LLM).

1. Формат: JSON парсится, проходит pydantic, enum допустимы, ответ не оборван.
2. Цитаты: нормализованная цитата должна входить в нормализованный текст статьи.
3. Согласованность: none без факторов, positive/negative не только с противоположными факторами,
   при заявленном влиянии есть actions, у факторов заполнены type и description.
4. Безопасность: в ответе нет URL, которых нет в тексте статьи.
5. Политика показа: impact=none и needs_review настраиваются в config.yaml.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from config import Settings, ValidationSettings
from llm_client import FormatError, LLMResult, extract_json
from schemas import AiOpinionOut, AiOpinionRaw, FactorOut, ValidationOut

# ───────────────────────── Разбор формата ─────────────────────────


def parse_opinion(result: LLMResult) -> AiOpinionRaw:
    """LLMResult -> AiOpinionRaw. FormatError, если ответ оборван, не JSON или не проходит схему."""
    if result.truncated:
        raise FormatError("ответ оборван (finish_reason=length)")
    obj = extract_json(result.text)
    if isinstance(obj, list) and len(obj) == 1 and isinstance(obj[0], dict):
        obj = obj[0]
    if not isinstance(obj, dict):
        raise FormatError("ожидался JSON-объект")
    try:
        return AiOpinionRaw.model_validate(obj)
    except ValidationError as e:
        msgs = "; ".join(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:5])
        raise FormatError(f"схема не пройдена: {msgs}") from e


# ───────────────────────── Нормализация и цитаты ─────────────────────────

_QUOTES = dict.fromkeys("«»„“”‟\"‘’‚‛'`´", "'")
_DASHES = dict.fromkeys("‐‑‒–—―−", "-")
_TRANS = str.maketrans({**_QUOTES, **_DASHES, "ё": "е", "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u200b": ""})
_ELLIPSIS_RE = re.compile(r"\s*(?:\.{3,}|…|\[\s*\.{3}\s*\]|\[…\])\s*")
_WS_RE = re.compile(r"\s+")


def normalize(s: str) -> str:
    """lower, единые кавычки/тире, ё->е, схлопнутые пробелы."""
    return _WS_RE.sub(" ", s.lower().translate(_TRANS)).strip()


def _strip_edges(s: str) -> str:
    return s.strip(" .,;:!?-'")


def verify_quote(quote: str, article_norm: str, min_fragment: int = 8) -> bool:
    """Цитата подтверждена, если нормализованная цитата входит в нормализованный текст.
    Многоточие допускается: каждая часть (не короче min_fragment) должна входить в текст по порядку."""
    q = normalize(quote)
    if not q:
        return False
    if q in article_norm:
        return True
    parts = [_strip_edges(p) for p in _ELLIPSIS_RE.split(q)]
    parts = [p for p in parts if p]
    if len(parts) < 2 and q.strip(" .") != q:
        parts = [_strip_edges(q)]
    if not parts or any(len(p) < min_fragment for p in parts):
        return False
    pos = 0
    for p in parts:
        i = article_norm.find(p, pos)
        if i < 0:
            return False
        pos = i + len(p)
    return True


# ───────────────────────── URL ─────────────────────────

_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'«»)\]]+", re.IGNORECASE)


def _norm_url(u: str) -> str:
    return re.sub(r"^(https?://)?(www\.)?", "", u.lower().rstrip(".,;:!?)/"))


def find_foreign_urls(texts: list[str], allowed_source: str) -> list[str]:
    allowed = _norm_url_set(allowed_source)
    bad = []
    for t in texts:
        for m in _URL_RE.findall(t):
            n = _norm_url(m)
            if n not in allowed and not any(n.startswith(a) or a.startswith(n) for a in allowed):
                bad.append(m)
    return bad


def _norm_url_set(source: str) -> set[str]:
    return {_norm_url(m) for m in _URL_RE.findall(source)}


# ───────────────────────── Основная валидация ─────────────────────────

@dataclass
class ValidatedOpinion:
    opinion: AiOpinionOut
    validation: ValidationOut
    injection_suspected: bool = False
    hidden_reason: str | None = None   # заполняется apply_show_policy


def detect_injection(text: str, patterns: list[str]) -> list[str]:
    """Возвращает список сработавших шаблонов prompt injection в тексте статьи."""
    hits = []
    for p in patterns:
        if re.search(p, text, re.IGNORECASE | re.UNICODE):
            hits.append(p)
    return hits


def validate_opinion(raw: AiOpinionRaw, article_text: str, cfg: ValidationSettings, *,
                     article_title: str = "", article_url: str | None = None,
                     schema_ok: bool = True) -> ValidatedOpinion:
    """Проверяет цитаты, согласованность и безопасность. Возвращает ответ для контракта + блок validation."""
    warnings: list[str] = []
    needs_review = False
    article_norm = normalize(article_text)

    # --- цитаты ---
    factors_out: list[FactorOut] = []
    for f in raw.factors:
        q = f.quote.strip()
        ok = verify_quote(q, article_norm, cfg.min_quote_fragment_chars)
        if q and len(q) > cfg.max_quote_chars:
            warnings.append(f"quote_too_long({len(q)}>{cfg.max_quote_chars})")
        if not q:
            warnings.append("empty_quote")
        elif not ok:
            warnings.append("quote_not_found")
        factors_out.append(FactorOut(type=f.type, description=f.description.strip(), basis=f.basis,
                                     quote=q, quote_verified=ok))
    ratio = round(sum(f.quote_verified for f in factors_out) / len(factors_out), 3) if factors_out else 0.0
    if raw.impact == "none" and not factors_out:
        ratio = 1.0  # проверять нечего

    confidence = raw.confidence
    if raw.impact != "none" and not any(f.quote_verified for f in factors_out):
        confidence = "low"
        needs_review = True
        warnings.append("no_verified_quotes")

    # --- согласованность ---
    types = {f.type for f in raw.factors}
    if raw.impact == "none":
        if raw.factors:
            warnings.append("inconsistent: impact=none, но есть факторы")
            needs_review = True
        if raw.actions:
            warnings.append("inconsistent: impact=none, но есть actions")
    else:
        if raw.impact == "positive" and types and types == {"risk"}:
            warnings.append("inconsistent: impact=positive только с risk-факторами")
            needs_review = True
        if raw.impact == "negative" and types and types == {"growth"}:
            warnings.append("inconsistent: impact=negative только с growth-факторами")
            needs_review = True
        if not raw.factors:
            warnings.append("inconsistent: заявлено влияние, но нет факторов")
            needs_review = True
        if not raw.actions:
            warnings.append("inconsistent: заявлено влияние, но actions пусты")
            needs_review = True
        if raw.impact == "mixed" and len(types) == 1:
            warnings.append("mixed_with_single_factor_type")
    if any(not f.description.strip() for f in raw.factors):
        warnings.append("inconsistent: у фактора пустое описание")
        needs_review = True
    if not raw.summary.strip():
        warnings.append("empty_summary")
        needs_review = True

    # --- безопасность: URL ---
    source = f"{article_title}\n{article_text}\n{article_url or ''}"
    resp_texts = [raw.summary, *raw.actions, *(f.description for f in raw.factors), *(f.quote for f in raw.factors)]
    foreign = find_foreign_urls(resp_texts, source)
    summary = raw.summary.strip()
    actions = [a.strip() for a in raw.actions if a and a.strip()]
    if foreign:
        warnings.append(f"foreign_url_removed({len(foreign)})")
        needs_review = True
        summary = _scrub_urls(summary, source)
        actions = [_scrub_urls(a, source) for a in actions]
        for f in factors_out:
            f.description = _scrub_urls(f.description, source)

    # --- prompt injection во входном тексте ---
    inj = detect_injection(f"{article_title}\n{article_text}", cfg.injection_patterns)
    if inj:
        warnings.append("prompt_injection_suspected")
        if cfg.injection_marks_needs_review and raw.impact != "none":
            needs_review = True

    opinion = AiOpinionOut(impact=raw.impact, impact_strength=raw.impact_strength, summary=summary,
                           factors=factors_out, actions=actions, confidence=confidence)
    validation = ValidationOut(schema_ok=schema_ok, quotes_verified_ratio=ratio,
                               needs_review=needs_review, warnings=list(dict.fromkeys(warnings)))
    return ValidatedOpinion(opinion=opinion, validation=validation, injection_suspected=bool(inj))


def _scrub_urls(text: str, source: str) -> str:
    allowed = _norm_url_set(source)

    def repl(m: re.Match) -> str:
        n = _norm_url(m.group(0))
        return m.group(0) if any(n.startswith(a) or a.startswith(n) for a in allowed) else "[ссылка удалена]"
    return _URL_RE.sub(repl, text)


# ───────────────────────── Политика показа ─────────────────────────

def show_decision(v: ValidatedOpinion, cfg: ValidationSettings) -> tuple[bool, str | None]:
    """(показывать, причина отбраковки). Причина логируется."""
    if v.opinion.impact == "none" and not cfg.show_impact_none:
        return False, "impact_none"
    if v.validation.needs_review and not cfg.show_needs_review:
        return False, "needs_review_hidden"
    return True, None


def settings_validation(settings: Settings) -> ValidationSettings:
    return settings.validation
