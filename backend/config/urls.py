from django.contrib import admin
from django.urls import path
from ninja import NinjaAPI

from apps.accounts.api import router as accounts_router
from apps.audit.internal_api import router as audit_internal_router
from apps.clients.api import router as clients_router
from apps.insights.api import router as feed_router
from apps.insights.detail_api import router as insights_router
from apps.news.internal_api import router as news_internal_router

api = NinjaAPI(title="Alfa Insights API", version="1.0.0")
api.add_router("/auth", accounts_router)
api.add_router("/clients", clients_router)
api.add_router("/feed", feed_router)
api.add_router("/insights", insights_router)
api.add_router("/internal", news_internal_router)
api.add_router("/internal", audit_internal_router)


@api.get("/health", tags=["system"])
def health(request):
    return {"status": "ok"}


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", api.urls),
]

admin.site.site_header = "Альфа Инсайты — Админка"
admin.site.site_title = "Альфа Инсайты"
admin.site.index_title = "Управление сервисом"