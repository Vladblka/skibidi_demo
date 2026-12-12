"""Предсборка RAG-индекса аналитики банка: текстовый слой PDF → фрагменты → эмбеддинги.

Запуск в контейнере:
    docker compose exec ml python -m ml_service.scripts.build_analytics_index --force

Без --force индекс пересоберётся только если изменились PDF, модель эмбеддингов
или версия схемы индекса. Если у PDF нет текстового слоя, скрипт завершится с кодом 1
и покажет analytics.status="empty", chunks=0 — это валидное состояние RAG без фрагментов.
"""
from __future__ import annotations

import argparse
import json
import sys

from news_pipeline.config import load_config
from news_pipeline.embedder import build_embedder

from ml_service.app.analytics import AnalyticsIndex


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf-dir", default=None, help="каталог с PDF (по умолчанию ML_ANALYTICS_DIR)")
    parser.add_argument("--index-dir", default=None, help="куда сохранить индекс")
    parser.add_argument("--force", action="store_true", help="пересобрать даже при готовом кэше")
    parser.add_argument("--config", default=None, help="путь к config.yaml ML-сервиса")
    args = parser.parse_args()

    settings = load_config(args.config)
    embedder = build_embedder(settings.embed)
    index = AnalyticsIndex(pdf_dir=args.pdf_dir, embedder=embedder, index_dir=args.index_dir)
    index.ensure_ready(force=args.force)
    print(json.dumps(index.describe(), ensure_ascii=False, indent=2))
    return 0 if index.ready else 1


if __name__ == "__main__":
    sys.exit(main())
