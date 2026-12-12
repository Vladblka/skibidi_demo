"""Калибровка префиксов и порога под векторы alfa-meganews.

Их документы лежат в БД с префиксом `search_document: ` (см. process_raw_items.py).
Проверяем, каким префиксом кодировать наши темы, чтобы косинусы остались сопоставимыми,
и какой порог min_similarity ставить.

  python scripts/calibrate_alfa_prefix.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import load_config  # noqa: E402
from embedder import SentenceTransformerEmbedder  # noqa: E402
from mock_llm import TOPICS_REPLY  # noqa: E402

DOC_PREFIX = "search_document: "
VARIANTS = {
    "без префикса (как у нас сейчас)": (None, None),
    "query=search_query:": ("search_query: ", DOC_PREFIX),
    "query=search_document: (симметрично)": (DOC_PREFIX, DOC_PREFIX),
    "query=paraphrase: (дефолт их сервиса)": ("paraphrase: ", DOC_PREFIX),
}

cfg = load_config(ROOT / "config.yaml")
cfg.embed.cache_dir = "models/"
emb = SentenceTransformerEmbedder(cfg.embed)

news = json.loads((ROOT / "data" / "news_db.json").read_text(encoding="utf-8"))["articles"]
texts = [f"{n['title']}\n\n{n['body']}" for n in news]
topics = [t["text"] for t in TOPICS_REPLY["topics"]]
expected = ["1650", "1651", "1652", "1653", "1654", "1655"]      # релевантные, 1656 — спорт

print(f"модель: {cfg.embed.model}, dim={emb.dim}, новостей: {len(news)}\n")
for name, (q_prefix, d_prefix) in VARIANTS.items():
    D = emb._embed(texts, d_prefix or "", cache_suffix="doc")
    Q = emb._embed(topics, q_prefix or "", cache_suffix="q")
    S = Q @ D.T
    rel = [max(S[:, j]) for j, n in enumerate(news) if str(n["id"]) in expected]
    sport = [max(S[:, j]) for j, n in enumerate(news) if str(n["id"]) not in expected]
    best = S.max(axis=1)
    print(f"{name}")
    print(f"  релевантные: min {min(rel):.3f}  median {np.median(rel):.3f}  max {max(rel):.3f}")
    print(f"  нерелевантные (спорт): max {max(sport):.3f}")
    print(f"  лучший косинус по темам: {np.round(np.sort(best)[::-1][:4], 3)}")
    gap = min(rel) - max(sport)
    print(f"  зазор между классами: {gap:+.3f}\n")
