"""Показывает, из чего выбирать для тестов: пользователей с компаниями и события.

    docker compose exec backend python manage.py list_demo
    docker compose exec backend python manage.py list_demo --events 20
"""
from django.core.management.base import BaseCommand

from apps.accounts.models import DemoUser
from apps.news.models import Event


class Command(BaseCommand):
    help = "Список пользователей (с компаниями) и событий — для выбора аргументов analyze_pending"

    def add_arguments(self, parser):
        parser.add_argument("--events", type=int, default=10, help="сколько событий показать")
        parser.add_argument("--no-events", action="store_true", help="только пользователи")

    def handle(self, *args, **opts):
        users = DemoUser.objects.exclude(company__isnull=True).select_related("company").order_by("username")
        self.stdout.write(self.style.MIGRATE_HEADING("ПОЛЬЗОВАТЕЛИ (--user)"))
        if not users:
            self.stdout.write("  нет пользователей с компанией — проверьте seed_demo")
        for u in users:
            c = u.company
            self.stdout.write(
                f"  {u.username:<18} роль: {u.role:<11} "
                f"{(c.name or '—')[:58]:<58} {c.industry_label}")

        if opts["no_events"]:
            return
        events = Event.objects.order_by("-importance", "-created_at")[: opts["events"]]
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("СОБЫТИЯ (--event)"))
        if not events:
            self.stdout.write("  событий нет: запустите парсер или python manage.py seed_demo_events")
        for e in events:
            raw = e.primary_raw_item
            has_vec = "вектор есть" if e.embedding_search is not None else "БЕЗ ВЕКТОРА"
            self.stdout.write(
                f"  #{e.id:<4} [{raw.source.slug[:12]:<12}] {has_vec:<11} {e.title[:70]}")

        total = Event.objects.count()
        self.stdout.write("")
        self.stdout.write(f"всего событий: {total}, показано: {len(events)}")
        self.stdout.write("пример: python manage.py analyze_pending --user <username> --event <id>")
