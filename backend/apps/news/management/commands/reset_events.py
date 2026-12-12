"""Удаляет события/инсайты и возвращает все RawItem в очередь.

Нужен при смене модели эмбеддингов или после экспериментов с метаданными.
Запускать осознанно: команда удаляет все Event и Insight.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.insights.models import Insight, InsightSource, LLMUsageLog, ToolCallLog
from apps.news.models import Event, RawItem


class Command(BaseCommand):
    help = "Удаляет Event/Insight и ставит все RawItem в status=new"

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="подтвердить удаление событий и инсайтов",
        )

    def handle(self, *args, **opts):
        if not opts["confirm"]:
            self.stderr.write(
                "[reset_events] Это удалит все события и инсайты. "
                "Добавьте --confirm, если уверены."
            )
            return

        with transaction.atomic():
            InsightSource.objects.all().delete()
            ToolCallLog.objects.all().delete()
            LLMUsageLog.objects.all().delete()
            Insight.objects.all().delete()
            events = Event.objects.count()
            Event.objects.all().delete()
            raws = RawItem.objects.update(status="new", error="")

        self.stdout.write(
            self.style.SUCCESS(
                f"[reset_events] events deleted={events}, raw items queued={raws}"
            )
        )
