from django.db import models

from apps.clients.models import Company
from apps.news.models import Event


class Insight(models.Model):
    """Персональный инсайт для конкретного пользователя по конкретному событию."""

    STATUS_CHOICES = [
        ("pending", "В очереди"),
        ("ready", "Готов"),
        ("failed", "Ошибка"),
        ("deferred", "Отложен"),
        ("dismissed", "Убран из подборки"),
    ]

    user = models.ForeignKey(
        "accounts.DemoUser", on_delete=models.CASCADE, related_name="insights",
        verbose_name="Пользователь",
    )
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="insights",
        verbose_name="Компания", help_text="Денормализовано для быстрой фильтрации",
    )
    event = models.ForeignKey(
        Event, on_delete=models.CASCADE, related_name="insights",
        verbose_name="Событие",
    )
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default="pending", db_index=True,
        verbose_name="Статус",
    )
    relevance_score = models.FloatField(
        default=0.0, db_index=True, verbose_name="Релевантность", help_text="0..1",
    )
    relevance_reasons = models.JSONField(
        default=list, blank=True, verbose_name="Почему релевантно",
        help_text="Список строк — признаки компании, повлиявшие на оценку",
    )
    analysis_key = models.CharField(
        max_length=64, blank=True, default="", db_index=True,
        verbose_name="Ключ анализа",
        help_text="Хеш профиля, окна, порогов и версии анализа. По нему B3 "
                  "понимает, какие deferred нужно пересмотреть после изменений.",
    )
    feedback = models.SmallIntegerField(
        null=True, blank=True,
        choices=[(1, "Понравился"), (-1, "Не интересует")],
        verbose_name="Обратная связь",
        help_text="1 — понравился, -1 — не интересует (карточка убирается из ленты), "
                  "пусто — без оценки",
    )

    # Данные из AnalyzeResponse (контракт с ML)
    event_data = models.JSONField(
        default=dict, blank=True, verbose_name="Данные события",
        help_text="{title, facts[], sources[]}",
    )
    bank_view = models.JSONField(
        default=dict, blank=True, verbose_name="Позиция Альфа-Банка",
        help_text="{text, label, sources[]} — из аналитики банка",
    )
    ai_interpretation = models.JSONField(
        default=dict, blank=True, verbose_name="AI-интерпретация",
        help_text="{what_happened, why_for_this_company, risks[], opportunities[], "
                  "possible_actions[], confidence}",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "insights"
        verbose_name = "Инсайт"
        verbose_name_plural = "Инсайты"
        unique_together = [("user", "event")]
        ordering = ["-relevance_score", "-created_at"]

    def __str__(self):
        return f"Insight #{self.pk} · {self.user_id} · {self.event_id}"


class InsightSource(models.Model):
    """Источник конкретного инсайта — новость, аналитика банка или признак клиента."""

    TYPE_CHOICES = [
        ("news", "Новость"),
        ("analytics", "Аналитика банка"),
        ("client_feature", "Признак клиента"),
    ]

    insight = models.ForeignKey(
        Insight, on_delete=models.CASCADE, related_name="sources", verbose_name="Инсайт",
    )
    source_type = models.CharField(max_length=32, choices=TYPE_CHOICES, verbose_name="Тип источника")
    ref_id = models.CharField(
        max_length=128, verbose_name="ID источника", help_text="raw_item id, analytics chunk id и т.п.",
    )
    title = models.CharField(max_length=512, blank=True, default="", verbose_name="Заголовок")
    url = models.URLField(max_length=2048, blank=True, default="", verbose_name="URL")
    quote = models.TextField(blank=True, default="", verbose_name="Цитата")

    class Meta:
        db_table = "insight_sources"
        verbose_name = "Источник инсайта"
        verbose_name_plural = "Источники инсайтов"

    def __str__(self):
        return f"{self.source_type}:{self.ref_id}"


class ToolCallLog(models.Model):
    """Журнал каждого вызова инструмента AI-агентом — для трассируемости."""

    insight = models.ForeignKey(
        Insight, on_delete=models.CASCADE, null=True, blank=True, related_name="tool_calls",
        verbose_name="Инсайт",
    )
    user = models.ForeignKey(
        "accounts.DemoUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="tool_calls", verbose_name="Пользователь",
    )
    step_order = models.IntegerField(default=0, verbose_name="Порядок шага")
    tool_name = models.CharField(
        max_length=64, db_index=True, verbose_name="Инструмент",
        help_text="news_search / rag_alfa / ranking / llm_generate / self_check",
    )
    step_name = models.CharField(max_length=64, blank=True, default="", verbose_name="Название шага")
    ok = models.BooleanField(default=True, verbose_name="Успех")
    duration_ms = models.IntegerField(null=True, blank=True, verbose_name="Длительность, мс")
    input_data = models.JSONField(default=dict, blank=True, verbose_name="Вход")
    output_data = models.JSONField(default=dict, blank=True, verbose_name="Выход")
    error = models.TextField(blank=True, default="", verbose_name="Ошибка")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Создано")

    class Meta:
        db_table = "tool_call_logs"
        verbose_name = "Вызов инструмента"
        verbose_name_plural = "Вызовы инструментов"
        ordering = ["insight_id", "step_order"]

    def __str__(self):
        mark = "✓" if self.ok else "✗"
        return f"{mark} {self.tool_name} ({self.duration_ms or '?'} ms)"


class LLMUsageLog(models.Model):
    """Журнал вызовов LLM — для контроля бюджета и аудита."""

    insight = models.ForeignKey(
        Insight, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="llm_usage", verbose_name="Инсайт",
    )
    user = models.ForeignKey(
        "accounts.DemoUser", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Пользователь",
    )
    model = models.CharField(max_length=64, verbose_name="Модель")
    stage = models.CharField(
        max_length=64, blank=True, default="", verbose_name="Этап",
        help_text="classify_topics / generate_interpretation / self_check",
    )
    prompt_tokens = models.IntegerField(default=0, verbose_name="Prompt tokens")
    completion_tokens = models.IntegerField(default=0, verbose_name="Completion tokens")
    cost_rub = models.DecimalField(
        max_digits=10, decimal_places=4, default=0, verbose_name="Стоимость, ₽",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Создано")

    class Meta:
        db_table = "llm_usage_logs"
        verbose_name = "Расход LLM"
        verbose_name_plural = "Расход LLM"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.model} · {self.cost_rub} ₽ · {self.stage}"
