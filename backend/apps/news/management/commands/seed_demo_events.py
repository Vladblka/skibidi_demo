"""Загружает несколько демо-новостей в RawItem, чтобы лента не была пустой."""
import hashlib

from django.core.management.base import BaseCommand

from apps.news.models import RawItem, Source


DEMO_NEWS = [
    ("rbc_demo", "ЦБ сохранил ключевую ставку на уровне 14%",
     "Совет директоров Банка России принял решение сохранить ключевую ставку на уровне 14% годовых. "
     "Риторика регулятора стала жёстче: инфляционные риски остаются elevated."),
    ("kommersant_demo", "Китай снизил пошлины на металлопрокат",
     "Китай снизил импортные пошлины на металлопрокат на 2 п.п., что открывает возможности "
     "для российских экспортёров металлургии."),
    ("interfax_demo", "Курс юаня обновил максимум за месяц",
     "Курс юаня к рублю на Московской бирже вырос до максимума за месяц на фоне "
     "увеличения импорта из Китая."),
    ("vedomosti_demo", "Минфин анонсировал изменения в налоговом администрировании",
     "Минфин подготовил поправки в НК РФ, касающиеся администрирования НДС для экспортёров."),
    ("tass_demo", "Инфляция в августе замедлилась до 0,4%",
     "Росстат опубликовал данные по инфляции за август: рост цен замедлился до 0,4% м/м."),
]


class Command(BaseCommand):
    help = "Добавляет 5 демо-новостей в RawItem (идемпотентно)"

    def handle(self, *args, **opts):
        created = 0
        for slug, title, body in DEMO_NEWS:
            src, _ = Source.objects.get_or_create(
                slug=slug, defaults={"name": slug, "type": "rss"},
            )
            h = hashlib.sha256(f"{title}|{body}".encode()).hexdigest()
            if RawItem.objects.filter(content_hash=h).exists():
                continue
            RawItem.objects.create(
                source=src, title=title, body=body,
                content_hash=h, status="new",
            )
            created += 1
        self.stdout.write(self.style.SUCCESS(f"[seed_demo_events] Добавлено: {created}"))