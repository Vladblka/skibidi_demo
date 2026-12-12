"""Dev: калибровка порога min_similarity на боевой модели. Не часть пайплайна."""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import load_config  # noqa: E402
from mock_llm import TOPICS_REPLY  # noqa: E402

cfg = load_config(ROOT / "config.yaml")
cfg.embed.cache_dir = "models/"
cfg.embed.device = "cpu"

from embedder import SentenceTransformerEmbedder  # noqa: E402

emb = SentenceTransformerEmbedder(cfg.embed)
news = json.loads((ROOT / "data" / "news_db.json").read_text(encoding="utf-8"))["articles"]
texts = [n["title"] + "\n" + n["body"] for n in news]
topics = [t["text"] for t in TOPICS_REPLY["topics"]]
T = emb.embed(topics)
N = emb.embed(texts)
S = T @ N.T

print("dim:", emb.dim)
header = " " * 46 + " ".join(f"n{n['id']}" for n in news)
print(header)
for t, row in zip(topics, S):
    print(f"{t[:44]:<46} " + " ".join(f"{v:.3f}" for v in row))
print("\nmax по темам:", np.round(S.max(axis=1), 3))
print("лучшая тема по новости:")
for j, n in enumerate(news):
    i = int(np.argmax(S[:, j]))
    print(f"  n{n['id']}  {S[i, j]:.3f}  {topics[i]}")
