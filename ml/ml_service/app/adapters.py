"""Преобразование контрактов alfa-meganews в наши модели.

client_context → Company + CompanyProfile (профиль для промптов)
event          → Candidate (новость для реранкера и анализа)
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from news_pipeline.company_profile import build_profile, build_summary
from news_pipeline.schemas import Candidate, Company, Topic


def _f(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def client_context_to_company(ctx: dict) -> Company:
    """Маппинг client_context (backend) → наша выгрузка Company. Пустые значения остаются None."""
    company = ctx.get("company") or {}
    products = ctx.get("products") or {}
    ft = ctx.get("foreign_trade") or {}
    return Company(
        SYNTHETIC_U=str(company.get("synthetic_u") or "unknown"),
        ORG_TYPE=company.get("org_type"),
        OKFS_NAME=company.get("okfs_name"),
        COMPANY_AGE_YEARS_GRADATION=company.get("age_graduation"),
        ECO_MARK_LABEL=company.get("eco_mark"),
        MAINOKVED_CODE=company.get("okved_code"),
        MAINOKVED_NAME=company.get("okved_name"),
        NEGATIVEMARK=_f(company.get("negative_mark")),
        AMOUNT_WORKERS_FNS_GRADATION=company.get("workers_fns"),
        AMOUNT_WORKERS_SPARK_GRADATION=company.get("workers_spark"),
        CL_TYPE=company.get("cl_type"),
        CL_PRODUCT_RKO_MARK=_f(products.get("rko")),
        CL_PRODUCT_GAR_MARK=_f(products.get("guarantees")),
        CL_PRODUCT_LOA_MARK=_f(products.get("loans")),
        CL_PRODUCT_LEA_MARK=_f(products.get("leasing")),
        CL_PRODUCT_DEP_MARK=_f(products.get("deposits")),
        CL_PRODUCT_ZPP_MARK=_f(products.get("payroll")),
        FTS_FLAG=_f(ft.get("fts_flag")),
        FTS_COUNTRY_NAME=ft.get("country"),
        FACTORING_MARK=_f(products.get("factoring")),
        REVENUE_COMPANY=_f(company.get("revenue")),
        GROUP_ID=company.get("group_id"),
        CITY=company.get("city"),
        REGION=company.get("region"),
    )


def payment_lines_from_context(ctx: dict, limit: int = 5) -> list[str]:
    """Агрегаты по контрагентам в текстовом виде — без идентификаторов и сумм до рубля."""
    cp = ctx.get("counterparties") or {}
    lines: list[str] = []
    for item in (cp.get("top") or [])[:limit]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or item.get("type") or "").lower()
        kind = "крупный поставщик" if role.startswith("supp") else (
            "крупный клиент" if role else "крупный контрагент")
        parts = [kind]
        share = item.get("share", item.get("share_volume"))
        if share is not None:
            try:
                parts.append(f"доля оборота {float(share):.2f}")
            except (TypeError, ValueError):
                pass
        cnt = item.get("payments", item.get("pay_cnt"))
        if cnt:
            parts.append(f"платежей: {cnt}")
        lines.append(", ".join(parts))
    conc = cp.get("concentration")
    if conc is not None:
        try:
            lines.append(f"концентрация платежей {float(conc):.2f}")
        except (TypeError, ValueError):
            pass
    return lines


def context_to_profile(ctx: dict, topics: list[Topic] | None = None):
    company = client_context_to_company(ctx)
    profile = build_profile(
        company,
        topics=topics or [],
        branch_cities=[],
        payment_summary=payment_lines_from_context(ctx),
        revenue_unit="тыс. руб.",
    )
    return profile, company


def event_to_candidate(event: dict, event_id: str | None = None) -> Candidate:
    sources = event.get("sources") or []
    url = ""
    if sources:
        url = sources[0].get("url") or ""
    ref = sources[0].get("ref_id") if sources else ""
    body_parts = [event.get("summary") or ""] + list(event.get("facts") or [])
    published = event.get("published_at")
    try:
        published_at = datetime.fromisoformat(published) if published else None
    except (TypeError, ValueError):
        published_at = None
    return Candidate(
        article_id=event_id or ref or "event",
        title=event.get("title") or "",
        text="\n".join(p for p in body_parts if p).strip() or (event.get("title") or ""),
        url=url or None,
        source=(event.get("source") or None),
        published_at=published_at,
        language="ru",
        matched_topics=list(event.get("topics") or []),
        rrf_score=0.0,
        duplicates_count=1,
    )


def profile_text(profile) -> str:
    return build_summary(profile)
