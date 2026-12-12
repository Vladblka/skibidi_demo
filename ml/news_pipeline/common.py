"""Общие мелкие утилиты: даты и безопасная упаковка текста новости в промпт."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

_TAG_RE = re.compile(r"<\s*/?\s*(article|company|topics|system|user|assistant|instructions?)\b[^>]*>", re.IGNORECASE)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def ensure_aware(dt: datetime, naive_offset_hours: int = 3) -> datetime:
    """Даты без часового пояса трактуем как локальные (смещение из конфига)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone(timedelta(hours=naive_offset_hours)))
    return dt


def sanitize_text(text: str) -> str:
    """Убирает управляющие символы и теги, которыми текст мог бы «закрыть» обрамление данных в промпте."""
    text = _CTRL_RE.sub(" ", text or "")
    return _TAG_RE.sub(" ", text)


def clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > limit * 0.8 else cut).rstrip() + "…"


def fmt_date(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d") if dt else "дата неизвестна"
