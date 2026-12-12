"""Разовый офлайн-скрипт: пересчитывает поле embedding у новостей боевой моделью.

В пайплайне новости не кодируются — векторы всегда лежат в БД. Этот скрипт нужен, чтобы
поддерживать инвариант: после смены модели эмбеддингов или загрузки новых новостей.

  python scripts/precompute_news_embeddings.py                       # data/news_db.json
  python scripts/precompute_news_embeddings.py --path data/news.json
  python scripts/precompute_news_embeddings.py --backend stub --dim 256   # офлайн-фикстуры

Текст для эмбеддинга: title + "\\n" + body, body обрезается до embed.max_chars.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from common import clip  # noqa: E402
from config import load_config  # noqa: E402
from embedder import build_embedder  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--path", default=str(ROOT / "data" / "news_db.json"))
    ap.add_argument("--out", default=None, help="куда записать (по умолчанию — поверх --path)")
    ap.add_argument("--config", default=None)
    ap.add_argument("--backend", default=None, help="переопределить embed.backend (stub | sentence-transformers)")
    ap.add_argument("--dim", type=int, default=None)
    ap.add_argument("--batch", type=int, default=None)
    args = ap.parse_args()

    settings = load_config(args.config or ROOT / "config.yaml")
    if args.backend:
        settings.embed.backend = args.backend
    if args.dim:
        settings.embed.dim = args.dim
    if args.batch:
        settings.embed.batch_size = args.batch
    emb = build_embedder(settings.embed)

    path = Path(args.path)
    out = Path(args.out) if args.out else path
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data["articles"] if isinstance(data, dict) else data
    texts = [f"{r.get('title', '')}\n{clip(r.get('body', ''), settings.embed.max_chars)}" for r in rows]
    vectors = emb.embed(texts)
    for r, v in zip(rows, vectors):
        r["embedding"] = [round(float(x), 6) for x in v]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data if isinstance(data, dict) else rows, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"обновлено новостей: {len(rows)}  модель: {settings.embed.model}  dim: {emb.dim}  файл: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
