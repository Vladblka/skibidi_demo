"""Сборка demo-файла событий для ML-сервиса (когда Postgres не поднят).

Берёт news_pipeline/data/news_db.json и считает векторы тем же способом, что и
alfa-meganews в process_raw_items.py: текст = title + "\\n\\n" + body, префикс
"search_document: ", норма L2. Так локальный фолбэк воспроизводит их таблицу events.

  python ml_service/scripts/build_demo_events.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from news_pipeline.config import load_config  # noqa: E402
from news_pipeline.embedder import SentenceTransformerEmbedder  # noqa: E402

DOC_PREFIX = "search_document: "


def main() -> int:
    cfg = load_config(ROOT / "ml_service" / "config.yaml")
    emb = SentenceTransformerEmbedder(cfg.embed)
    src = json.loads((ROOT / "news_pipeline" / "data" / "news_db.json").read_text(encoding="utf-8"))
    articles = src["articles"] if isinstance(src, dict) else src
    texts = [f"{a['title']}\n\n{a.get('body', '')}" for a in articles]
    vectors = emb._embed(texts, cfg.embed.prefix or DOC_PREFIX, cache_suffix="doc")

    events = []
    for art, vec in zip(articles, vectors):
        meta = art.get("raw_meta") or {}
        events.append({
            "id": str(art["id"]),
            "title": art["title"],
            "summary": (art.get("body") or "")[:600],
            "url": meta.get("guid") or "",
            "published_at": art.get("published_at"),
            "topics": [],
            "embedding": [round(float(x), 6) for x in vec],
        })

    out = ROOT / "ml_service" / "data" / "events_demo.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": cfg.embed.model, "dim": emb.dim,
                               "prefix": cfg.embed.prefix, "events": events},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"событий: {len(events)}  dim: {emb.dim}  префикс: {cfg.embed.prefix!r}  файл: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
