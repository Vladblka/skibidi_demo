"""Генерирует TS-снимок справочника компании для формы регистрации.

Зачем: форма не должна зависеть от сети. Пока GET /api/auth/reference грузится
(или если он недоступен), селекты строятся из вшитого снимка; ответ API его
уточняет — источник правды остаётся за бэкендом.

Запуск (из корня репозитория):

    docker compose exec -T backend python scripts/gen_reference_ts.py
    docker compose cp backend:/tmp/reference-fallback.ts \
        frontend/app/src/app/shared/auth/reference-fallback.ts

После правки backend/apps/clients/reference.py файл нужно перегенерировать,
иначе форма покажет устаревшие подписи (значения всё равно проверит бэкенд).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.clients.reference import reference_payload  # noqa: E402

DEFAULT_TARGET = "/tmp/reference-fallback.ts"

HEADER = """/**
 * Снимок справочника компании для формы регистрации.
 *
 * Зачем: форма не должна зависеть от сети. Пока GET /api/auth/reference грузится
 * (или если он недоступен), селекты строятся из этого снимка. Ответ API, когда
 * придёт, заменяет его — источник правды остаётся за бэкендом.
 *
 * Файл сгенерирован из backend/apps/clients/reference.py.
 * Перегенерация после правки справочника — backend/scripts/gen_reference_ts.py.
 */
import type { ReferenceData } from './auth-service';

export const REFERENCE_FALLBACK: ReferenceData = {
"""

SIMPLE_LISTS = (
    "industries", "regions", "org_types", "workers_bands", "age_bands",
    "products", "countries", "cl_types", "roles",
)


def _item_rows(items: list[dict]) -> str:
    return ",\n".join(
        "    { value: %s, label: %s }"
        % (json.dumps(i["value"], ensure_ascii=False), json.dumps(i["label"], ensure_ascii=False))
        for i in items
    )


def _list_block(key: str, items: list[dict]) -> str:
    return f"  {key}: [\n{_item_rows(items)},\n  ],"


def render() -> str:
    payload = reference_payload()
    body = "\n".join(_list_block(key, payload[key]) for key in SIMPLE_LISTS)
    focus = ",\n".join(
        "    %s: [%s]" % (json.dumps(k), ", ".join(json.dumps(x, ensure_ascii=False) for x in v))
        for k, v in payload["role_focus"].items()
    )
    return HEADER + body + "\n  role_focus: {\n%s,\n  },\n};\n" % focus


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(DEFAULT_TARGET)
    text = render()
    target.write_text(text, encoding="utf-8")
    print(f"написано: {target} ({len(text)} символов)")
    if target == Path(DEFAULT_TARGET):
        print("скопировать в проект: docker compose cp "
              "backend:/tmp/reference-fallback.ts "
              "frontend/app/src/app/shared/auth/reference-fallback.ts")


if __name__ == "__main__":
    main()
