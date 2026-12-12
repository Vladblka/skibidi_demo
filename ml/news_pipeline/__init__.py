"""Пакет новостного пайплайна.

Модули внутри используют «плоские» импорты (`from config import ...`, `from schemas import ...`),
поэтому каталог пакета добавляется в `sys.path`. Так работают оба сценария:

* запуск скриптом:            python news_pipeline/demo.py --mock
* импорт из внешнего сервиса: from news_pipeline.pipeline import Pipeline
"""
from __future__ import annotations

import sys
from pathlib import Path

_PKG_DIR = str(Path(__file__).resolve().parent)
if _PKG_DIR not in sys.path:
    sys.path.insert(0, _PKG_DIR)
