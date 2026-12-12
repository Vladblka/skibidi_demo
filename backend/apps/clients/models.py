from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinLengthValidator, MinValueValidator
from django.db import models

from .reference import INDUSTRY_LABELS, PRODUCT_VALUES


def validate_products(value) -> None:
    """`products` — список ключей из белого списка справочника, без дублей."""
    if not isinstance(value, list):
        raise ValidationError("Продукты должны быть списком.")
    unknown = [item for item in value if item not in PRODUCT_VALUES]
    if unknown:
        raise ValidationError(f"Неизвестные продукты: {', '.join(map(str, unknown))}.")
    if len(set(value)) != len(value):
        raise ValidationError("Продукты не должны повторяться.")


class Company(models.Model):
    """Компания клиента. Заполняется пользователем при регистрации.

    Поля-селекторы хранят стабильные значения из `apps.clients.reference`,
    подписи для UI берутся оттуда же. `products` — список ключей продуктов банка.
    """

    name = models.CharField(
        max_length=200, validators=[MinLengthValidator(2)],
        verbose_name="Название",
    )
    industry = models.CharField(
        max_length=64, db_index=True,
        verbose_name="Отрасль",
        help_text="Значение из справочника INDUSTRIES",
    )
    industry_code = models.CharField(
        max_length=12, blank=True, default="",
        validators=[MinLengthValidator(2)],
        verbose_name="ОКВЭД",
        help_text="Код ОКВЭД, 2–12 символов (необязательно)",
    )
    org_type = models.CharField(
        max_length=128,
        verbose_name="Форма организации",
        help_text="Значение из справочника ORG_TYPES",
    )
    region = models.CharField(
        max_length=128, db_index=True,
        verbose_name="Регион",
        help_text="Значение из справочника REGIONS",
    )
    city = models.CharField(
        max_length=128, blank=True, default="",
        verbose_name="Город",
    )
    revenue_company = models.DecimalField(
        max_digits=20, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(10**15)],
        verbose_name="Годовая выручка, руб",
    )
    workers_band = models.CharField(
        max_length=32, blank=True, default="",
        verbose_name="Численность",
        help_text="Значение из справочника WORKERS_BANDS",
    )
    age_band = models.CharField(
        max_length=32, blank=True, default="",
        verbose_name="Возраст компании",
        help_text="Значение из справочника AGE_BANDS",
    )
    products = models.JSONField(
        default=list, blank=True, validators=[validate_products],
        verbose_name="Продукты банка",
        help_text='Список ключей: ["rko", "loans", …]',
    )
    fts_flag = models.BooleanField(
        default=False, db_index=True,
        verbose_name="ВЭД",
        help_text="Ведёт внешнеэкономическую деятельность",
    )
    fts_country = models.CharField(
        max_length=64, blank=True, default="",
        validators=[MinLengthValidator(2)],
        verbose_name="Страна ВЭД",
        help_text="Значение из справочника COUNTRIES или свободный текст 2–64 символа",
    )
    cl_type = models.CharField(
        max_length=64, default="potential", db_index=True,
        verbose_name="Тип клиента",
        help_text="Значение из справочника CL_TYPES",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "companies"
        verbose_name = "Компания"
        verbose_name_plural = "Компании"
        ordering = ["name"]
        indexes = [
            models.Index(fields=["industry"]),
            models.Index(fields=["region"]),
        ]

    @property
    def industry_label(self) -> str:
        return INDUSTRY_LABELS.get(self.industry, self.industry or "—")

    def __str__(self):
        return f"{self.name} · {self.industry_label}"
