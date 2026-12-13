"""Версия анализа для B3: профиль + окно + пороги + версия пайплайна.

Ключ меняется, когда меняется что-то, что может изменить решение реранкера:
профиль компании/роль, размер окна, select, пороги, версия промптов/модели.
B3 пересматривает только deferred со старым ключом.
"""
from __future__ import annotations

import hashlib
import json
import os

from apps.clients.context import build_client_context


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def build_analysis_key(
    user,
    company,
    *,
    window: int | None = None,
    select: int | None = None,
    min_similarity: float | None = None,
    min_score: int | None = None,
    top_k: int | None = None,
    version: str | None = None,
) -> str:
    """Стабильный короткий хеш контекста, по которому считался Insight."""
    profile = build_client_context(company, getattr(user, "role", None))
    payload = {
        "version": version or os.getenv("ANALYSIS_VERSION", "1"),
        "profile": profile,
        "window": int(window if window is not None else _env_int("ANALYZER_WINDOW", 1000)),
        "select": int(select if select is not None else _env_int("ANALYZER_SELECT", 50)),
        "min_similarity": float(
            min_similarity if min_similarity is not None
            else _env_float("SELECT_MIN_SIMILARITY", 0.0)
        ),
        "min_score": int(min_score if min_score is not None else _env_int("ANALYZER_MIN_SCORE", 5)),
        "top_k": int(top_k if top_k is not None else _env_int("ANALYZER_TOP_K", 5)),
        "min_relevance": _env_float("ML_MIN_RELEVANCE", 0.45),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]
