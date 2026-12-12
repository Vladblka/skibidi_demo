"""Вход клиента: три CSV-таблицы (разделитель «;») → UserProfile.

1) branches.csv  — филиалы:  SYNTHETIC_F;CITY_NAME;RC_NAME;SYNTHETIC_U   (1:N к клиенту)
2) company.csv   — компания: выгрузка SYNTHETIC_U;ORG_TYPE;...;CITY;REGION
3) payments.csv  — платежи:  BENEFICIARY;PAYER;PAY_AMT;PAY_CNT  (PAYER — наш клиент)

В LLM уходят только агрегаты и текстовые формулировки: идентификаторы и суммы до рубля не передаются.
"""
from __future__ import annotations

import csv
import io
import logging
from pathlib import Path

from pydantic import ValidationError

from config import Settings
from schemas import Branch, Company, Counterparty, PaymentProfile, UserProfile
from schemas import Topic

log = logging.getLogger("newsai.user")

BRANCH_COLUMNS = ("SYNTHETIC_F", "CITY_NAME", "RC_NAME", "SYNTHETIC_U")
PAYMENT_COLUMNS = ("BENEFICIARY", "PAYER", "PAY_AMT", "PAY_CNT")
COMPANY_FILE = "company.csv"
BRANCHES_FILE = "branches.csv"
PAYMENTS_FILE = "payments.csv"


class UserTablesError(ValueError):
    """Понятная ошибка разбора таблиц клиента (файл + номер строки + поле)."""


def _rows(path: Path, required: tuple[str, ...]) -> list[tuple[int, dict[str, str]]]:
    """Читает CSV с «;», учитывая BOM, кавычки и переводы строк внутри кавычек.
    Возвращает [(номер строки в файле, dict)] с уже обрезанными значениями."""
    if not path.exists():
        raise UserTablesError(f"файл не найден: {path}")
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=";", quotechar='"')
    out: list[tuple[int, dict[str, str]]] = []
    header: list[str] | None = None
    for lineno, row in enumerate(reader, 1):
        if not any(c.strip() for c in row):
            continue
        if header is None:
            header = [c.strip().lstrip("\ufeff") for c in row]
            missing = [c for c in required if c not in header]
            if missing:
                raise UserTablesError(f"{path.name}: в заголовке нет колонок {missing}; есть {header}")
            continue
        if len(row) > len(header):
            raise UserTablesError(
                f"{path.name}, строка {lineno}: {len(row)} значений при {len(header)} колонках "
                f"(проверьте кавычки и разделитель «;»)")
        rec = {h: (row[i].strip() if i < len(row) else "") for i, h in enumerate(header)}
        out.append((lineno, rec))
    if header is None:
        raise UserTablesError(f"{path.name}: файл пуст")
    return out


def _empty(v: str | None) -> str | None:
    return None if v is None or v.strip() in ("", "NULL", "null", "None", "nan") else v.strip()


def load_company(path: Path) -> Company:
    rows = _rows(path, ("SYNTHETIC_U",))
    if len(rows) > 1:
        raise UserTablesError(f"{path.name}: ожидается один клиент, найдено строк: {len(rows)}")
    lineno, rec = rows[0]
    try:
        return Company.model_validate({k: _empty(v) for k, v in rec.items()})
    except ValidationError as e:
        fields = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()[:5])
        raise UserTablesError(f"{path.name}, строка {lineno}: {fields}") from e


def load_branches(path: Path, client_id: str) -> list[Branch]:
    rows = _rows(path, BRANCH_COLUMNS)
    out: list[Branch] = []
    for lineno, rec in rows:
        if (rec.get("SYNTHETIC_U") or "").strip() not in ("", client_id):
            continue                      # филиал другого клиента
        try:
            out.append(Branch(synthetic_f=rec["SYNTHETIC_F"], city=_empty(rec.get("CITY_NAME")),
                              rc=_empty(rec.get("RC_NAME"))))
        except ValidationError as e:
            raise UserTablesError(f"{path.name}, строка {lineno}: {e.errors()[0]['msg']}") from e
    if not out:
        log.warning("%s: нет филиалов клиента — профиль строится без них", path.name)
    return out


def load_payments(path: Path, client_id: str, settings: Settings) -> PaymentProfile:
    rows = _rows(path, PAYMENT_COLUMNS)
    cfg = settings.payments
    by_cp: dict[str, dict] = {}
    total = 0.0
    total_cnt = 0
    skipped = 0
    for lineno, rec in rows:
        try:
            amount = float((rec.get("PAY_AMT") or "0").replace(",", "."))
            cnt = int(float((rec.get("PAY_CNT") or "0").replace(",", ".")))
        except ValueError as e:
            raise UserTablesError(f"{path.name}, строка {lineno}: PAY_AMT/PAY_CNT не числа") from e
        payer, benef = rec.get("PAYER", "").strip(), rec.get("BENEFICIARY", "").strip()
        if payer == client_id:
            cp, role = benef, "supplier"       # клиент платит контрагенту
        elif benef == client_id:
            cp, role = payer, "client"         # контрагент платит клиенту
        else:
            skipped += 1                        # платёж между третьими лицами: к профилю не относится
            continue
        if cnt < cfg.min_payments:
            continue
        agg = by_cp.setdefault(cp, {"role": role, "amount": 0.0, "payments": 0})
        agg["amount"] += amount
        agg["payments"] += cnt
        total += amount
        total_cnt += cnt
    if skipped:
        log.warning("%s: пропущено строк без участия клиента: %d", path.name, skipped)
    if not by_cp:
        log.warning("%s: платежей клиента нет — профиль строится без платёжного блока", path.name)
        return PaymentProfile(total_amount=0.0, total_payments=0, top=[], skipped_rows=skipped)
    top = sorted(by_cp.values(), key=lambda a: a["amount"], reverse=True)[: cfg.top_n]
    return PaymentProfile(
        total_amount=round(total, 2), total_payments=total_cnt, skipped_rows=skipped,
        top=[Counterparty(role=a["role"], share=round(a["amount"] / total, cfg.share_round),
                          payments=a["payments"]) for a in top])


def load_user(csv_dir: str | Path, settings: Settings) -> UserProfile:
    """Читает три CSV из каталога. company.csv обязателен, branches/payments — по возможности."""
    d = Path(csv_dir)
    company = load_company(d / COMPANY_FILE)
    branches = load_branches(d / BRANCHES_FILE, company.SYNTHETIC_U) if (d / BRANCHES_FILE).exists() else []
    payments = (load_payments(d / PAYMENTS_FILE, company.SYNTHETIC_U, settings)
                if (d / PAYMENTS_FILE).exists() else PaymentProfile())
    if not (d / BRANCHES_FILE).exists():
        log.warning("нет %s — профиль без филиалов", BRANCHES_FILE)
    if not (d / PAYMENTS_FILE).exists():
        log.warning("нет %s — профиль без платёжного блока", PAYMENTS_FILE)
    return UserProfile(company=company, branches=branches, payments=payments)


# ───────────────────────── Текст для LLM ─────────────────────────

def payment_summary(user: UserProfile) -> list[str]:
    """Формулировки без идентификаторов: роли, доли, число платежей."""
    out: list[str] = []
    for cp in user.payments.top:
        kind = "поставщик" if cp.role == "supplier" else "клиент"
        out.append(f"крупный {kind}: доля оборота {cp.share:.2f}, платежей: {cp.payments}")
    return out


def build_user_summary(user: UserProfile) -> str:
    """2-4 предложения о клиенте для промпта. Без идентификаторов и сумм до рубля."""
    from company_profile import build_summary  # локальный импорт: profile использует схожие хелперы

    c = user.company
    parts: list[str] = []

    industry = c.MAINOKVED_NAME or ""
    if industry:
        s = f"Клиент работает в сфере: {industry}"
        if c.MAINOKVED_CODE:
            s += f" (ОКВЭД {c.MAINOKVED_CODE})"
        parts.append(s + ".")
    elif c.MAINOKVED_CODE:
        parts.append(f"Основной код ОКВЭД клиента: {c.MAINOKVED_CODE}.")

    loc = ", ".join(x for x in (c.CITY, c.REGION) if x)
    facts = [f"расположение: {loc}"] if loc else []
    if c.AMOUNT_WORKERS_FNS_GRADATION or c.AMOUNT_WORKERS_SPARK_GRADATION:
        facts.append("сотрудников: " + (c.AMOUNT_WORKERS_FNS_GRADATION or c.AMOUNT_WORKERS_SPARK_GRADATION))
    if c.COMPANY_AGE_YEARS_GRADATION:
        facts.append(f"возраст: {c.COMPANY_AGE_YEARS_GRADATION} лет")
    if c.ECO_MARK_LABEL:
        facts.append(f"стадия: {c.ECO_MARK_LABEL}")
    cities = [b.city for b in user.branches if b.city]
    if cities:
        uniq = list(dict.fromkeys(cities))
        facts.append(f"филиалы: {len(uniq)} в городах " + ", ".join(uniq[:5]))
    if facts:
        joined = "; ".join(facts)
        parts.append(joined[0].upper() + joined[1:] + ".")

    extra: list[str] = []
    if (c.FTS_FLAG or 0) >= 1.0:
        extra.append("внешнеторговая деятельность" + (f" ({c.FTS_COUNTRY_NAME})" if c.FTS_COUNTRY_NAME else ""))
    pays = payment_summary(user)
    if pays:
        extra.append("расчёты: " + "; ".join(pays))
    if extra:
        parts.append("Дополнительно: " + "; ".join(extra) + ".")

    return " ".join(parts) if parts else (f"Данных о клиенте мало. {build_summary}")


def topics_for_log(topics: list[Topic]) -> str:
    return ", ".join(f"{t.id}:{t.text}" for t in topics)
