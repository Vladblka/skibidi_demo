from ninja import Router
from ninja.errors import HttpError

from apps.accounts.auth import TokenAuth

from .context import build_client_context
from .models import Company
from .reference import REGION_LABELS
from .shemas import CompanyOut, ContextOut

router = Router(tags=["clients"])
auth = TokenAuth()



@router.get("", auth=auth, response=list[CompanyOut])
def list_clients(request):
    """
    Список компаний — для demo-переключателя в UI и для проверки жюри.
    Не-админ видит только свою компанию.
    """
    user = request.auth
    qs = Company.objects.all()
    if not user.is_superuser and user.company_id:
        qs = qs.filter(pk=user.company_id)

    return [
        {
            "id": c.id,
            "name": c.name,
            "industry": c.industry_label,
            "region": REGION_LABELS.get(c.region, c.region),
            "city": c.city,
            "revenue": float(c.revenue_company) if c.revenue_company is not None else None,
        }
        for c in qs.order_by("name")[:200]
    ]

@router.get("/me/context", auth=auth, response=ContextOut)
def my_context(request):
    """Контекст текущего пользователя — с его ролью."""
    user = request.auth
    if not user.company_id:
        raise HttpError(400, "User has no company")
    company = Company.objects.get(pk=user.company_id)
    return {"context": build_client_context(company, user.role)}


@router.get("/{company_id}/context", auth=auth, response=ContextOut)
def company_context(request, company_id: int, role: str | None = None):
    """
    Собранный client_context для компании.
    Не-админ может смотреть только свою компанию.
    """
    user = request.auth
    if not user.is_superuser and user.company_id != company_id:
        raise HttpError(403, "Forbidden")

    try:
        company = Company.objects.get(pk=company_id)
    except Company.DoesNotExist:
        raise HttpError(404, "Company not found")

    return {"context": build_client_context(company, role)}
