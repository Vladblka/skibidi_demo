from django.contrib import admin

from .models import Company
from .reference import AGE_BAND_LABELS, ORG_TYPE_LABELS, REGION_LABELS, WORKERS_BAND_LABELS


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = (
        "name", "industry_label", "region_label", "city",
        "revenue_company", "workers_label", "cl_type", "fts_flag",
    )
    list_filter = ("industry", "region", "org_type", "cl_type", "fts_flag",
                   "workers_band", "age_band")
    search_fields = ("name", "industry", "industry_code", "city", "region")
    list_per_page = 50
    readonly_fields = ("created_at",)
    fieldsets = (
        ("Идентификация", {
            "fields": ("name", "industry", "industry_code"),
        }),
        ("Организация", {
            "fields": ("org_type", "region", "city"),
        }),
        ("Масштаб бизнеса", {
            "fields": ("revenue_company", "workers_band", "age_band"),
        }),
        ("Клиентский профиль", {
            "fields": ("cl_type", "products"),
        }),
        ("ВЭД", {
            "fields": ("fts_flag", "fts_country"),
        }),
        ("Служебное", {
            "fields": ("created_at",),
        }),
    )

    @admin.display(description="Отрасль", ordering="industry")
    def industry_label(self, obj: Company) -> str:
        return obj.industry_label

    @admin.display(description="Регион", ordering="region")
    def region_label(self, obj: Company) -> str:
        return REGION_LABELS.get(obj.region, obj.region or "—")

    @admin.display(description="Численность", ordering="workers_band")
    def workers_label(self, obj: Company) -> str:
        return WORKERS_BAND_LABELS.get(obj.workers_band, obj.workers_band or "—")

    @admin.display(description="Форма", ordering="org_type")
    def org_type_label(self, obj: Company) -> str:
        return ORG_TYPE_LABELS.get(obj.org_type, obj.org_type or "—")

    @admin.display(description="Возраст", ordering="age_band")
    def age_label(self, obj: Company) -> str:
        return AGE_BAND_LABELS.get(obj.age_band, obj.age_band or "—")
