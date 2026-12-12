import logging
import re
from decimal import Decimal

from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from ninja import Router
from ninja.errors import HttpError

from apps.clients.models import Company
from apps.clients.reference import reference_payload

from .auth import TokenAuth
from .models import AuthToken, DemoUser
from .schemas import (
    LoginIn,
    LoginOut,
    ReferenceOut,
    RegisterIn,
    UserOut,
)

log = logging.getLogger(__name__)

router = Router(tags=["auth"])
token_auth = TokenAuth()

# Логин: те же символы, что допускает стандартный UnicodeUsernameValidator Django.
USERNAME_RE = re.compile(r"^[\w.@+-]{3,150}$")
ROLE_KEYS = {key for key, _label in DemoUser.ROLE_CHOICES}


def _user_out(user) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "full_name": user.get_full_name() or user.username,
        "role": user.role,
        "company_id": user.company_id,
    }


@router.get("/reference", response=ReferenceOut)
def reference(request):
    """Публичный справочник для формы регистрации: отрасли, регионы, продукты и т.д."""
    return reference_payload()


@router.post("/login", response=LoginOut)
def login(request, payload: LoginIn):
    user = authenticate(
        request, username=payload.username.strip().lower(), password=payload.password
    )
    if not user:
        raise HttpError(401, "Неверный логин или пароль")
    token = AuthToken.issue(user)
    return {"token": token.key, "user": _user_out(user)}


@router.post("/register", response=LoginOut)
def register(request, payload: RegisterIn):
    """Самостоятельная регистрация: создаёт компанию из формы и пользователя-ЛПР.

    Компания и пользователь создаются в одной транзакции: если что-то не так,
    не остаётся «сиротской» компании без владельца.
    """
    username = payload.username.strip().lower()
    if not USERNAME_RE.match(username):
        raise HttpError(
            422,
            "Логин должен содержать 3–150 символов: буквы, цифры и @ . + - _",
        )
    if DemoUser.objects.filter(username__iexact=username).exists():
        raise HttpError(409, "Такой логин уже занят")

    role = payload.role.strip()
    if role not in ROLE_KEYS:
        raise HttpError(422, "Неизвестная роль")

    user = DemoUser(
        username=username,
        first_name=payload.first_name.strip(),
        last_name=payload.last_name.strip(),
        role=role,
    )
    try:
        validate_password(payload.password, user=user)
    except ValidationError as exc:
        raise HttpError(422, " ".join(exc.messages))

    data = payload.company
    revenue = (
        Decimal(str(data.revenue_company)) if data.revenue_company is not None else None
    )
    try:
        with transaction.atomic():
            company = Company.objects.create(
                name=data.name,
                industry=data.industry,
                org_type=data.org_type,
                region=data.region,
                city=data.city,
                revenue_company=revenue,
            )
            user.company = company
            user.set_password(payload.password)
            user.save()
            token = AuthToken.issue(user)
    except Exception as exc:  # noqa: BLE001 — наружу отдаём 422, транзакция откатывается
        log.exception("[register] не удалось создать компанию и пользователя: %s", exc)
        raise HttpError(422, "Не удалось создать компанию. Проверьте данные и попробуйте снова.")

    return {"token": token.key, "user": _user_out(user)}


@router.get("/me", auth=token_auth, response=UserOut)
def me(request):
    return _user_out(request.auth)


@router.post("/logout", auth=token_auth)
def logout(request):
    # удаляем текущий токен
    auth_header = request.META.get("HTTP_AUTHORIZATION", "")
    if auth_header.startswith("Bearer "):
        AuthToken.objects.filter(key=auth_header[7:]).delete()
    return {"ok": True}
