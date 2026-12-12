"""RAG по PDF-аналитике Альфа-Банка (data/analytics).

Источник текста — только текстовый слой PDF, который читает pypdf:
1. извлекаем текстовый слой каждой страницы; страницы без слоя пропускаем с предупреждением;
2. чистим вёрстку (футеры, юридические дисклеймеры), режем на смысловые фрагменты,
   считаем эмбеддинги моделью сервиса и кладём индекс в том (по умолчанию /models/analytics),
   чтобы не пересобирать его при каждом рестарте.

Поиск — косинус между эмбеддингом запроса и фрагментами. Индекс необязателен: если PDF нет
или у них нет текстового слоя, сервис работает без аналитики банка и честно об этом
сообщает в источниках (analytics.status="empty", chunks=0).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

log = logging.getLogger("ml_service.analytics")

# Версия схемы индекса входит в ключ кэша: меняем её, чтобы старый несовместимый индекс
# (например, собранный по другому источнику текста) не подхватился после обновления.
INDEX_VERSION = 5
DEFAULT_CHUNK_CHARS = 900
DEFAULT_OVERLAP = 120
MIN_PAGE_CHARS = 80          # меньше — считаем, что текстового слоя на странице нет
MIN_CHUNK_LETTERS = 0.50     # доля букв в фрагменте: ниже — мусор вёрстки (таблицы, графики)


def _default_pdf_dir() -> Path:
    """Где лежит аналитика: ENV -> /app/analytics (образ) -> <репозиторий>/data/analytics."""
    env = os.getenv("ML_ANALYTICS_DIR")
    if env:
        return Path(env)
    candidates = [
        Path("/app/analytics"),
        Path(__file__).resolve().parents[3] / "data" / "analytics",
        Path.cwd() / "data" / "analytics",
    ]
    for p in candidates:
        if p.exists():
            return p
    return candidates[0]


def _default_index_dir(pdf_dir: Path) -> Path:
    """Кэш индекса: постоянный том /models, иначе рядом с PDF."""
    if Path("/models").exists() and os.access("/models", os.W_OK):
        return Path("/models/analytics")
    return pdf_dir.parent / "analytics_index"


@dataclass
class AnalyticsChunk:
    id: str
    doc: str
    page: int
    text: str


@dataclass
class AnalyticsHit:
    chunk: AnalyticsChunk
    score: float


class AnalyticsIndex:
    """Лениво строится один раз, кэшируется на диске, потокобезопасен."""

    def __init__(self, pdf_dir: str | Path | None = None, embedder=None,
                 index_dir: str | Path | None = None,
                 chunk_chars: int = DEFAULT_CHUNK_CHARS,
                 overlap: int = DEFAULT_OVERLAP,
                 min_score: float | None = None):
        self.pdf_dir = Path(pdf_dir) if pdf_dir else _default_pdf_dir()
        self.index_dir = Path(index_dir or os.getenv("ML_ANALYTICS_INDEX")
                              or _default_index_dir(self.pdf_dir))
        self.chunk_chars = int(os.getenv("ML_ANALYTICS_CHUNK_CHARS", chunk_chars))
        self.overlap = int(os.getenv("ML_ANALYTICS_OVERLAP", overlap))
        self.min_score = float(os.getenv(
            "ML_ANALYTICS_MIN_SIMILARITY", min_score if min_score is not None else 0.30))
        self.embedder = embedder
        self._lock = threading.RLock()
        self._chunks: list[AnalyticsChunk] = []
        self._matrix: np.ndarray | None = None
        self.status = "new"          # new | building | ready | empty | failed
        self.error: str | None = None
        self.built_at: float | None = None
        self.skipped: list[str] = []
        self.dropped_chunks = 0

    # ───────────────────────── публичное ─────────────────────────

    @property
    def ready(self) -> bool:
        return self.status in ("ready", "empty")

    @property
    def size(self) -> int:
        return len(self._chunks)

    def ensure_ready(self, force: bool = False) -> None:
        """Строит индекс, если он ещё не построен. Ошибки не роняют сервис."""
        with self._lock:
            if self.ready and not force:
                return
            self.status = "building"
            try:
                self._load_or_build(force=force)
            except Exception as exc:  # noqa: BLE001 — RAG не должен ронять /ask
                self.status, self.error = "failed", f"{type(exc).__name__}: {exc}"[:300]
                log.exception("analytics: не удалось построить индекс: %s", exc)

    def search(self, query: str, k: int = 4, min_score: float | None = None) -> list[AnalyticsHit]:
        if not query or self._matrix is None or not self._chunks:
            return []
        threshold = self.min_score if min_score is None else float(min_score)
        q = np.asarray(self.embedder.embed_query([query]), dtype=np.float32)[0]
        if q.shape[0] != self._matrix.shape[1]:
            log.warning("analytics: размерность запроса %s != индекса %s", q.shape, self._matrix.shape)
            return []
        scores = self._matrix @ q
        order = np.argsort(-scores)[: max(1, k)]
        hits = [AnalyticsHit(self._chunks[int(i)], round(float(scores[i]), 4))
                for i in order if float(scores[i]) >= threshold]
        if hits:
            log.info("analytics: query=%r hits=%s", query[:80],
                     [(h.chunk.doc[:28], h.chunk.page, h.score) for h in hits])
        else:
            log.info("analytics: query=%r — ничего выше порога %.2f (top=%.3f)", query[:80], threshold,
                     float(scores[order[0]]) if len(order) else 0.0)
        return hits

    def describe(self) -> dict:
        return {
            "status": self.status,
            "documents": sorted({c.doc for c in self._chunks}),
            "chunks": len(self._chunks),
            "dropped_chunks": self.dropped_chunks,
            "min_similarity": self.min_score,
            "index_dir": str(self.index_dir),
            "error": self.error,
            "skipped": self.skipped,
        }

    # ───────────────────────── построение ─────────────────────────

    def _load_or_build(self, force: bool = False) -> None:
        pdfs = sorted(self.pdf_dir.glob("*.pdf")) if self.pdf_dir.exists() else []
        if not pdfs:
            self.status = "empty"
            self.error = f"PDF не найдены: {self.pdf_dir}"
            log.warning("analytics: %s", self.error)
            return

        manifest_key = self._manifest_key(pdfs)
        meta_path = self.index_dir / "index.json"
        vec_path = self.index_dir / "vectors.npy"

        if not force and meta_path.exists() and vec_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if meta.get("key") == manifest_key:
                    self._chunks = [AnalyticsChunk(**c) for c in meta["chunks"]]
                    self._matrix = np.load(vec_path).astype(np.float32)
                    self.built_at = float(meta.get("built_at") or 0)
                    self.skipped = list(meta.get("skipped") or [])
                    self.dropped_chunks = int(meta.get("dropped_chunks") or 0)
                    self.status = "ready" if self._chunks else "empty"
                    log.info("analytics: индекс из кэша — %d фрагментов, %d документов",
                             len(self._chunks), len({c.doc for c in self._chunks}))
                    return
                log.info("analytics: кэш устарел (изменились PDF или модель) — пересобираю")
            except Exception as exc:  # noqa: BLE001
                log.warning("analytics: кэш не читается (%s) — пересобираю", exc)

        t0 = time.perf_counter()
        chunks: list[AnalyticsChunk] = []
        skipped: list[str] = []
        for pdf in pdfs:
            try:
                pages = self._pages(pdf)
            except Exception as exc:  # noqa: BLE001
                log.warning("analytics: %s не разобран: %s", pdf.name, exc)
                skipped.append(f"{pdf.name}: {exc}"[:160])
                continue
            doc = _doc_title(pdf.stem)
            before = len(chunks)
            for page_no, text in pages:
                for idx, part in enumerate(_split_chunks(_clean(text), self.chunk_chars, self.overlap)):
                    chunks.append(AnalyticsChunk(
                        id=f"{pdf.stem}#p{page_no}#c{idx + 1}",
                        doc=doc, page=page_no, text=part))
            if len(chunks) == before:
                skipped.append(f"{pdf.name}: текстового слоя нет")

        # фильтр мусора вёрстки (таблицы/графики, потерявшие текст) и точных дублей
        kept: list[AnalyticsChunk] = []
        seen: set[str] = set()
        dropped = 0
        for c in chunks:
            if not _is_meaningful(c.text) or _is_boilerplate(c.text):
                dropped += 1
                continue
            key = hashlib.sha1(_WS_RE.sub(" ", c.text.lower()).encode("utf-8")).hexdigest()
            if key in seen:
                dropped += 1
                continue
            seen.add(key)
            kept.append(c)
        chunks = kept
        if dropped:
            log.info("analytics: отброшено мусора вёрстки/дублей: %d, осталось %d", dropped, len(chunks))
        self.dropped_chunks = dropped

        if not chunks:
            self.status, self.skipped = "empty", skipped
            self.error = "в PDF нет текстового слоя — извлекать нечего"
            log.warning("analytics: %s", self.error)
            return

        log.info("analytics: фрагментов %d из %d PDF, считаю эмбеддинги…", len(chunks), len(pdfs))
        vectors = self._embed([c.text for c in chunks])
        self._chunks, self._matrix = chunks, vectors
        self.skipped, self.status = skipped, "ready"
        self.built_at = time.time()
        self._save(manifest_key, skipped)
        log.info("analytics: индекс готов за %.0f с — %d фрагментов, %d документов",
                 time.perf_counter() - t0, len(chunks), len({c.doc for c in chunks}))

    def _manifest_key(self, pdfs: Iterable[Path]) -> str:
        rows = []
        for p in pdfs:
            st = p.stat()
            rows.append(f"{p.name}:{st.st_size}:{int(st.st_mtime)}")
        model = getattr(getattr(self.embedder, "cfg", None), "model", "unknown")
        raw = "|".join([str(INDEX_VERSION), str(model), str(self.chunk_chars), str(self.overlap), *rows])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    # --- кэш индекса на диске ---

    def _save(self, key: str, skipped: list[str]) -> None:
        try:
            self.index_dir.mkdir(parents=True, exist_ok=True)
            np.save(self.index_dir / "vectors.npy", self._matrix)
            meta = {
                "key": key, "version": INDEX_VERSION, "built_at": self.built_at,
                "chunk_chars": self.chunk_chars, "overlap": self.overlap,
                "dropped_chunks": self.dropped_chunks,
                "skipped": skipped,
                "chunks": [c.__dict__ for c in self._chunks],
            }
            (self.index_dir / "index.json").write_text(
                json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            log.info("analytics: индекс сохранён в %s", self.index_dir)
        except Exception as exc:  # noqa: BLE001
            log.warning("analytics: не удалось сохранить индекс (%s) — работаю из памяти", exc)

    def _embed(self, texts: list[str]) -> np.ndarray:
        parts: list[np.ndarray] = []
        batch = max(1, int(getattr(getattr(self.embedder, "cfg", None), "batch_size", 32) or 32))
        for i in range(0, len(texts), batch):
            parts.append(np.asarray(self.embedder.embed(texts[i:i + batch]), dtype=np.float32))
            if (i // batch) % 4 == 0:
                log.info("analytics: эмбеддинги %d/%d", min(i + batch, len(texts)), len(texts))
        return np.vstack(parts)

    # ───────────────────────── извлечение ─────────────────────────

    def _pages(self, pdf: Path) -> list[tuple[int, str]]:
        """Страницы с текстовым слоем. Страницы без текста пропускаем, документ не роняем."""
        try:
            from pypdf import PdfReader
        except ImportError:
            log.warning("analytics: pypdf не установлен — текстовый слой PDF недоступен")
            return []
        try:
            reader = PdfReader(str(pdf))
        except Exception as exc:  # noqa: BLE001
            log.warning("analytics: pypdf не смог открыть %s: %s", pdf.name, exc)
            return []

        pages: list[tuple[int, str]] = []
        blank: list[int] = []
        for number, page in enumerate(reader.pages, 1):
            try:
                text = page.extract_text() or ""
            except Exception as exc:  # noqa: BLE001
                log.warning("analytics: %s стр.%d не читается: %s", pdf.name, number, exc)
                continue
            if len(text.strip()) < MIN_PAGE_CHARS:
                blank.append(number)
                continue
            pages.append((number, text))
        if blank:
            shown = ", ".join(str(n) for n in blank[:10]) + ("…" if len(blank) > 10 else "")
            log.warning("analytics: %s — нет текста на %d стр. из %d (стр. %s), пропускаю",
                        pdf.name, len(blank), len(blank) + len(pages), shown)
        return pages


# ───────────────────────── текст ─────────────────────────

_HYPHEN_RE = re.compile(r"(?<=\w)-\s*\n\s*(?=\w)")
_WS_RE = re.compile(r"[ \t\u00a0]+")
_PAGE_NO_RE = re.compile(r"^\s*(?:стр\.?\s*)?\d{1,3}\s*$", re.IGNORECASE)


def _doc_title(stem: str) -> str:
    return re.sub(r"[_\s]+", " ", stem).strip()


def _clean(text: str) -> str:
    text = text.replace("\r", "\n")
    text = _HYPHEN_RE.sub("", text)
    lines = []
    for line in text.split("\n"):
        line = _WS_RE.sub(" ", line).strip()
        if not line or _PAGE_NO_RE.match(line):
            continue
        lines.append(line)
    out: list[str] = []
    for line in lines:
        if out and len(out[-1]) < 60 and not out[-1].endswith((".", ":", ";", "!", "?")) \
                and line[:1].islower():
            out[-1] = out[-1] + " " + line
        else:
            out.append(line)
    return _strip_footer("\n".join(out))


_FOOTER_LINE_RE = re.compile(
    r"(?i)^\s*(контакты\s*(?:и|/)\s*)?дисклеймер\b|"
    r"©\s*альфа[-\s]?банк|все права защищены|генеральная лицензия")
_FOOTER_INLINE_RE = re.compile(
    r"(?i)(контакты\s*(?:и|/)\s*дисклеймер|©\s*альфа[-\s]?банк|все права защищены)")


def _strip_footer(text: str) -> str:
    """Отрезает юридический футер страницы: он не аналитика, но попадал в чанки и в RAG."""
    lines = text.split("\n")
    for idx, line in enumerate(lines):
        if _FOOTER_LINE_RE.search(line):
            return "\n".join(lines[:idx]).strip()
    m = _FOOTER_INLINE_RE.search(text)
    if m and m.start() > 0:
        return text[:m.start()].strip()
    return text.strip()


_SENT_RE = re.compile(r"(?<=[.!?])\s+")
_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+")

_BOILERPLATE_MARKERS = (
    "дисклеймер", "все права защищены", "генеральная лицензия",
    "исключительной собственностью", "несанкционированное копирование",
    "не предназначен для распространения", "не делают заявлений и не дают заверений",
    "индивидуальной инвестиционной рекомендацией", "информационных целей",
    "распространяется исключительно", "ценные бумаги с номиналом", "маркет-мейкерами",
)


def _is_boilerplate(text: str) -> bool:
    """Юридическая оговорка, а не аналитика: в RAG она только вытесняет полезные фрагменты."""
    low = text.lower()
    hits = sum(1 for m in _BOILERPLATE_MARKERS if m in low)
    if hits >= 2:
        return True
    if low.lstrip().startswith(("дисклеймер", "контакты и дисклеймер", "контакты/дисклеймер")):
        return True
    return False


def _is_meaningful(text: str) -> bool:
    """Отсеивает мусор вёрстки: обрывки таблиц/графиков и слишком короткие фрагменты.

    Признаки: мало символов, низкая доля букв (цифры, проценты, подписи осей),
    мало слов. Это эвристика по вёрстке, а не по происхождению текста.
    """
    if len(text) < 80:
        return False
    letters = sum(1 for ch in text if ch.isalpha())
    if letters / len(text) < MIN_CHUNK_LETTERS:
        return False
    if len(_WORD_RE.findall(text)) < 12:
        return False
    return True


def _split_chunks(text: str, size: int, overlap: int) -> list[str]:
    """Режем на абзацы/предложения примерно по size символов с перекрытием."""
    text = text.strip()
    if not text:
        return []
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(paragraphs) <= 1:
        paragraphs = text.split("\n")
    units: list[str] = []
    for p in paragraphs:
        if len(p) <= size:
            units.append(p)
            continue
        sentences = _SENT_RE.split(p)
        buf = ""
        for s in sentences:
            if len(buf) + len(s) + 1 <= size:
                buf = f"{buf} {s}".strip()
            else:
                if buf:
                    units.append(buf)
                buf = s
        if buf:
            units.append(buf)

    chunks: list[str] = []
    cur = ""
    for unit in units:
        if not cur:
            cur = unit
        elif len(cur) + len(unit) + 1 <= size:
            cur = f"{cur}\n{unit}"
        else:
            chunks.append(cur.strip())
            tail = cur[-overlap:] if overlap > 0 else ""
            cur = (tail + "\n" + unit).strip() if tail else unit
    if cur.strip():
        chunks.append(cur.strip())
    return [c for c in chunks if len(c) >= 60]


def build_index(embedder, pdf_dir: str | Path | None = None,
                index_dir: str | Path | None = None, force: bool = False) -> AnalyticsIndex:
    idx = AnalyticsIndex(pdf_dir=pdf_dir, embedder=embedder, index_dir=index_dir)
    idx.ensure_ready(force=force)
    return idx
