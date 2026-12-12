"""Лента инсайтов: что показывать пользователю и что ждёт обработки.

Детальная карточка и чат живут в detail_api.py (роутер /api/insights).
"""
from django.utils import timezone
from ninja import Router

from apps.accounts.auth import TokenAuth
from apps.accounts.models import DemoUser
from apps.news.models import RawItem

from .services import get_candidates_for_user, get_feed_for_user
from .schemas import CandidateOut, FeedOut, RawCandidateOut

router = Router(tags=["feed"])
auth = TokenAuth()


@router.get("", auth=auth, response=FeedOut)
def feed(request):
    user = request.auth
    # Отметка активности: analyzer считает инсайты только для тех, кто заходил в ленту
    # за последние ANALYZER_ACTIVE_DAYS дней (иначе LLM платит за брошенные аккаунты).
    DemoUser.objects.filter(pk=user.pk).update(last_seen=timezone.now())
    items = get_feed_for_user(user)
    note = (
        "Инсайтов пока нет: воркер анализа ещё не обработал новости для этой компании. "
        "Очередь новостей — в /api/feed/candidates."
        if not items else ""
    )
    return {"items": items, "total": len(items), "note": note}


@router.get("/candidates", auth=auth, response=list[CandidateOut])
def candidates(request):
    """
    События-кандидаты для ML. Показывает, что решение не зависит от seed:
    всё, что пришло от парсера, попадает в очередь анализа.
    """
    return get_candidates_for_user(request.auth)


@router.get("/raw", auth=auth, response=list[RawCandidateOut])
def raw_candidates(request):
    """
    Сырые новости, которые ещё не обработаны ML.
    Показывает, что парсер получает данные и они ждут обработки.
    """
    user = request.auth
    if not user.is_superuser:
        # обычный пользователь видит только processed+ready через /feed
        return []
    qs = (RawItem.objects.filter(status__in=["new", "processing"])
          .select_related("source").order_by("-created_at")[:50])
    return [
        {
            "id": r.id,
            "title": r.title[:200],
            "source": r.source.name,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
        }
        for r in qs
    ]
