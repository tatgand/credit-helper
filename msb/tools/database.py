import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path

from .models import Application, Loan, Profile

PROFILE = """
    SELECT legal_form, industry, registration_date, annual_revenue, current_debt_load,
           has_account_in_bank, account_open_date, okved_main, avg_monthly_turnover,
           has_payroll_project, has_active_overdue
    FROM clients WHERE client_id = ?
"""

PRODUCT_CODES = """
    SELECT DISTINCT product_code FROM credit_products WHERE client_id = ? ORDER BY product_code
"""

APPLICATION = """
    SELECT application_id, product_code, application_date, status, decision_date,
           amount_requested, term_requested_months, decision_reason_category
    FROM applications WHERE client_id = ?
"""
APPLICATIONS = APPLICATION + " ORDER BY application_date DESC, application_id DESC"
APPLICATION_BY_ID = APPLICATION + " AND application_id = ?"

LOAN = """
    SELECT contract_id, product_code, product_name, contract_date, amount_initial,
           principal_outstanding, interest_rate, term_months, months_passed,
           next_payment_date, next_payment_amount, payment_schedule_type, overdue_days,
           overdue_amount, collateral_type, is_restructured, restructuring_count
    FROM credit_products WHERE client_id = ?
"""
LOANS = LOAN + " ORDER BY contract_id"
LOAN_BY_ID = LOAN + " AND contract_id = ?"


@contextmanager
def open_snapshot(path: Path) -> Iterator[sqlite3.Connection]:
    uri = path.resolve().as_uri() + "?mode=ro"

    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only = ON")
        db.execute("BEGIN")

        yield db


def snapshot_date(db: sqlite3.Connection) -> date:
    row = db.execute(
        "SELECT value FROM generation_metadata WHERE key = 'today'"
    ).fetchone()

    if row is None:
        raise ValueError("Нет даты среза")

    return _date(row["value"])


def _date(value: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
    ):
        raise ValueError("Некорректная дата в базе")

    return date.fromisoformat(value)


def _optional_date(value: str | None) -> date | None:
    return None if value is None else _date(value)


def _flag(value: int) -> bool:
    if value not in (0, 1):
        raise ValueError("Ожидался признак 0 или 1")
    return bool(value)


def profile_from_row(row: sqlite3.Row, as_of: date, codes: tuple[str, ...]) -> Profile:
    return Profile(
        as_of=as_of,
        legal_form=row["legal_form"],
        industry=row["industry"],
        registration_date=_date(row["registration_date"]),
        annual_revenue=row["annual_revenue"],
        current_debt_load=row["current_debt_load"],
        has_account_in_bank=_flag(row["has_account_in_bank"]),
        account_open_date=_optional_date(row["account_open_date"]),
        okved_main=row["okved_main"],
        avg_monthly_turnover=row["avg_monthly_turnover"],
        has_payroll_project=_flag(row["has_payroll_project"]),
        has_active_overdue=_flag(row["has_active_overdue"]),
        product_codes=codes,
    )


def application_from_row(row: sqlite3.Row, as_of: date) -> Application:
    return Application(
        as_of=as_of,
        application_id=row["application_id"],
        product_code=row["product_code"],
        application_date=_date(row["application_date"]),
        status=row["status"],
        decision_date=_optional_date(row["decision_date"]),
        amount_requested=row["amount_requested"],
        term_requested_months=row["term_requested_months"],
        decision_reason_category=row["decision_reason_category"],
    )


def loan_from_row(row: sqlite3.Row, as_of: date) -> Loan:
    return Loan(
        as_of=as_of,
        contract_id=row["contract_id"],
        product_code=row["product_code"],
        product_name=row["product_name"],
        contract_date=_date(row["contract_date"]),
        amount_initial=row["amount_initial"],
        principal_outstanding=row["principal_outstanding"],
        interest_rate=Decimal(str(row["interest_rate"])),
        term_months=row["term_months"],
        months_passed=row["months_passed"],
        next_payment_date=_optional_date(row["next_payment_date"]),
        next_payment_amount=row["next_payment_amount"],
        payment_schedule_type=row["payment_schedule_type"],
        overdue_days=row["overdue_days"],
        overdue_amount=row["overdue_amount"],
        collateral_type=row["collateral_type"],
        is_restructured=_flag(row["is_restructured"]),
        restructuring_count=row["restructuring_count"],
    )
