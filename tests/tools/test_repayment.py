import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal

from msb.tools import RepaymentRequest, calculate_repayment
from msb.tools.models import Loan
from msb.tools.policies import six_month_anniversary

BASE = Loan(
    as_of=date(2026, 5, 14),
    contract_id="K-1",
    product_code="BUSINESS_OBOROT",
    product_name="Бизнес-Оборот",
    contract_date=date(2025, 8, 14),
    amount_initial=5_000_000,
    principal_outstanding=3_000_000,
    interest_rate=Decimal("18.5"),
    term_months=24,
    months_passed=9,
    next_payment_date=date(2026, 5, 22),
    next_payment_amount=245_000,
    payment_schedule_type="annuity",
    overdue_days=0,
    overdue_amount=0,
    collateral_type="none",
    is_restructured=False,
    restructuring_count=0,
)

INVESTMENT = replace(
    BASE,
    product_code="BUSINESS_RAZVITIE",
    product_name="Бизнес-Развитие",
    contract_date=date(2026, 2, 14),
    months_passed=3,
    amount_initial=15_000_000,
    principal_outstanding=14_200_000,
    interest_rate=Decimal("19.5"),
)

FULL = RepaymentRequest()


def partial(amount: str) -> RepaymentRequest:
    return RepaymentRequest(partial=True, amount=Decimal(amount))


class RepaymentTests(unittest.TestCase):
    def test_full_estimate(self) -> None:
        quote = calculate_repayment(BASE, FULL)

        self.assertEqual(quote.principal, 3_000_000)
        self.assertEqual(quote.interest, Decimal("45616.44"))
        self.assertEqual(quote.total, Decimal("3045616.44"))
        self.assertEqual(quote.commission, 0)
        self.assertEqual(quote.days, 30)

        self.assertTrue(quote.is_estimate)
        self.assertIn("8", quote.references)
        self.assertIn("30", quote.assumptions[0])

    def test_partial_interest_uses_full_outstanding(self) -> None:
        loan = replace(BASE, principal_outstanding=800_000, interest_rate=Decimal(19))

        quote = calculate_repayment(loan, partial("200000"))

        self.assertEqual(quote.principal, 200_000)
        self.assertEqual(quote.interest, Decimal("12493.15"))
        self.assertEqual(quote.total, Decimal("212493.15"))
        self.assertIn("5.2", quote.references)

    def test_inclusive_dates_and_other_charges(self) -> None:
        request = RepaymentRequest(
            last_payment_date=date(2026, 5, 12),
            execution_date=date(2026, 5, 16),
            other_charges=Decimal("27.15"),
        )

        quote = calculate_repayment(BASE, request)

        self.assertEqual(quote.days, 5)
        self.assertEqual(quote.interest, Decimal("7602.74"))
        self.assertEqual(quote.total, Decimal("3007629.89"))

    def test_half_kopeck_rounds_up(self) -> None:
        loan = replace(BASE, principal_outstanding=365, interest_rate=Decimal("0.5"))
        request = RepaymentRequest(last_payment_date=BASE.as_of)

        self.assertEqual(calculate_repayment(loan, request).interest, Decimal("0.01"))

    def test_bound_estimate_by_issue_date_and_include_future_days(self) -> None:
        recent = replace(BASE, contract_date=date(2026, 5, 13))
        request = RepaymentRequest(execution_date=date(2026, 5, 16))

        quote = calculate_repayment(recent, request)

        self.assertEqual(quote.days, 4)
        self.assertNotIn("8", quote.references)

    def test_minimum_by_product(self) -> None:
        minima = {
            "OBOROT": 50_000,
            "RAZVITIE": 200_000,
            "START": 30_000,
            "PEREZAGRUZKA": 100_000,
        }

        for product, minimum in minima.items():
            loan = replace(BASE, product_code="BUSINESS_" + product)
            for margin in ("-0.01", "0", "0.01"):
                with self.subTest(product=product, margin=margin):
                    amount = minimum + Decimal(margin)

                    quote = calculate_repayment(loan, partial(str(amount)))

                    self.assertEqual(quote.total is not None, amount >= minimum)
                    self.assertEqual(bool(quote.clarification), amount < minimum)

    def test_investment_full_and_partial(self) -> None:
        quote = calculate_repayment(INVESTMENT, FULL)

        self.assertEqual(quote.commission, 284_000)
        self.assertEqual(quote.total, Decimal("14711589.04"))
        self.assertEqual(quote.notice_days, 10)
        self.assertIn("7.1", quote.references)

        for amount, expected in (
            ("200000", "25000"),
            ("2500000", "25000"),
            ("3000000.50", "30000.01"),
        ):
            part = calculate_repayment(INVESTMENT, partial(amount))

            self.assertEqual(part.commission, Decimal(expected))
            self.assertEqual(part.minimum_wait_days, 10)
            self.assertEqual(part.notice_days, 0)
            self.assertIn("4.2.3", part.references)

    def test_full_fee_floor(self) -> None:
        for debt, fee in ((500_000, 50_000), (2_500_000, 50_000), (2_600_000, 52_000)):
            loan = replace(INVESTMENT, principal_outstanding=debt)

            self.assertEqual(calculate_repayment(loan, FULL).commission, fee)

    def test_six_month_boundary_uses_execution_date(self) -> None:
        loan = replace(INVESTMENT, contract_date=date(2025, 11, 15), months_passed=5)

        for day, fee in ((14, 284000), (15, 0), (16, 0)):
            request = RepaymentRequest(execution_date=date(2026, 5, day))

            quote = calculate_repayment(loan, request)

            self.assertEqual(quote.commission, fee)
            self.assertEqual(quote.notice_days, 10 if fee else 0)
        self.assertEqual(six_month_anniversary(date(2023, 8, 31)), date(2024, 2, 29))
        self.assertEqual(six_month_anniversary(date(2025, 8, 31)), date(2026, 2, 28))

    def test_partial_fee_ends_after_six_months(self) -> None:
        loan = replace(INVESTMENT, contract_date=date(2025, 11, 14))

        quote = calculate_repayment(loan, partial("3000000"))

        self.assertEqual(quote.commission, 0)
        self.assertEqual(quote.minimum_wait_days, 0)

    def test_signature_threshold(self) -> None:
        self.assertNotIn(
            "7.1", calculate_repayment(INVESTMENT, partial("5000000")).references
        )

        above = calculate_repayment(INVESTMENT, partial("5000000.01"))
        self.assertIn("7.1", above.references)

    def test_start_repayment_and_shortening(self) -> None:
        loan = replace(INVESTMENT, product_code="BUSINESS_START")

        quote = calculate_repayment(loan, FULL)

        self.assertEqual(quote.commission, 0)
        self.assertIn("Рефинансирование", " ".join(quote.restrictions))

        request = replace(partial("50000"), shorten_term=True)
        self.assertIsNone(calculate_repayment(loan, request).total)
        self.assertIsNotNone(calculate_repayment(BASE, request).total)

    def test_no_total_when_data_insufficient(self) -> None:
        for loan, section in (
            (replace(BASE, is_restructured=True), "6.3"),
            (replace(BASE, product_code="BUSINESS_LIMIT"), "2.3"),
            (replace(BASE, product_code="UNKNOWN"), "2"),
            (replace(BASE, next_payment_date=BASE.as_of), "6.4"),
            (replace(BASE, overdue_days=2), "5.1"),
        ):
            with self.subTest(section=section):
                quote = calculate_repayment(loan, FULL)

                self.assertIsNone(quote.total)
                self.assertIn(section, quote.references)
                self.assertTrue(quote.clarification)

    def test_no_future_estimate_without_schedule(self) -> None:
        request = RepaymentRequest(execution_date=date(2026, 5, 15))

        quote = calculate_repayment(replace(BASE, next_payment_date=None), request)

        self.assertIn("6.4", quote.references)
        self.assertIsNone(quote.total)

    def test_requires_clarification(self) -> None:
        for request in (
            RepaymentRequest(partial=True),
            partial("0"),
            partial("3000000"),
            partial("3000001"),
            RepaymentRequest(exact=True),
            RepaymentRequest(execution_date=date(2026, 5, 23)),
        ):
            self.assertIsNone(calculate_repayment(BASE, request).total)

    def test_invalid_inputs(self) -> None:
        for request in (
            partial("-1"),
            partial("50000.001"),
            partial("Infinity"),
            partial("NaN"),
            RepaymentRequest(last_payment_date=date(2026, 5, 15)),
            RepaymentRequest(execution_date=date(2026, 5, 13)),
            RepaymentRequest(amount=Decimal(100000)),
        ):
            with self.assertRaises(ValueError):
                calculate_repayment(BASE, request)
