"""Создаёт 6 demo-компаний и 6 demo-пользователей с разными ролями."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.clients.models import Company

User = get_user_model()


# Демо-компании создаются прямо в коде: предзаготовленной базы клиентов банка больше нет.
DEMO_COMPANIES = {
    "metall": {
        "name": "ООО «Альфа-Металл»",
        "industry": "manufacturing",
        "industry_code": "24.10",
        "org_type": "ooo",
        "region": "moscow",
        "city": "Москва",
        "revenue_company": Decimal("12000000000"),
        "workers_band": "251_1000",
        "age_band": "over_10",
        "products": ["rko", "loans", "leasing", "guarantees"],
        "fts_flag": True,
        "fts_country": "china",
        "cl_type": "active",
    },
    "stroy": {
        "name": "ООО «СтройИнвест»",
        "industry": "construction",
        "industry_code": "41.20",
        "org_type": "ooo",
        "region": "moscow_oblast",
        "city": "Красногорск",
        "revenue_company": Decimal("4500000000"),
        "workers_band": "101_250",
        "age_band": "5_10",
        "products": ["rko", "loans", "guarantees"],
        "fts_flag": False,
        "fts_country": "",
        "cl_type": "active",
    },
    "torgtrans": {
        "name": "АО «ТоргТранс»",
        "industry": "transport_logistics",
        "industry_code": "49.41",
        "org_type": "ao",
        "region": "saint_petersburg",
        "city": "Санкт-Петербург",
        "revenue_company": Decimal("2800000000"),
        "workers_band": "101_250",
        "age_band": "3_5",
        "products": ["rko", "loans", "deposits"],
        "fts_flag": True,
        "fts_country": "turkey",
        "cl_type": "active",
    },
    "agro": {
        "name": "ПАО «АгроХолдинг»",
        "industry": "agriculture",
        "industry_code": "01.11",
        "org_type": "pao",
        "region": "krasnodar",
        "city": "Краснодар",
        "revenue_company": Decimal("18000000000"),
        "workers_band": "over_1000",
        "age_band": "over_10",
        "products": ["rko", "loans", "leasing", "deposits"],
        "fts_flag": True,
        "fts_country": "kazakhstan",
        "cl_type": "active",
    },
    "retail": {
        "name": "ООО «РитейлГрупп»",
        "industry": "retail",
        "industry_code": "47.11",
        "org_type": "ooo",
        "region": "novosibirsk",
        "city": "Новосибирск",
        "revenue_company": Decimal("1200000000"),
        "workers_band": "251_1000",
        "age_band": "5_10",
        "products": ["rko", "payroll", "loans"],
        "fts_flag": False,
        "fts_country": "",
        "cl_type": "active",
    },
    "tech": {
        "name": "ООО «ТехСвязь»",
        "industry": "it_telecom",
        "industry_code": "61.10",
        "org_type": "ooo",
        "region": "tatarstan",
        "city": "Казань",
        "revenue_company": Decimal("600000000"),
        "workers_band": "101_250",
        "age_band": "1_3",
        "products": ["rko", "loans", "deposits", "payroll"],
        "fts_flag": False,
        "fts_country": "",
        "cl_type": "potential",
    },
}


DEMO_USERS = [
    # username, password, first, last, role, company_key, is_superuser
    ("admin_demo", "admin1234", "Админ", "Админов", "c_level", "metall", True),
    ("cfo_demo", "demo1234", "Иван", "Петров", "cfo", "stroy", False),
    ("treasurer_demo", "demo1234", "Анна", "Сидорова", "treasurer", "torgtrans", False),
    ("owner_demo", "demo1234", "Михаил", "Иванов", "owner", "agro", False),
    ("accountant_demo", "demo1234", "Елена", "Кузнецова", "accountant", "retail", False),
    ("ceo_demo", "demo1234", "Сергей", "Смирнов", "ceo", "tech", False),
]


class Command(BaseCommand):
    help = "Создаёт 6 demo-компаний и demo-пользователей с разными ролями"

    def handle(self, *args, **opts):
        companies: dict[str, Company] = {}
        created_companies = 0
        with transaction.atomic():
            for key, data in DEMO_COMPANIES.items():
                company, was_created = Company.objects.get_or_create(
                    name=data["name"], defaults=data,
                )
                companies[key] = company
                created_companies += int(was_created)
                if was_created:
                    self.stdout.write(f"  + компания {company.name} ({company.industry_label})")

            created_users = 0
            for username, password, first, last, role, company_key, is_super in DEMO_USERS:
                user, was_created = User.objects.get_or_create(
                    username=username,
                    defaults={
                        "first_name": first, "last_name": last,
                        "role": role, "company": companies[company_key],
                        "is_staff": is_super, "is_superuser": is_super,
                        # демо-учётки активны по определению: иначе analyzer (фильтр
                        # ANALYZER_ACTIVE_DAYS) не построит им ленту
                        "last_seen": timezone.now(),
                    },
                )
                if was_created:
                    user.set_password(password)
                    user.save()
                    created_users += 1
                    mark = "★" if is_super else "+"
                    self.stdout.write(
                        f"  {mark} {username:18s} / {password:10s}  {role:11s} "
                        f"→ {companies[company_key].name}"
                    )

        self.stdout.write(self.style.SUCCESS(
            f"[seed_demo] Компаний создано: {created_companies}, пользователей: {created_users}. "
            f"Всего компаний: {Company.objects.count()}, пользователей: {User.objects.count()}"
        ))
        self.stdout.write("")
        self.stdout.write("Демо-учётки (для README и жюри):")
        for username, password, _, _, role, _, _ in DEMO_USERS:
            self.stdout.write(f"  {username} / {password}  ({role})")
