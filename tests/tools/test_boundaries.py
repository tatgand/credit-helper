import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from fractions import Fraction

from msb.tools import RepaymentRequest, calculate_repayment
from msb.tools.parsing import parse_repayment

from .test_repayment import BASE, FULL, INVESTMENT


class BoundaryTests(unittest.TestCase):
    def test_non_ruble_and_ambiguous_units(self) -> None:
        for text in (
            "ЧДП 100000 USD",
            "ЧДП 100 тыс. EUR",
            "Внести 50000 копеек",
            "ЧДП 50000–60000",
            "ЧДП 50000,005 руб.",
            "ЧДП 50000 или 60000",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                request = parse_repayment(text, BASE.as_of)
                calculate_repayment(BASE, request)

    def test_unrecognized_dates_are_not_today(self) -> None:
        for text in (
            "Полное погашение в пятницу",
            "Погасить через две недели",
            "Погасить в следующем месяце",
            "Погасить 30.02.2026",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_repayment(text, BASE.as_of)

    def test_large_amount_fails_cleanly(self) -> None:
        with self.assertRaises(ValueError):
            calculate_repayment(
                BASE, RepaymentRequest(partial=True, amount=Decimal("1e100"))
            )

    def test_nonfinite_rate(self) -> None:
        for rate in ("NaN", "Infinity", "-1"):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                calculate_repayment(replace(BASE, interest_rate=Decimal(rate)), FULL)

    def test_interest_against_integer_arithmetic(self) -> None:
        for balance in (365, 99_999, 3_000_001, 35_000_000):
            for basis_points in (0, 50, 1850, 1999):
                for days in (1, 7, 30, 31):
                    rate = Decimal(basis_points) / 100
                    loan = replace(
                        BASE, principal_outstanding=balance, interest_rate=rate
                    )
                    last = date.fromordinal(loan.as_of.toordinal() - days + 1)

                    quote = calculate_repayment(
                        loan, RepaymentRequest(last_payment_date=last)
                    )

                    cents = Fraction(balance * basis_points * days, 36500)
                    rounded = int(cents + Fraction(1, 2))

                    self.assertEqual(quote.interest * 100, rounded)
                    self.assertEqual(quote.total * 100, balance * 100 + rounded)

    def test_exact_fee_floor_to_kopeck(self) -> None:
        for amount, fee in (
            ("2499999.99", "25000"),
            ("2500000.49", "25000"),
            ("2500000.50", "25000.01"),
        ):
            request = RepaymentRequest(partial=True, amount=Decimal(amount))

            self.assertEqual(
                calculate_repayment(INVESTMENT, request).commission, Decimal(fee)
            )

    def test_no_fixed_interest_for_overdraft(self) -> None:
        overdraft = replace(BASE, product_code="BUSINESS_LIMIT", next_payment_amount=0)

        quote = calculate_repayment(
            overdraft, RepaymentRequest(last_payment_date=BASE.as_of)
        )

        self.assertIsNone(quote.total)
        self.assertIsNone(quote.interest)
