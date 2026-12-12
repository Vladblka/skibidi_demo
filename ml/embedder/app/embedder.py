"""Загрузка sentence-transformers и кодирование текстов."""
from __future__ import annotations

import os
import threading

from sentence_transformers import SentenceTransformer


class Embedder:
    """Одна модель на процесс, ленивая загрузка при старте приложения."""

    def __init__(self) -> None:
        self.model_name = os.getenv(
            "EMBEDDER_MODEL", "sergeyzh/rubert-mini-frida"
        )
        self.dim = int(os.getenv("EMBEDDER_DIM", "312"))
        self._model: SentenceTransformer | None = None
        self._load_lock = threading.Lock()
        self._encode_lock = threading.Lock()
        self.ready = False

    def load(self) -> None:
        with self._load_lock:
            if self._model is not None:
                return
            self._model = SentenceTransformer(self.model_name, device="cpu")
            self.ready = True

    def encode(self, texts: list[str], prefix: str) -> list[list[float]]:
        if self._model is None:
            raise RuntimeError("embedding model is not loaded")

        # encode() у SentenceTransformer не гарантирует потокобезопасность
        # при одновременных вызовах, поэтому сериализуем инференс.
        with self._encode_lock:
            vectors = self._model.encode(
                texts,
                prompt=prefix,
                normalize_embeddings=True,
                batch_size=32,
                show_progress_bar=False,
            )
        return vectors.tolist()
