"""Фоновый воркер персональной ленты.

Для каждого пользователя из БД (у кого есть компания):
  1. берём окно последних новостей-событий;
  2. /select — косинусный отбор по 10 смежным темам клиента (без LLM-анализа, дёшево);
  3. /analyze_batch — пачка проходит порог косинуса, затем батчевый реранкер и анализ;
  4. статьи выше порога реранкера сохраняются как Insight (с рисками и возможностями),
     всё, что ниже порога, в ленту не попадает (статус deferred).

Таким образом фоновая часть не тратит LLM на каждую новость: сначала дешёвый косинус,
потом пачка в реранкер, и только прошедшие получают дорогую аналитику. Онлайн-LLM
остаётся только на чат (/api/insights/{id}/ask).

Запуск:
    python manage.py analyze_feed --once
    python manage.py analyze_feed --loop --interval 300
    python manage.py analyze_feed --user ceo_demo --window 80 --select 12 --print
"""
from __future__ import annotations

import logging
import os
import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import DemoUser
from apps.audit.budget import get_budget_snapshot
from apps.clients.context import build_client_context
from apps.insights.analysis_key import build_analysis_key
from apps.insights.cards import render_card
from apps.insights.models import Insight
from apps.insights.services import MIN_RELEVANCE, build_event_payload, save_batch_results
from apps.ml_gateway import client as ml_gateway
from apps.news.models import Event

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Фоновый расчёт персональной ленты: косинус → батчевый реранкер → анализ → Insight"

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="крутиться бесконечно")
        parser.add_argument("--once", action="store_true", help="один цикл (по умолчанию)")
        parser.add_argument("--interval", type=int, default=300, help="пауза между циклами, сек")
        parser.add_argument("--user", default=None, help="только этот username")
        parser.add_argument("--window", type=int,
                            default=int(os.getenv("ANALYZER_WINDOW", "1000")),
                            help="сколько последних событий рассматривать (окно)")
        parser.add_argument("--select", type=int,
                            default=int(os.getenv("ANALYZER_SELECT", "50")),
                            help="сколько кандидатов после косинуса отдавать в реранкер")
        parser.add_argument("--min-similarity", type=float,
                            default=float(os.getenv("SELECT_MIN_SIMILARITY", "0.0")),
                            help="порог косинуса на этапе отбора (0..1; 0.0 — без отсечки)")
        parser.add_argument("--min-score", type=int, default=None,
                            help="порог реранкера в баллах (по умолчанию из конфига ML)")
        parser.add_argument("--top-k", type=int, default=None,
                            help="сколько статей максимум оставить после реранкера")
        parser.add_argument("--days", type=int, default=30,
                            help="не старше N дней (0 = без ограничения)")
        parser.add_argument("--retry-limit", type=int,
                            default=int(os.getenv("ANALYZER_RETRY_LIMIT", "10")),
                            help="сколько старых deferred пересматривать на пользователя за цикл")
        parser.add_argument("--retry-min-relevance", type=float,
                            default=float(os.getenv("ANALYZER_RETRY_MIN_RELEVANCE", "0.35")),
                            help="минимальный relevance_score deferred для B3-retry")
        parser.add_argument("--active-days", type=int,
                            default=int(os.getenv("ANALYZER_ACTIVE_DAYS", "7")),
                            help="считать инсайты только для заходивших за N дней (0 = все)")
        parser.add_argument("--reset", action="store_true",
                            help="вернуть текущие ready в failed, чтобы пересчитать их")
        parser.add_argument("--print", dest="print_cards", action="store_true",
                            help="напечатать карточки сохранённых инсайтов")

    # ───────────────────────── цикл ─────────────────────────

    def handle(self, *args, **opts):
        if opts["loop"]:
            while True:
                try:
                    self._run_once(opts)
                except Exception as exc:  # noqa: BLE001 — цикл не должен умирать
                    logger.exception("[analyze_feed] цикл упал: %s", exc)
                time.sleep(max(30, opts["interval"]))
        self._run_once(opts)

    def _users(self, username: str | None, active_days: int = 0):
        qs = (DemoUser.objects.exclude(company__isnull=True)
              .select_related("company").order_by("username"))
        if username:
            qs = qs.filter(username=username)
        if active_days > 0:
            # Активен = открывал ленту за последние N дней. Кто ещё ни разу не открыл,
            # но зарегистрировался внутри окна, тоже считается активным: иначе первый
            # вход всегда показывал бы пустую ленту.
            cutoff = timezone.now() - timedelta(days=active_days)
            qs = qs.filter(
                Q(last_seen__gte=cutoff) | Q(last_seen__isnull=True, date_joined__gte=cutoff)
            )
        return list(qs)

    def _window(self, days: int, window: int) -> list[Event]:
        qs = Event.objects.filter(embedding_search__isnull=False)
        if days > 0:
            qs = qs.filter(created_at__gte=timezone.now() - timedelta(days=days))
        return list(qs.select_related("primary_raw_item", "primary_raw_item__source")
                    .order_by("-created_at")[:window])

    def _run_once(self, opts) -> None:
        users = self._users(opts["user"], opts["active_days"])
        if not users:
            self.stderr.write(self.style.ERROR(
                "нет пользователей с компанией — проверьте seed_demo "
                f"(или все неактивны: ANALYZER_ACTIVE_DAYS={opts['active_days']})"))
            return

        window = self._window(opts["days"], opts["window"])
        if not window:
            self.stderr.write(self.style.ERROR(
                "нет событий с эмбеддингами: дождитесь process_raw_items или проверьте парсер"))
            return
        window_ids = [e.pk for e in window]
        events_by_id = {e.pk: e for e in window}

        self.stdout.write(
            f"окно: {len(window)} событий (#{window[-1].pk}..#{window[0].pk}), "
            f"пользователей: {len(users)}, косинус ≥ {opts['min_similarity']:.2f}")

        total_saved = total_hidden = total_rejected = 0
        for user in users:
            budget = get_budget_snapshot()
            if budget["exhausted"]:
                self.stderr.write(self.style.WARNING(
                    f"дневной бюджет LLM исчерпан ({budget['spent_rub']} из {budget['limit_rub']} ₽) — стоп"))
                break
            if opts["reset"]:
                # failed — единственный статус, который не попадает в done и будет
                # пересмотрен в этом же цикле.
                Insight.objects.filter(user=user, status="ready").update(status="failed")
            try:
                saved, hidden, rejected = self._process_user(user, window_ids, events_by_id, opts)
            except Exception as exc:  # noqa: BLE001 — один пользователь не ломает цикл
                logger.exception("[analyze_feed] user=%s: %s", user.username, exc)
                self.stderr.write(self.style.ERROR(f"  {user.username}: {exc}"))
                continue
            total_saved += len(saved)
            total_hidden += hidden
            total_rejected += rejected
            if opts["print_cards"]:
                for insight in saved:
                    self.stdout.write(render_card(insight))

        style = self.style.SUCCESS
        self.stdout.write(style(
            f"готово: сохранено инсайтов {total_saved}, скрыто ниже порога {total_hidden}, "
            f"отклонено реранкером {total_rejected}"))

        # B4: минимальная наблюдаемость прямо из цикла. Подробный отчёт —
        # management-команда insight_health.
        ready_users = (
            Insight.objects.filter(user__in=users, status="ready")
            .values("user_id").distinct().count()
        )
        zero_users = max(0, len(users) - ready_users)
        total_events = Event.objects.filter(embedding_search__isnull=False).count()
        coverage = len(window) / total_events if total_events else 0.0
        oldest = window[-1].created_at if window else None
        age_hours = (
            (timezone.now() - oldest).total_seconds() / 3600 if oldest else None
        )
        logger.info(
            "[analyze_feed][metrics] users=%d users_ready=%d users_zero=%d "
            "window=%d events=%d window_covers=%.0f%% window_age_h=%.1f "
            "saved=%d hidden=%d rejected=%d",
            len(users), ready_users, zero_users, len(window), total_events,
            coverage * 100, age_hours or 0.0, total_saved, total_hidden, total_rejected,
        )
        if zero_users:
            logger.warning(
                "[analyze_feed][alert] users_zero=%d из %d — у части пользователей "
                "нет ready-инсайтов", zero_users, len(users),
            )
        if total_events and coverage < 0.5:
            logger.warning(
                "[analyze_feed][alert] окно %d покрывает только %.0f%% событий (%d) — "
                "возможно, свежие нерелевантные новости вытесняют старые",
                len(window), coverage * 100, total_events,
            )

    def _process_user(self, user, window_ids: list[int], events_by_id: dict[int, Event],
                      opts) -> tuple[list, int, int]:
        started = time.perf_counter()
        # страховка от старых карточек, сохранённых до смены порога
        hidden_weak = Insight.objects.filter(
            user=user, status="ready", relevance_score__lt=MIN_RELEVANCE).update(status="deferred")

        # Анализ идемпотентен: у пары (user, event) уже есть строка Insight — значит LLM по ней
        # уже заплатил. Исключение — failed: это сбой, его имеет смысл повторить.
        # B3: старые deferred исключаются из обычного окна и попадают в отдельный retry
        # (analysis_key != текущего), иначе каждый цикл пересматривал бы весь хвост.
        done = set(
            Insight.objects.filter(user=user)
            .exclude(status="failed")
            .values_list("event_id", flat=True)
        )
        window_ids = [eid for eid in window_ids if eid not in done]
        events_by_id = {eid: ev for eid, ev in events_by_id.items() if eid in window_ids}

        current_key = build_analysis_key(
            user,
            user.company,
            window=opts["window"],
            select=opts["select"],
            min_similarity=opts["min_similarity"],
            min_score=opts["min_score"],
            top_k=opts["top_k"],
        )
        retry_events: list[Event] = []
        if opts["retry_limit"] > 0:
            retry_rows = (
                Insight.objects.filter(
                    user=user,
                    status="deferred",
                    relevance_score__gte=opts["retry_min_relevance"],
                )
                .exclude(analysis_key=current_key)
                .select_related("event", "event__primary_raw_item",
                                "event__primary_raw_item__source")
                .order_by("-relevance_score")[:opts["retry_limit"]]
            )
            for row in retry_rows:
                # row.event_id намеренно может быть в done: старые deferred исключены
                # из обычного окна, но B3 возвращает их через отдельный retry.
                retry_events.append(row.event)
                events_by_id[row.event_id] = row.event
                if row.event_id not in window_ids:
                    window_ids.append(row.event_id)

        if not window_ids and not retry_events:
            self.stdout.write(f"  {user.username}: новых событий нет — пропуск")
            return [], hidden_weak, 0

        ctx = build_client_context(user.company, user.role)
        ids = [str(x) for x in window_ids]

        try:
            selected = ml_gateway.select(ctx, ids, limit=opts["select"],
                                         min_similarity=opts["min_similarity"])
        except ml_gateway.MLUnavailable as exc:
            raise RuntimeError(f"/select недоступен: {exc}") from exc

        picked_ids: set[int] = set()
        for c in selected:
            try:
                eid = int(c.get("event_id") or 0)
            except (TypeError, ValueError):
                continue
            if eid in events_by_id:
                picked_ids.add(eid)
        # B3: старые deferred обязательно доходят до реранкера, даже если /select
        # не поставил их в топ. Дальше решает обычный порог и top_k.
        for event in retry_events:
            picked_ids.add(event.pk)
        picked = [events_by_id[i] for i in sorted(picked_ids)]
        payloads = [build_event_payload(e) for e in picked]

        if not payloads:
            self.stdout.write(f"  {user.username}: косинус не нашёл кандидатов — ленту не меняем")
            return [], hidden_weak, 0

        budget = get_budget_snapshot()
        resp = ml_gateway.analyze_batch(ctx, payloads, budget,
                                        min_score=opts["min_score"], top_k=opts["top_k"])
        if not resp.items and not resp.rejected:
            # пустой ответ без отклонённых = сбой ML, а не «всё ниже порога»
            self.stderr.write(f"  {user.username}: ML вернул пустой ответ — ленту не меняем")
            return [], hidden_weak, 0
        saved, rejected, hidden_batch = save_batch_results(
            user, user.company, events_by_id, resp, analysis_key=current_key)
        hidden = hidden_weak + hidden_batch

        elapsed = (time.perf_counter() - started) * 1000
        self.stdout.write(
            f"  {user.username}: темы/косинус {len(selected)} → retry {len(retry_events)} → "
            f"реранкер {len(payloads)} → инсайтов {len(saved)} "
            f"(ниже порога скрыто {hidden}, отклонено {len(rejected)}) за {elapsed:.0f} мс")
        logger.info(
            "[analyze_feed] user=%s window=%d selected=%d retry=%d analyzed=%d saved=%d "
            "hidden=%d rejected=%d key=%s",
            user.username, len(window_ids), len(selected), len(retry_events), len(payloads),
            len(saved), hidden, len(rejected), current_key,
        )
        return saved, hidden, len(rejected)
