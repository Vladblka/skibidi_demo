"""Печатает карточки инсайтов: новость, релевантность, риски, действия, источники.

Запуск (без кавычек, работает и в cmd, и в PowerShell):

    docker compose exec backend python manage.py show_insight
    docker compose exec backend python manage.py show_insight --user ceo_demo --last 3
    docker compose exec backend python manage.py show_insight --id 9

Если инсайтов нет — сначала создайте их: analyze_pending.
"""
from django.core.management.base import BaseCommand

from apps.insights.cards import render_card
from apps.insights.models import Insight


class Command(BaseCommand):
    help = "Показать карточки инсайтов: новость, релевантность, риски, действия, источники"

    def add_arguments(self, parser):
        parser.add_argument("--id", type=int, default=None, help="id инсайта")
        parser.add_argument("--user", default=None, help="инсайты этого пользователя")
        parser.add_argument("--last", type=int, default=1,
                            help="сколько последних инсайтов показать (по умолчанию 1)")

    def handle(self, *args, **opts):
        qs = Insight.objects.select_related("event", "user", "company").order_by("-id")
        if opts["id"]:
            insight = qs.filter(pk=opts["id"]).first()
            if insight is None:
                self.stderr.write(self.style.ERROR(f"инсайт #{opts['id']} не найден"))
                return
            self.stdout.write(render_card(insight))
            return

        if opts["user"]:
            qs = qs.filter(user__username=opts["user"])
            if not qs.exists():
                self.stderr.write(self.style.ERROR(
                    f"у пользователя {opts['user']} нет инсайтов — запустите analyze_pending"))
                return

        insights = list(qs[: max(1, opts["last"])])
        if not insights:
            self.stderr.write(self.style.ERROR(
                "инсайтов пока нет: сначала выполните analyze_pending "
                "--user <username> --from-last 300 --select 3"))
            return

        for insight in insights:
            self.stdout.write(render_card(insight))
        if len(insights) > 1:
            self.stdout.write(f"показано {len(insights)} карточек")
