from .models import Insight, InsightSource, LLMUsageLog, ToolCallLog
from django.contrib import admin, messages
from .services import analyze_event_for_user


@admin.action(description="Пересчитать инсайты (через ML)")
def recompute_insights(modeladmin, request, queryset):
    ok = fail = 0
    for insight in queryset.select_related("user", "company", "event"):
        try:
            new = analyze_event_for_user(insight.user, insight.company, insight.event, force=True)
            if new:
                ok += 1
            else:
                fail += 1
        except Exception as e:
            fail += 1
            modeladmin.message_user(request, f"Insight #{insight.id}: {e}", messages.ERROR)
    modeladmin.message_user(
        request, f"Пересчитано: {ok}, ошибок: {fail}", messages.SUCCESS if not fail else messages.WARNING
    )


class InsightSourceInline(admin.TabularInline):
    model = InsightSource
    extra = 0
    readonly_fields = ("source_type", "ref_id", "title", "url", "quote")
    can_delete = False


class ToolCallLogInline(admin.TabularInline):
    model = ToolCallLog
    extra = 0
    readonly_fields = ("step_order", "tool_name", "step_name", "ok", "duration_ms",
                       "input_data", "output_data", "error", "created_at")
    can_delete = False


class LLMUsageInline(admin.TabularInline):
    model = LLMUsageLog
    extra = 0
    readonly_fields = ("model", "stage", "prompt_tokens", "completion_tokens", "cost_rub", "created_at")
    can_delete = False


@admin.register(Insight)
class InsightAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "company", "event", "relevance_score", "feedback", "status", "created_at")
    list_filter = ("status", "feedback", "company", "user__role")
    search_fields = ("user__username", "event__title", "company__name")
    readonly_fields = ("created_at", "updated_at")
    inlines = [InsightSourceInline, ToolCallLogInline, LLMUsageInline]
    list_per_page = 50
    actions = [recompute_insights]
    date_hierarchy = "created_at"


@admin.register(InsightSource)
class InsightSourceAdmin(admin.ModelAdmin):
    list_display = ("insight", "source_type", "ref_id", "title")
    list_filter = ("source_type",)
    search_fields = ("ref_id", "title")


@admin.register(ToolCallLog)
class ToolCallLogAdmin(admin.ModelAdmin):
    list_display = ("insight", "step_order", "tool_name", "ok", "duration_ms", "created_at")
    list_filter = ("tool_name", "ok")
    search_fields = ("tool_name", "step_name")
    readonly_fields = ("insight", "user", "step_order", "tool_name", "step_name",
                       "ok", "duration_ms", "input_data", "output_data", "error", "created_at")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(LLMUsageLog)
class LLMUsageLogAdmin(admin.ModelAdmin):
    list_display = ("model", "stage", "prompt_tokens", "completion_tokens", "cost_rub", "insight", "created_at")
    list_filter = ("model", "stage")
    search_fields = ("model", "stage")
    readonly_fields = ("insight", "user", "model", "stage",
                       "prompt_tokens", "completion_tokens", "cost_rub", "created_at")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
