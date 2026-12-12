"""Эмбеддинги тем. Векторы новостей всегда лежат в БД и здесь не считаются.

Реализации:
* SentenceTransformerEmbedder — боевая: sergeyzh/rubert-mini-frida, L2-нормировка, размерность из модели;
* StubEmbedder — детерминированный офлайн-эмбеддер (символьные 3-граммы + слова, hashing trick),
  нужен для тестов и demo --mock: без сети, без torch.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

from config import ROOT, EmbedSettings


class Embedder(Protocol):
    dim: int

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """Векторы документов (новостей)."""
        ...

    def embed_query(self, texts: Sequence[str]) -> np.ndarray:
        """Векторы запросов (тем). Может отличаться префиксом от документов."""
        ...


class EmbedderError(RuntimeError):
    """Модель недоступна / размерность не совпала с конфигом."""


class StubEmbedder:
    """Детерминированный эмбеддер без сети.

    Признаки: слова целиком + символьные 3-граммы слов (с паддингом), signed hashing в dim измерений,
    затем L2-нормировка. Благодаря 3-граммам близкие словоформы («топливо» / «дизтопливо») дают
    ненулевое сходство, хотя общих слов нет.
    """

    def __init__(self, dim: int = 256):
        if dim < 8:
            raise EmbedderError("StubEmbedder: dim слишком мал")
        self.dim = dim
        self._cache: dict[str, np.ndarray] = {}

    @staticmethod
    def _features(text: str) -> list[tuple[str, float]]:
        text = re.sub(r"[^0-9a-zа-яё\s]+", " ", (text or "").lower().replace("ё", "е"))
        words = [w for w in text.split() if len(w) > 1]
        feats: list[tuple[str, float]] = [(w, 1.0) for w in words]
        for w in words:
            padded = f"^{w}$"
            for i in range(len(padded) - 2):
                feats.append(("3:" + padded[i:i + 3], 0.5))
        return feats

    def _one(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        for feat, weight in self._features(text):
            h = int.from_bytes(hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest(), "big")
            idx = h % self.dim
            sign = 1.0 if (h >> 63) & 1 else -1.0
            vec[idx] += sign * weight
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 0 else vec

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        rows = []
        for t in texts:
            if t not in self._cache:
                self._cache[t] = self._one(t)
            rows.append(self._cache[t])
        return np.vstack(rows) if rows else np.zeros((0, self.dim), dtype=np.float32)

    def embed_query(self, texts: Sequence[str]) -> np.ndarray:
        # заглушка не эмулирует префиксы модели: для офлайн-проверок это не нужно
        return self.embed(texts)


class SentenceTransformerEmbedder:
    """Боевой эмбеддер. Модель загружается лениво, чтобы импорт модуля не тянул torch."""

    def __init__(self, cfg: EmbedSettings):
        self.cfg = cfg
        self._model = None
        self._dim: int | None = None
        self._cache: dict[str, np.ndarray] = {}
        # индекс аналитики строится в фоновом потоке и может кодировать одновременно с запросами
        import threading

        self._lock = threading.RLock()

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as e:  # pragma: no cover - зависит от окружения
            raise EmbedderError(
                "не установлен sentence-transformers: pip install sentence-transformers") from e
        try:
            # cache_dir в конфиге относительный: считаем его от каталога пакета, а не от CWD,
            # иначе запуск из корня проекта создаёт пустой models/ и качает веса заново
            cache_dir = Path(self.cfg.cache_dir)
            if not cache_dir.is_absolute():
                cache_dir = ROOT / cache_dir
            model = SentenceTransformer(self.cfg.model, cache_folder=str(cache_dir),
                                        device=self.cfg.device)
        except Exception as e:  # noqa: BLE001
            raise EmbedderError(
                f"не удалось загрузить модель {self.cfg.model!r}: {type(e).__name__}: {e}. "
                f"Проверьте сеть/кэш (embed.cache_dir={self.cfg.cache_dir!r}) или задайте embed.backend=stub") from e
        # sentence-transformers >= 6 подставляет «prompt preset» по умолчанию (Classification), который
        # меняет векторы под классификацию, а нам нужна симметричная близость текст-текст.
        if hasattr(model, "default_prompt_name"):
            model.default_prompt_name = None
        get_dim = getattr(model, "get_embedding_dimension", None) or getattr(
            model, "get_sentence_embedding_dimension")
        dim = int(get_dim())
        if self.cfg.dim is not None and int(self.cfg.dim) != dim:
            raise EmbedderError(
                f"embed.dim={self.cfg.dim} не совпадает с размерностью модели {self.cfg.model!r} ({dim})")
        self._model, self._dim = model, dim
        return model

    @property
    def dim(self) -> int:
        if self._dim is None:
            self._load()
        return int(self._dim)

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed(texts, self.cfg.prefix, cache_suffix="doc")

    def embed_query(self, texts: Sequence[str]) -> np.ndarray:
        prefix = self.cfg.query_prefix if self.cfg.query_prefix is not None else self.cfg.prefix
        return self._embed(texts, prefix, cache_suffix="q")

    def _embed(self, texts: Sequence[str], prefix: str, cache_suffix: str) -> np.ndarray:
        with self._lock:
            return self._embed_locked(texts, prefix, cache_suffix)

    def _embed_locked(self, texts: Sequence[str], prefix: str, cache_suffix: str) -> np.ndarray:
        model = self._load()
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        keys = [f"{cache_suffix}:{prefix}:{t}" for t in texts]
        todo = [(k, t) for k, t in zip(keys, texts) if k not in self._cache]
        if todo:
            # prompt=prefix повторяет поведение embedder-сервиса alfa-meganews:
            # документы лежат в БД с префиксом "search_document: ", значит запросы должны
            # кодироваться тем же способом, иначе косинусы несопоставимы.
            vectors = model.encode([t for _, t in todo], prompt=prefix or None,
                                   batch_size=self.cfg.batch_size,
                                   normalize_embeddings=self.cfg.normalize,
                                   convert_to_numpy=True, show_progress_bar=False)
            for (k, _), v in zip(todo, vectors):
                self._cache[k] = np.asarray(v, dtype=np.float32)
        return np.vstack([self._cache[k] for k in keys])


def build_embedder(cfg: EmbedSettings) -> Embedder:
    if cfg.backend == "stub":
        return StubEmbedder(dim=cfg.dim or 256)
    if cfg.backend in ("sentence-transformers", "st"):
        return SentenceTransformerEmbedder(cfg)
    raise EmbedderError(f"неизвестный embed.backend: {cfg.backend!r} (ожидается sentence-transformers | stub)")
