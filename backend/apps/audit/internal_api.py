"""Эндпоинт для ML: текущий бюджет."""
from ninja import Router

from apps.ml_gateway.auth import require_service_token

from .budget import get_budget_snapshot

router = Router(tags=["internal"])


@router.get("/llm-budget")
def llm_budget(request):
    require_service_token(request)
    return get_budget_snapshot()
