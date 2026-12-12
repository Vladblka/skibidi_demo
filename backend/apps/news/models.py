from django.db import models
from pgvector.django import VectorField

from apps.clients.models import Company


class Source(models.Model):
    """Источник новостей (RSS, API, ручной ввод, аналитика банка)."""

    TYPE_CHOICES = [
        ("rss", "RSS"),
        ("api", "API"),
        ("html", "HTML"),
        ("analytics", "Аналитика банка"),
        ("manual", "Ручной ввод"),
    ]

    slug = models.SlugField(max_length=64, unique=True, verbose_name="Slug")
    name = models.CharField(max_length=256, verbose_name="Название")
    type = models.CharField(max_length=16, choices=TYPE_CHOICES, default="rss", verbose_name="Тип")
    url = models.URLField(max_length=2048, blank=True, default="", verbose_name="URL")
    enabled = models.BooleanField(default=True, verbose_name="Активен")

    class Meta:
        db_table = "news_sources"
        verbose_name = "Источник новостей"
        verbose_name_plural = "Источники новостей"
        ordering = ["name"]

    def __str__(self):
        return self.name


class RawItem(models.Model):
    """Сырая новость, как пришла от парсера. До классификации и дедупликации."""

    STATUS_CHOICES = [
        ("new", "Новая"),
        ("processing", "В обработке"),
        ("processed", "Обработана"),
        ("duplicate", "Дубликат"),
        ("rejected", "Отклонена"),
    ]

    source = models.ForeignKey(
        Source, on_delete=models.PROTECT, related_name="items", verbose_name="Источник",
    )
    url = models.URLField(max_length=2048, blank=True, default="", verbose_name="URL")
    title = models.CharField(max_length=1024, verbose_name="Заголовок")
    body = models.TextField(blank=True, default="", verbose_name="Текст")
    published_at = models.DateTimeField(null=True, blank=True, verbose_name="Опубликовано")
    content_hash = models.CharField(
        max_length=64, unique=True, db_index=True,
        verbose_name="Хэш", help_text="sha256 от title+url+body, защита от дублей",
    )
    raw_meta = models.JSONField(default=dict, blank=True, verbose_name="Метаданные источника")
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default="new", db_index=True, verbose_name="Статус",
    )
    error = models.TextField(blank=True, default="", verbose_name="Текст ошибки")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Создано")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Обновлено")

    class Meta:
        db_table = "raw_items"
        verbose_name = "Сырая новость"
        verbose_name_plural = "Сырые новости"
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.status}] {self.title[:80]}"


class Event(models.Model):
    """Очищенное событие после дедупликации и классификации."""

    primary_raw_item = models.ForeignKey(
        RawItem, on_delete=models.PROTECT, related_name="primary_events",
        verbose_name="Первоисточник",
    )
    title = models.CharField(max_length=1024, verbose_name="Заголовок события")
    summary = models.TextField(blank=True, default="", verbose_name="Краткое описание")
    topics = models.JSONField(default=list, blank=True, verbose_name="Темы",
                              help_text='["ключевая ставка", "ЦБ"]')
    industries = models.JSONField(default=list, blank=True, verbose_name="Отрасли",
                                  help_text='["металлургия", "машиностроение"]')
    regions = models.JSONField(default=list, blank=True, verbose_name="Регионы")
    event_type = models.CharField(
        max_length=64, blank=True, default="", db_index=True,
        verbose_name="Тип события", help_text="rate_decision / sanctions / commodity / ...",
    )
    importance = models.FloatField(
        default=0.5, verbose_name="Глобальная значимость", help_text="0..1, до персонализации",
    )
    embedding_dedup = VectorField(
        dimensions=312, null=True, blank=True,
        verbose_name="Эмбеддинг для дедупа",
        help_text="paraphrase: — сравнение событий между собой",
    )
    embedding_search = VectorField(
        dimensions=312, null=True, blank=True,
        verbose_name="Эмбеддинг для поиска",
        help_text="search_document: — для подбора статей пользователю",
    )
    embedding_model = models.CharField(
        max_length=128, blank=True, default="",
        verbose_name="Модель эмбеддингов",
    )
    embedded_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Когда посчитан эмбеддинг",
    )
    raw_items = models.ManyToManyField(
        RawItem, blank=True, related_name="events",
        verbose_name="Все источники события",
    )
    companies = models.ManyToManyField(
        Company, blank=True, related_name="events",
        verbose_name="Затронутые компании",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "events"
        verbose_name = "Событие"
        verbose_name_plural = "События"
        ordering = ["-created_at"]

    def __str__(self):
        return self.title[:100]
