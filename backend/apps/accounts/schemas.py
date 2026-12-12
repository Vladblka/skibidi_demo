from ninja import Schema
from pydantic import Field, field_validator

from apps.clients.reference import INDUSTRY_VALUES, ORG_TYPE_VALUES, REGION_VALUES


class CompanyIn(Schema):
    """Профиль компании из формы регистрации (валидация до записи в БД)."""

    name: str = Field(min_length=2, max_length=200)
    industry: str
    org_type: str
    region: str
    city: str = Field(default="", max_length=128)
    revenue_company: float | None = Field(default=None, ge=0, le=10**15)

    @field_validator("name", "industry", "org_type", "region", "city", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def _name_length(cls, value: str) -> str:
        if not 2 <= len(value) <= 200:
            raise ValueError("Название компании: от 2 до 200 символов")
        return value

    @field_validator("industry")
    @classmethod
    def _industry(cls, value: str) -> str:
        if value not in INDUSTRY_VALUES:
            raise ValueError("Неизвестная отрасль — выберите значение из справочника")
        return value

    @field_validator("org_type")
    @classmethod
    def _org_type(cls, value: str) -> str:
        if value not in ORG_TYPE_VALUES:
            raise ValueError("Неизвестная форма организации — выберите значение из справочника")
        return value

    @field_validator("region")
    @classmethod
    def _region(cls, value: str) -> str:
        if value not in REGION_VALUES:
            raise ValueError("Неизвестный регион — выберите значение из справочника")
        return value


class LoginIn(Schema):
    username: str
    password: str


class RegisterIn(Schema):
    username: str
    password: str
    first_name: str = ""
    last_name: str = ""
    role: str = "cfo"
    company: CompanyIn


class UserOut(Schema):
    id: int
    username: str
    full_name: str
    role: str
    company_id: int | None


class LoginOut(Schema):
    token: str
    user: UserOut


class ReferenceItem(Schema):
    value: str
    label: str


class ReferenceOut(Schema):
    industries: list[ReferenceItem]
    regions: list[ReferenceItem]
    org_types: list[ReferenceItem]
    workers_bands: list[ReferenceItem]
    age_bands: list[ReferenceItem]
    products: list[ReferenceItem]
    countries: list[ReferenceItem]
    cl_types: list[ReferenceItem]
    roles: list[ReferenceItem]
    role_focus: dict[str, list[str]]
