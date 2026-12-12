import hashlib
import time

from django.contrib import admin, messages

from .models import Event, RawItem, Source


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "type", "enabled")
    list_filter = ("type", "enabled")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}


@admin.action(description="Вернуть в очередь (status=new)")
def requeue_to_new(modeladmin, request, queryset):
    updated = queryset.update(status="new", error="")
    modeladmin.message_user(request, f"Возвращено в очередь: {updated}")


@admin.action(description="Пометить как отклонённые")
def mark_rejected(modeladmin, request, queryset):
    updated = queryset.update(status="rejected")
    modeladmin.message_user(request, f"Отклонено: {updated}")


@admin.action(description="Создать demo-новость (живая демонстрация)")
def create_demo_news(modeladmin, request, queryset):
    """RawItem → воркер за ≤30 сек: /classify → Event → реранкер → инсайты в ленте.

    Доказывает, что решение не зависит от заранее подготовленных сценариев.
    """
    src, _ = Source.objects.get_or_create(
        slug="admin_demo", defaults={"name": "Ручной ввод (demo)", "type": "manual"},
    )
    stamp = int(time.time())
    title = f"[DEMO] ЦБ сохранил ставку 14%: решение от {stamp}"
    body = (
        "Совет директоров Банка России сохранил ключевую ставку на уровне 14% годовых. "
        "Регулятор отметил, что инфляционные ожидания остаются высокими, а проинфляционные "
        "риски преобладают. Для компаний с кредитным и лизинговым портфелем стоимость "
        "фондирования останется высокой."
    )
    h = hashlib.sha256(f"{title}|{body}".encode()).hexdigest()
    raw = RawItem.objects.create(source=src, title=title, body=body,
                                 content_hash=h, status="new")
    modeladmin.message_user(
        request,
        f"RawItem #{raw.id} создан. Воркер обработает за ≤30 сек, затем analyze_feed добавит инсайты.",
        messages.SUCCESS,
    )


@admin.register(RawItem)
class RawItemAdmin(admin.ModelAdmin):
    list_display = ("title_preview", "source", "status", "published_at", "created_at")
    list_filter = ("status", "source")
    search_fields = ("title", "url", "body")
    readonly_fields = ("content_hash", "created_at", "updated_at")
    list_per_page = 50
    actions = [requeue_to_new, mark_rejected, create_demo_news]
    date_hierarchy = "created_at"

    @admin.display(description="Заголовок")
    def title_preview(self, obj):
        return obj.title[:100]


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("title_preview", "event_type", "importance", "embedding_model", "created_at")
    list_filter = ("event_type", "embedding_model")
    search_fields = ("title", "summary")
    filter_horizontal = ("companies",)
    readonly_fields = ("created_at",)
    date_hierarchy = "created_at"

    @admin.display(description="Заголовок")
    def title_preview(self, obj):
        return obj.title[:100]