"""Конфигурация парсера: переменные окружения + каталог источников."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .models import Source

DEFAULT_SOURCES_PATH = Path(__file__).resolve().parents[2] / "config" / "sources.toml"


@dataclass(frozen=True, slots=True)
class Settings:
    backend_url: str
    service_token: str
    state_path: Path
    sources_path: Path
    batch_size: int = 50
    timeout: float = 20.0
    interval_seconds: int = 900
    fulltext: bool = True
    fulltext_min_chars: int = 600
    fulltext_workers: int = 8


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_settings() -> Settings:
    env = os.environ
    return Settings(
        backend_url=env.get("BACKEND_URL", "http://backend:8000").rstrip("/"),
        service_token=env.get("ML_SERVICE_TOKEN", ""),
        state_path=Path(env.get("PARSER_STATE_PATH", "state.db")),
        sources_path=Path(env.get("PARSER_SOURCES", str(DEFAULT_SOURCES_PATH))),
        batch_size=int(env.get("PARSER_BATCH_SIZE", "50")),
        timeout=float(env.get("PARSER_TIMEOUT", "20")),
        interval_seconds=int(env.get("PARSER_INTERVAL_SECONDS", "900")),
        fulltext=_env_bool("PARSER_FULLTEXT", True),
        fulltext_min_chars=int(env.get("PARSER_FULLTEXT_MIN_CHARS", "600")),
        fulltext_workers=int(env.get("PARSER_FULLTEXT_WORKERS", "8")),
    )


def load_sources(path: Path) -> list[Source]:
    """Читает TOML и возвращает только включённые источники."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("sources", [])

    sources: list[Source] = []
    seen: set[str] = set()
    for row in rows:
        slug = str(row.get("slug", "")).strip()
        url = str(row.get("url", "")).strip()
        if not slug or not url:
            raise ValueError(f"{path}: у источника нужны поля slug и url: {row!r}")
        if slug in seen:
            raise ValueError(f"{path}: повторяющийся slug {slug!r}")
        seen.add(slug)
        sources.append(
            Source(
                slug=slug,
                name=str(row.get("name", slug)),
                url=url,
                enabled=bool(row.get("enabled", True)),
            )
        )

    return [source for source in sources if source.enabled]
