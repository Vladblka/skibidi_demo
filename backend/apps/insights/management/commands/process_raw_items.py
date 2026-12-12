"""Фоновый воркер: RawItem → Event с эмбеддингами, дедупликацией и классификацией.

В обработку берутся только «свежие» RawItem: пришедшие в очередь не раньше
WORKER_MAX_AGE_HOURS часов назад (по умолчанию 6). Всё, что старше, помечается
status=rejected и в ML не уходит — иначе после простоя воркера в очередь попадал
бы весь накопленный хвост устаревших новостей.

Шаги:
  1. эмбеддинги двух видов: paraphrase (дедуп) и search_document (подбор статей пользователю);
  2. дедупликация по косинусу в окне DEDUP_WINDOW_HOURS;
  3. классификация через ML /classify: темы, отрасли, регионы, тип события, значимость.
Классификация не блокирует создание события: если ML недоступен, событие остаётся
с пустыми темами, а RawItem не возвращается в очередь (эмбеддинги уже посчитаны).
"""
from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from pgvector.django import CosineDistance

from apps.audit.pricing import usage_cost
from apps.insights.models import LLMUsageLog
from apps.ml_gateway import client as ml_gateway
from apps.ml_gateway import embedder
from apps.news.models import Event, RawItem

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 8000
MAX_SUMMARY_CHARS = 2000
DEDUP_WINDOW_HOURS = int(os.getenv("DEDUP_WINDOW_HOURS", "72"))
DEDUP_THRESHOLD = float(os.getenv("DEDUP_THRESHOLD", "0.88"))
DEDUP_MODE = os.getenv("DEDUP_MODE", "merge").lower()
DEDUP_CROSS_SOURCE_ONLY = os.getenv(
    "DEDUP_CROSS_SOURCE_ONLY", "1"
).lower() in {"1", "true", "yes", "on"}
CLASSIFY_ENABLED = os.getenv("WORKER_CLASSIFY", "1").lower() in {"1", "true", "yes", "on"}
CLASSIFY_WORKERS = int(os.getenv("WORKER_CLASSIFY_WORKERS", "4"))
# Окно свежести RawItem: обрабатываем только новости, пришедшие в очередь
# за последние N часов. <= 0 — окно отключено (брать всё, как раньше).
WORKER_MAX_AGE_HOURS = int(os.getenv("WORKER_MAX_AGE_HOURS", "6"))


@dataclass
class CycleStats:
    created: int = 0
    merged: int = 0
    shadow: int = 0
    rejected: int = 0


class Command(BaseCommand):
    help = "Обрабатывает новые RawItem: эмбеддинги → дедупликация → Event"

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true")
        parser.add_argument("--interval", type=int, default=30)
        parser.add_argument("--once", action="store_true")
        parser.add_argument(
            "--batch-size",
            type=int,
            default=20,
            help="сколько RawItem брать за один цикл",
        )

    def handle(self, *args, **opts):
        if DEDUP_MODE not in {"merge", "shadow"}:
            self.stderr.write(
                f"[process_raw_items] DEDUP_MODE must be merge or shadow, got {DEDUP_MODE!r}"
            )
            return

        self._batch_size = opts["batch_size"]

        logger.info(
            "[process_raw_items] mode=%s threshold=%.2f window=%dh max_age=%dh cross_source_only=%s",
            DEDUP_MODE,
            DEDUP_THRESHOLD,
            DEDUP_WINDOW_HOURS,
            WORKER_MAX_AGE_HOURS,
            DEDUP_CROSS_SOURCE_ONLY,
        )

        if opts["once"]:
            self._run_once()
            return

        while True:
            try:
                self._run_once()
            except Exception as exc:
                logger.exception("[process_raw_items] loop error: %s", exc)
            time.sleep(opts["interval"])

    @staticmethod
    def _freshness_cutoff():
        """Нижняя граница created_at для очереди или None, если окно отключено."""
        if WORKER_MAX_AGE_HOURS <= 0:
            return None
        return timezone.now() - timedelta(hours=WORKER_MAX_AGE_HOURS)

    def _claim_batch(self, limit: int = 20) -> list[RawItem]:
        """Атомарно забирает до `limit` новых RawItem не старше WORKER_MAX_AGE_HOURS."""
        filters: dict = {"status": "new"}
        cutoff = self._freshness_cutoff()
        if cutoff is not None:
            filters["created_at__gte"] = cutoff

        with transaction.atomic():
            batch = list(
                RawItem.objects.select_for_update(skip_locked=True)
                .filter(**filters)
                .order_by("created_at")[:limit]
            )
            for raw in batch:
                raw.status = "processing"
            if batch:
                RawItem.objects.bulk_update(batch, ["status"])
        return batch

    def _expire_stale(self) -> int:
        """Помечает `new` старше окна свежести как rejected, чтобы не копился хвост.

        Такие новости не уходят в ML: эмбеддинги/классификация для них уже не нужны.
        Вернуть их в очередь можно, если сбросить статус обратно в `new`.
        """
        cutoff = self._freshness_cutoff()
        if cutoff is None:
            return 0

        expired = (
            RawItem.objects.filter(status="new", created_at__lt=cutoff)
            .update(
                status="rejected",
                error=f"stale: пришла раньше окна {WORKER_MAX_AGE_HOURS} ч",
            )
        )
        if expired:
            logger.info(
                "[process_raw_items] expired %d stale raw item(s) older than %dh",
                expired,
                WORKER_MAX_AGE_HOURS,
            )
        return expired

    def _run_once(self) -> None:
        self._expire_stale()
        batch = self._claim_batch(self._batch_size)
        if not batch:
            return

        try:
            vectors = self._embed_batch(batch)
        except embedder.EmbedderUnavailable as exc:
            logger.error("[process_raw_items] embedder down: %s", exc)
            RawItem.objects.filter(id__in=[raw.id for raw in batch]).update(
                status="new"
            )
            return
        except embedder.EmbedderValidationError as exc:
            logger.error("[process_raw_items] embedder bad response: %s", exc)
            RawItem.objects.filter(id__in=[raw.id for raw in batch]).update(
                status="rejected", error=str(exc)[:1000]
            )
            return

        stats = CycleStats()
        records: list[tuple[RawItem, Event, str]] = []
        for raw, (dedup_vector, search_vector) in zip(batch, vectors):
            try:
                action, event = self._process_one(raw, dedup_vector, search_vector)
            except Exception as exc:
                logger.exception("[process_raw_items] raw=%s: %s", raw.id, exc)
                raw.status = "rejected"
                raw.error = str(exc)[:1000]
                raw.save(update_fields=["status", "error"])
                stats.rejected += 1
                continue

            records.append((raw, event, action))
            if action == "merged":
                stats.merged += 1
            elif action == "shadow":
                stats.shadow += 1
            else:
                stats.created += 1

        classified = self._classify_records(records) if CLASSIFY_ENABLED else 0

        logger.info(
            "[process_raw_items] created=%d merged=%d shadow=%d rejected=%d classified=%d",
            stats.created,
            stats.merged,
            stats.shadow,
            stats.rejected,
            classified,
        )

    # ───────────────────────── классификация ─────────────────────────

    def _classify_records(self, records: list[tuple[RawItem, Event, str]]) -> int:
        """ML /classify для событий без тем. Ошибка классификации не откатывает событие."""
        targets: list[tuple[RawItem, Event]] = []
        seen: set[int] = set()
        for raw, event, _action in records:
            if event.pk in seen:
                continue
            seen.add(event.pk)
            if event.topics or event.event_type:
                continue
            targets.append((raw, event))
        if not targets:
            return 0

        done = 0
        workers = max(1, min(CLASSIFY_WORKERS, len(targets)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="classify") as pool:
            futures = {
                pool.submit(ml_gateway.classify, self._classify_payload(raw, event), []): (raw, event)
                for raw, event in targets
            }
            for future in futures:
                raw, event = futures[future]
                try:
                    resp = future.result()
                except Exception as exc:  # noqa: BLE001 — классификация необязательна
                    logger.warning("[classify] raw=%s event=%s: %s", raw.id, event.pk, exc)
                    continue
                Event.objects.filter(pk=event.pk).update(
                    topics=resp.topics, industries=resp.industries, regions=resp.regions,
                    event_type=resp.event_type, importance=resp.importance,
                )
                # M2M Event.companies остаётся в модели, но больше не заполняется:
                # справочника компаний банка нет, компании задаёт сама регистрация.
                for u in resp.llm_usage:
                    LLMUsageLog.objects.create(
                        insight=None, user=None, model=u.model, stage="classify",
                        prompt_tokens=u.prompt_tokens, completion_tokens=u.completion_tokens,
                        cost_rub=usage_cost(u),
                    )
                done += 1
                logger.info("[classify] event=%s topics=%s type=%s importance=%.2f",
                            event.pk, resp.topics[:4], resp.event_type, resp.importance)
        return done

    @staticmethod
    def _classify_payload(raw: RawItem, event: Event) -> dict:
        return {
            "id": event.pk,
            "title": raw.title,
            "body": (raw.body or "")[:4000],
            "summary": event.summary[:1000],
            "source": raw.source.name if raw.source_id else "",
            "url": raw.url,
            "published_at": (raw.published_at or event.created_at).isoformat(),
        }

    def _embed_batch(self, batch: list[RawItem]) -> list[tuple[list[float], list[float]]]:
        texts = [self._text(raw) for raw in batch]
        dedup_vectors = embedder.embed(texts, prefix="paraphrase: ")
        search_vectors = embedder.embed(texts, prefix="search_document: ")
        return list(zip(dedup_vectors, search_vectors))

    @staticmethod
    def _text(raw: RawItem) -> str:
        return f"{raw.title}\n\n{raw.body}".strip()[:MAX_TEXT_CHARS]

    def _process_one(
        self,
        raw: RawItem,
        dedup_vector: list[float],
        search_vector: list[float],
    ) -> tuple[str, Event]:
        """Возвращает (created|merged|shadow, событие)."""
        window_start = timezone.now() - timedelta(hours=DEDUP_WINDOW_HOURS)
        candidates = Event.objects.filter(
            created_at__gte=window_start,
            embedding_dedup__isnull=False,
        )
        if DEDUP_CROSS_SOURCE_ONLY:
            # Склеиваем только материалы из разных источников.
            # Так не объединяются, например, разные статистические ряды ЦБ
            # или разные указы с почти одинаковыми формулировками.
            has_other_source = Event.raw_items.through.objects.filter(
                event_id=OuterRef("pk")
            ).exclude(rawitem__source_id=raw.source_id)
            candidates = candidates.filter(Exists(has_other_source))

        candidate = (
            candidates
            .annotate(distance=CosineDistance("embedding_dedup", dedup_vector))
            .order_by("distance")
            .first()
        )

        similarity = 1.0 - float(candidate.distance) if candidate else 0.0
        if candidate:
            logger.info(
                "[dedup] raw=%s best_event=%s similarity=%.4f mode=%s",
                raw.id,
                candidate.id,
                similarity,
                DEDUP_MODE,
            )

        would_merge = bool(candidate and similarity >= DEDUP_THRESHOLD)
        if would_merge and DEDUP_MODE == "merge":
            self._merge(candidate, raw)
            return "merged", candidate

        event = self._create(raw, dedup_vector, search_vector)
        return ("shadow" if would_merge else "created"), event

    @staticmethod
    def _merge(event: Event, raw: RawItem) -> Event:
        with transaction.atomic():
            event.raw_items.add(raw)
            if len(raw.body) > len(event.summary):
                event.summary = raw.body[:MAX_SUMMARY_CHARS]
                event.save(update_fields=["summary"])
            raw.status = "processed"
            raw.error = ""
            raw.save(update_fields=["status", "error"])
        return event

    @staticmethod
    def _create(
        raw: RawItem,
        dedup_vector: list[float],
        search_vector: list[float],
    ) -> Event:
        with transaction.atomic():
            event = Event.objects.create(
                primary_raw_item=raw,
                title=raw.title[:1024],
                summary=(raw.body or raw.title)[:MAX_SUMMARY_CHARS],
                topics=[],
                industries=[],
                regions=[],
                event_type="",
                importance=0.5,
                embedding_dedup=dedup_vector,
                embedding_search=search_vector,
                embedding_model=embedder.MODEL_NAME,
                embedded_at=timezone.now(),
            )
            event.raw_items.add(raw)
            raw.status = "processed"
            raw.error = ""
            raw.save(update_fields=["status", "error"])
        return event
