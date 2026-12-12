"""Сборка client_context — того JSON, который пойдёт в ML и в UI."""
from .models import Company
from .reference import (
    AGE_BAND_LABELS,
    CL_TYPE_LABELS,
    COUNTRY_LABELS,
    ORG_TYPE_LABELS,
    PRODUCT_LABELS,
    REGION_LABELS,
    ROLE_FOCUS,
    WORKERS_BAND_LABELS,
)

# Продукты банка в контракте ML: ключ справочника -> ключ в `products`.
PRODUCT_CONTRACT_KEYS = {
    "rko": "rko",
    "guarantees": "guarantees",
    "loans": "loans",
    "leasing": "leasing",
    "deposits": "deposits",
    "payroll": "payroll",
    "factoring": "factoring",
}

# Пустые структуры, которые ML ожидает увидеть в прежней форме: платежей,
# групп и бенефициаров больше нет, но контракт не должен падать.
EMPTY_GROUP = {"group_id": "", "size": 0, "other_companies": []}
EMPTY_COUNTERPARTIES = {"top": [], "concentration": 0.0, "total_volume": 0, "region_exposure": []}
EMPTY_BENEFICIARIES = {"shared": []}


def _product_flags(selected: list[str] | None) -> dict[str, bool]:
    chosen = set(selected or [])
    return {contract: contract in chosen for contract in PRODUCT_CONTRACT_KEYS}


def build_client_context(company: Company, role: str | None = None) -> dict:
    """Возвращает полный контекст компании для передачи в ML и для отладки.

    Ключи `company.okved_name` / `company.okved_code` сохранены ради контракта ML:
    туда кладутся отрасль из формы и её код ОКВЭД.
    """
    industry = company.industry_label
    return {
        "company": {
            # анонимный идентификатор для сопоставления; в промпт не попадает
            "synthetic_u": f"client_{company.id}",
            "name": company.name,
            "industry": industry,
            "industry_code": company.industry_code,
            "group_id": "",
            "org_type": ORG_TYPE_LABELS.get(company.org_type, company.org_type or ""),
            "okfs_name": "",
            "okved_code": company.industry_code,
            "okved_name": industry,
            "eco_mark": "",
            "age_graduation": AGE_BAND_LABELS.get(company.age_band, company.age_band or ""),
            "workers_fns": WORKERS_BAND_LABELS.get(company.workers_band, company.workers_band or ""),
            "workers_spark": "",
            "cl_type": CL_TYPE_LABELS.get(company.cl_type, company.cl_type or ""),
            "revenue": float(company.revenue_company) if company.revenue_company is not None else None,
            "city": company.city,
            "region": REGION_LABELS.get(company.region, company.region or ""),
            "negative_mark": False,
        },
        "products": _product_flags(company.products),
        "product_labels": [
            PRODUCT_LABELS[key] for key in PRODUCT_CONTRACT_KEYS
            if key in set(company.products or [])
        ],
        "foreign_trade": {
            "fts_flag": company.fts_flag,
            "country": COUNTRY_LABELS.get(company.fts_country, company.fts_country or ""),
        },
        "group": dict(EMPTY_GROUP),
        "counterparties": {**EMPTY_COUNTERPARTIES},
        "beneficiaries": {"shared": []},
        "role": role,
        "role_focus": list(ROLE_FOCUS.get(role or "", [])),
    }
