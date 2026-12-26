import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

from msb.tools import SQLiteBank, get_next_payment
from msb.tools.database import open_snapshot
from msb.tools.models import Payment

from .fixture import create_snapshot


class BankTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "база #1.sqlite"
        create_snapshot(self.path)

        self.bank = SQLiteBank(self.path)
        self.owner = "C-100001"
        self.other = "C-100002"

    def test_read_only_even_without_query_only_and_closes(self) -> None:
        with open_snapshot(self.path) as db:
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)

            db.execute("PRAGMA query_only = OFF")
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("CREATE TABLE forbidden (x)")

        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")

    def test_missing_database_does_not_create_file(self) -> None:
        missing = self.path.with_name("absent.sqlite")

        with self.assertRaises(sqlite3.OperationalError):
            SQLiteBank(missing).read(self.owner, "profile")

        self.assertFalse(missing.exists())

    def test_snapshot_date_required(self) -> None:
        self.assertEqual(self.bank.get_snapshot_date(), date(2026, 3, 1))

        for statement in (
            "UPDATE generation_metadata SET value='2026-02-30'",
            "DELETE FROM generation_metadata",
        ):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(statement)

            with self.assertRaises(ValueError):
                self.bank.read(self.owner, "loan")

    def test_invalid_owner_and_kind(self) -> None:
        for value in (
            "",
            "100001",
            "C-1234567",
            "C-100001' OR 1=1 --",
            "C-１２３４５６",
        ):
            with self.assertRaises(ValueError):
                self.bank.read(value, "profile")

        with self.assertRaises(ValueError):
            self.bank.read(self.owner, "SELECT * FROM clients")

    def test_missing_records(self) -> None:
        for kind in ("loan", "profile", "application"):
            self.assertEqual(self.bank.read("C-999999", kind), [])

    def test_profile_preserves_null_and_product_ownership(self) -> None:
        profile = self.bank.get_client_profile(self.other)

        self.assertEqual(profile.product_codes, ("BUSINESS_LIMIT",))
        self.assertIsNone(profile.account_open_date)
        self.assertIsNone(profile.avg_monthly_turnover)
        self.assertFalse(profile.has_account_in_bank)
        self.assertEqual(self.bank.read(self.owner, "profile")[0]["legal_form"], "ИП")

    def test_application_history_and_ownership(self) -> None:
        history = self.bank.list_applications(self.owner)

        self.assertEqual([app.application_id for app in history], ["Z-2", "Z-1"])
        self.assertIsNone(history[0].decision_date)
        self.assertEqual(
            self.bank.get_application_details(self.owner, "Z-1"), history[1]
        )

        self.assertIsNone(self.bank.get_application_details(self.other, "Z-1"))
        self.assertIsNone(self.bank.get_application_details(self.owner, "Z-3"))

    def test_contract_ownership(self) -> None:
        loans = self.bank.list_loans(self.owner)

        self.assertEqual([loan.contract_id for loan in loans], ["K-1", "K-2"])
        self.assertEqual(self.bank.get_loan_details(self.owner, "K-1"), loans[0])
        self.assertEqual(loans[0].interest_rate, Decimal("18.5"))
        self.assertTrue(loans[1].is_restructured)

        self.assertIsNone(self.bank.get_loan_details(self.other, "K-1"))
        self.assertIsNone(self.bank.get_loan_details(self.owner, "K-3"))
        self.assertIsNone(self.bank.get_loan_details(self.owner, "K-3' OR 1=1 --"))

    def test_payment_today_past_and_overdraft(self) -> None:
        current, past = self.bank.list_loans(self.owner)
        overdraft = self.bank.get_loan_details(self.other, "K-3")

        self.assertEqual(get_next_payment(current), Payment(date(2026, 3, 1), 43000))
        self.assertIsNone(get_next_payment(past))
        self.assertIsNone(get_next_payment(overdraft))
        self.assertEqual(
            self.bank.read(self.other, "loan")[0]["principal_outstanding"], 987654
        )

    def test_graph_facts_exclude_internal_fields(self) -> None:
        private = {
            "credit_score",
            "contact_phone",
            "notes",
            "client_id",
            "contract_id",
            "application_id",
            "decision_reason_category",
            "okved_main",
            "avg_monthly_turnover",
        }

        for kind in ("profile", "application", "loan"):
            for row in self.bank.read(self.owner, kind):
                self.assertEqual(row["as_of"], "2026-03-01")
                self.assertTrue(private.isdisjoint(row))
                self.assertNotIn("private", json.dumps(row))
