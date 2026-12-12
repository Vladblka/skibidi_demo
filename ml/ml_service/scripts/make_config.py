"""Генерирует ml_service/config.yaml из боевого конфига пайплайна + правки под alfa-meganews."""
from pathlib import Path

import yaml

root = Path(__file__).resolve().parents[2]
base = yaml.safe_load((root / "news_pipeline" / "config.yaml").read_text(encoding="utf-8"))

base["embed"]["dim"] = 312
base["embed"]["prefix"] = "search_document: "      # как в process_raw_items.py alfa-meganews
base["embed"]["query_prefix"] = "search_query: "   # калибровка: зазор классов 0.18 против 0.07
base["retrieval"]["min_similarity"] = 0.15         # recall-пол; решение принимает реранкер (5/11)
base["retrieval"]["per_topic_k"] = 8
base["retrieval"]["max_candidates"] = 40
base["log_level"] = "INFO"

out = root / "ml_service" / "config.yaml"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(
    "# Конфиг ML-сервиса: базовый пайплайн + префиксы и порог под векторы alfa-meganews.\n"
    "# Сгенерирован scripts/make_config.py — правьте здесь, если нужны отличия от news_pipeline.\n"
    + yaml.safe_dump(base, allow_unicode=True, sort_keys=False),
    encoding="utf-8",
)
print("написан", out)
