"""Создаёт инсайты: прогоняет события через ML-сервис для пользователей с компанией.

Зачем: в проекте не было ни одного пути, который создаёт Insight —
`analyze_event_for_user` вызывался только из админского действия по уже существующим
инсайтам, то есть лента оставалась пустой.

Два режима выбора событий:

1) без отбора — последние `--limit` событий:
       python manage.py analyze_pending --user ceo_demo --limit 5

2) с отбором внутри окна — ML сам выбирает кандидатов по темам компании:
       python manage.py analyze_pending --user ceo_demo --from-last 30 --select 5
       python manage.py analyze_pending --user ceo_demo --from-last 30 --select 5 --preview

   `--from-last 30` — окно (последние 30 новостей), `--select 5` — сколько взять из окна.
   Отбор делает наш `/select`: 10 тем клиента → косинус по векторам событий, без LLM-анализа,
   поэтому preview ничего не стоит (кроме генерации тем, если они ещё не в кэше).

3) конкретное событие вручную:
       python manage.py analyze_pending --user ceo_demo --event 1
"""
from django.core.management.base import BaseCommand

from apps.accounts.models import DemoUser
from apps.clients.context import build_client_context
from apps.insights.cards import render_card
from apps.insights.models import Insight
from apps.insights.services import MIN_RELEVANCE, analyze_event_for_user
from apps.ml_gateway import client as ml_gateway
from apps.news.models import Event

THRESHOLD_HINT = f"порог реранкера 4/11 (норм. {MIN_RELEVANCE:.2f})"


class Command(BaseCommand):
    help = "Прогнать события через ML и создать инсайты (опционально — с отбором кандидатов)"

    def add_arguments(self, parser):
        parser.add_argument("--user", default=None, help="только указанный username")
        parser.add_argument("--event", type=int, default=None,
                            help="id одного события (ручной режим)")
        parser.add_argument("--limit", type=int, default=10,
                            help="сколько последних событий брать без отбора (по умолчанию 10)")
        parser.add_argument("--from-last", type=int, default=30,
                            help="окно для отбора: последние N новостей (по умолчанию 30)")
        parser.add_argument("--select", type=int, default=None, metavar="K",
                            help="включить отбор: взять K кандидатов из окна --from-last")
        parser.add_argument("--min-similarity", type=float, default=0.15,
                            help="порог косинуса при отборе (ниже — больше кандидатов, решает реранкер)")
        parser.add_argument("--preview", action="store_true",
                            help="только показать, кого выбрал отбор, без анализа")
        parser.add_argument("--print", dest="print_cards", action="store_true",
                            help="напечатать карточку каждого созданного инсайта")
        parser.add_argument("--all", action="store_true",
                            help="пересчитать и уже существующие пары (user, event)")

    # ---------- выбор событий ----------

    def _window(self, size: int) -> list[Event]:
        return list(Event.objects.order_by("-created_at")[:size])

    def _select_for_user(self, user, window: list[Event], limit: int,
                         min_similarity: float) -> list[tuple[Event, float]]:
        ctx = build_client_context(user.company, user.role)
        ids = [str(e.id) for e in window]
        candidates = ml_gateway.select(ctx, ids, limit=limit, min_similarity=min_similarity)
        by_id = {str(e.id): e for e in window}
        picked: list[tuple[Event, float]] = []
        for c in candidates:
            event = by_id.get(str(c.get("event_id")))
            if event is not None:
                picked.append((event, float(c.get("score") or 0.0)))
        return picked

    # ---------- main ----------

    def handle(self, *args, **opts):
        users = DemoUser.objects.exclude(company__isnull=True).select_related("company")
        if opts["user"]:
            users = users.filter(username=opts["user"])
        users = list(users)
        if not users:
            self.stderr.write(self.style.ERROR("нет пользователей с компанией — проверьте seed_demo"))
            return

        if opts["event"]:
            events = list(Event.objects.filter(pk=opts["event"]))
            if not events:
                self.stderr.write(self.style.ERROR(f"событие {opts['event']} не найдено"))
                return
            self.stdout.write(f"пользователей: {len(users)}, событие #{events[0].id} (ручной режим)")
            self._run(users, {u.pk: [(events[0], None)] for u in users}, opts)
            return

        if opts["select"]:
            window = self._window(opts["from_last"])
            if not window:
                self.stderr.write(self.style.ERROR("нет событий для окна — проверьте парсер"))
                return
            self.stdout.write(
                f"окно: последние {len(window)} новостей (#{window[-1].id}..#{window[0].id}), "
                f"отбор: до {opts['select']} на пользователя")
            selection: dict[int, list[tuple[Event, float | None]]] = {}
            for user in users:
                try:
                    picked = self._select_for_user(user, window, opts["select"], opts["min_similarity"])
                except Exception as exc:  # noqa: BLE001
                    self.stderr.write(self.style.ERROR(
                        f"{user.username}: отбор не удался — {exc} "
                        f"(проверьте docker compose logs ml)"))
                    continue
                selection[user.pk] = picked
                if opts["preview"]:
                    self.stdout.write(f"  {user.username}: выбрано {len(picked)}")
                    for event, score in picked:
                        self.stdout.write(f"    #{event.id} score={score:.2f} {event.title[:70]}")
            if opts["preview"]:
                self.stdout.write(self.style.SUCCESS(
                    "preview: анализ не запускался; уберите --preview, чтобы посчитать"))
                return
            if not selection:
                self.stderr.write(self.style.ERROR("ни для одного пользователя отбор не прошёл"))
                return
            self._run(users, selection, opts)
            return

        events = self._window(opts["limit"])
        if not events:
            self.stderr.write(self.style.ERROR(
                "нет событий: дождитесь воркера или запустите python manage.py seed_demo_events"))
            return
        self.stdout.write(f"пользователей: {len(users)}, событий: {len(events)} "
                          f"(последние {opts['limit']}, {THRESHOLD_HINT})")
        self._run(users, {u.pk: [(e, None) for e in events] for u in users}, opts)

    # ---------- прогон ----------

    def _run(self, users, plans: dict[int, list[tuple[Event, float | None]]], opts) -> None:
        ok = fail = skip = 0
        deep = 0
        for user in users:
            for event, score in plans.get(user.pk, []):
                if not opts["all"] and Insight.objects.filter(user=user, event=event).exists():
                    skip += 1
                    continue
                try:
                    insight = analyze_event_for_user(user, user.company, event)
                except Exception as exc:  # noqa: BLE001 — одно событие не должно ломать прогон
                    fail += 1
                    self.stderr.write(f"  {user.username} / event {event.id}: {exc}")
                    continue
                if insight is None:
                    fail += 1
                    self.stderr.write(
                        f"  {user.username} / event {event.id}: ML недоступен, бюджет исчерпан "
                        f"или событие ниже порога реранкера (порог {MIN_RELEVANCE:.2f}). "
                        f"Карточка не создаётся, в ленту не попадает.")
                    continue
                ok += 1
                full = insight.tool_calls.filter(step_name="generate", ok=True).exists()
                deep += int(full)
                picked = f", отбор {score:.2f}" if score is not None else ""
                self.stdout.write(
                    f"  {user.username} / event {event.id}: insight #{insight.id}, "
                    f"relevance {insight.relevance_score:.2f}{picked}, "
                    f"{'полный анализ' if full else 'без LLM-анализа'}")
                if opts.get("print_cards"):
                    self.stdout.write(render_card(insight))

        style = self.style.SUCCESS if not fail else self.style.WARNING
        self.stdout.write(style(
            f"создано: {ok} (полный анализ: {deep}), "
            f"не прошли порог/ошибок: {fail}, пропущено: {skip}"))
