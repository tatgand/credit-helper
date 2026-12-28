import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from sqlite3 import Connection

from ..contracts import DATA
from . import database
from .models import Application, Loan, Profile, get_next_payment


class SQLiteBank:
    def __init__(self, path: Path = DATA / "clients/clients.sqlite") -> None:
        self.path = Path(path)

    def get_snapshot_date(self) -> date:
        with database.open_snapshot(self.path) as db:
            return database.snapshot_date(db)

    @contextmanager
    def _session(self, client_id: str) -> Iterator[tuple[Connection, date]]:
        if not isinstance(client_id, str) or not re.fullmatch(r"C-[0-9]{6}", client_id):
            raise ValueError("Некорректный идентификатор клиента")

        with database.open_snapshot(self.path) as db:
            yield db, database.snapshot_date(db)

    def get_client_profile(self, client_id: str) -> Profile | None:
        with self._session(client_id) as (db, as_of):
            row = db.execute(database.PROFILE, (client_id,)).fetchone()
            if row is None:
                return None

            products = db.execute(database.PRODUCT_CODES, (client_id,))
            return database.profile_from_row(
                row, as_of, tuple(p["product_code"] for p in products)
            )

    def list_applications(self, client_id: str) -> list[Application]:
        with self._session(client_id) as (db, as_of):
            rows = db.execute(database.APPLICATIONS, (client_id,))
            return [database.application_from_row(row, as_of) for row in rows]

    def get_application_details(
        self, client_id: str, application_id: str
    ) -> Application | None:
        with self._session(client_id) as (db, as_of):
            row = db.execute(
                database.APPLICATION_BY_ID, (client_id, application_id)
            ).fetchone()

            return (
                database.application_from_row(row, as_of) if row is not None else None
            )

    def list_loans(self, client_id: str) -> list[Loan]:
        with self._session(client_id) as (db, as_of):
            rows = db.execute(database.LOANS, (client_id,))
            return [database.loan_from_row(row, as_of) for row in rows]

    def get_loan_details(self, client_id: str, contract_id: str) -> Loan | None:
        with self._session(client_id) as (db, as_of):
            row = db.execute(database.LOAN_BY_ID, (client_id, contract_id)).fetchone()
            return database.loan_from_row(row, as_of) if row is not None else None

    def read(self, client_id: str, kind: str) -> list[dict]:
        if kind == "profile":
            profile = self.get_client_profile(client_id)
            return [_profile_facts(profile)] if profile else []

        if kind == "application":
            return [
                _application_facts(item) for item in self.list_applications(client_id)
            ]

        if kind == "loan":
            return [loan_facts(loan) for loan in self.list_loans(client_id)]

        raise ValueError("Неизвестный вид данных")


def _profile_facts(profile: Profile) -> dict:
    return {
        "as_of": profile.as_of.isoformat(),
        "legal_form": profile.legal_form,
        "industry": profile.industry,
        "registration_date": profile.registration_date.isoformat(),
        "annual_revenue": profile.annual_revenue,
        "current_debt_load": profile.current_debt_load,
        "has_account_in_bank": int(profile.has_account_in_bank),
        "account_open_date": (
            profile.account_open_date.isoformat() if profile.account_open_date else None
        ),
    }


def _application_facts(item: Application) -> dict:
    return {
        "as_of": item.as_of.isoformat(),
        "product_code": item.product_code,
        "application_date": item.application_date.isoformat(),
        "status": item.status,
        "decision_date": item.decision_date.isoformat() if item.decision_date else None,
    }


def loan_facts(loan: Loan) -> dict:
    payment = get_next_payment(loan)
    return {
        "as_of": loan.as_of.isoformat(),
        "product_name": loan.product_name,
        "principal_outstanding": loan.principal_outstanding,
        "interest_rate": float(loan.interest_rate),
        "months_passed": loan.months_passed,
        "next_payment_date": payment.due_date.isoformat() if payment else None,
        "next_payment_amount": payment.amount if payment else None,
        "overdue_days": loan.overdue_days,
        "overdue_amount": loan.overdue_amount,
    }
