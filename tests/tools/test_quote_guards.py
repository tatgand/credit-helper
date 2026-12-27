import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

from msb.contracts import Model, Turn
from msb.graph import build_graph
from msb.handoff import Journal
from msb.tools import SQLiteBank
from msb.tools.parsing import parse_repayment
from msb.tools.quotes import prepare_repayment

from .test_repayment import BASE, INVESTMENT


class QuoteGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        self.bank = Mock(spec=SQLiteBank)
        self.bank.list_loans.return_value = [BASE]
        self.model = Mock(spec=Model)
        self.model.classify.return_value = "calculation"
        search = Mock()
        search.search.return_value = []

        journal = Journal(Path(tmp.name) / "journal.sqlite")
        self.graph = build_graph(search, self.bank, journal, self.model)

    def ask(self, text: str, previous: str = "") -> dict:
        history = (("client", previous),) if previous else ()
        turn = Turn(text, "mobile", "C-100001", history)
        return self.graph.invoke({"turn": turn})

    def test_unrelated_closure_skips_loan_lookup(self) -> None:
        for obj in ("счёт", "кредитную карту", "вклад"):
            with self.subTest(obj=obj):
                text = f"Сколько спишется, если закрою {obj}?"

                state = self.ask(text, "Какой остаток по кредиту?")

                self.assertNotIn("read:loan", state["trace"])
                self.assertNotIn("₽", state["answer"])
                self.assertEqual(
                    prepare_repayment(self.bank, "C-100001", text), ([], None)
                )

        self.bank.list_loans.assert_not_called()
        self.bank.read.assert_not_called()

    def test_different_loan_cannot_replace_requested_product(self) -> None:
        for name in (
            "инвест-кредита",
            "экспресс-кредита",
            "Бизнес-Развитие",
            "по инвестиционному кредиту",
            "инвестиционным кредитом",
        ):
            with self.subTest(name=name):
                state = self.ask(
                    f"Сколько нужно для полного досрочного погашения {name}?"
                )

                self.assertEqual(state["outcome"], "clarification")
                self.assertNotIn("₽", state["answer"])
                self.assertNotIn("ticket", state)

    def test_two_products_do_not_silently_select_one(self) -> None:
        result = self.ask("Сколько нужно для погашения Бизнес-Оборот и Бизнес-Старт?")

        self.assertEqual(result["outcome"], "clarification")
        self.assertNotIn("₽", result["answer"])
        self.bank.list_loans.assert_not_called()

    def test_alias_selects_only_investment_loan(self) -> None:
        self.bank.list_loans.return_value = [BASE, INVESTMENT]

        for name in ("инвест-кредит", "инвест кредит", "инвестиционный кредит"):
            with self.subTest(name=name):
                result = self.ask(f"Если закрою {name}, какая будет сумма?")
                self.assertEqual(
                    result["repayment"].principal, INVESTMENT.principal_outstanding
                )

    def test_loan_can_be_repaid_from_account(self) -> None:
        result = self.ask("Сколько нужно, если закрою кредит со счёта?")
        self.assertEqual(result["outcome"], "calculation")

    def test_invalid_parameters_stop_before_quote_or_handoff(self) -> None:
        for text, word in (
            ("Рассчитай полное досрочное погашение на конец месяца", "дат"),
            ("Сколько нужно для погашения на 20.05?", "дат"),
            (
                "Хочу внести досрочно 200 000 белорусских рублей. Сколько спишется?",
                "руб",
            ),
        ):
            with self.subTest(text=text):
                result = self.ask(text)

                self.assertEqual(result["outcome"], "clarification")
                self.assertIn(word, result["answer"])
                self.assertNotIn("₽", result["answer"])
                self.assertNotIn("ticket", result)

    def test_unsupported_date_requires_explicit_day(self) -> None:
        for value in (
            "к концу недели",
            "на конец года",
            "на начало июня",
            "20/05/2026",
            "20.05",
            "на 20-е",
        ):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "дат"):
                parse_repayment("Полное погашение " + value, BASE.as_of)

    def test_currency_must_be_unambiguous(self) -> None:
        for value in (
            "200000 BYN",
            "200 тыс. CHF",
            "200 000 белорусских рублей",
            "BYN 200000",
            "в белорусских рублях 200000",
            "200 тыс. в BYN",
            "200 тыс. в белорусских рублях",
        ):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "руб"):
                parse_repayment("ЧДП " + value, BASE.as_of)

    def test_last_payment_is_separate_from_currency(self) -> None:
        text = (
            "Рассчитай частичное досрочное погашение на 18.05.2026, "
            "взнос 200 тысяч, последний платёж был 30.04.2026"
        )

        state = self.ask(text)

        self.assertEqual(state["outcome"], "calculation")
        quote = state["repayment"]
        self.assertEqual(quote.execution_date.isoformat(), "2026-05-18")
        self.assertEqual(quote.principal, Decimal(200000))
        self.assertEqual(quote.days, 19)

        with self.assertRaisesRegex(ValueError, "руб"):
            parse_repayment(text.replace("тысяч", "тысяч BYN"), BASE.as_of)

    def test_valid_rubles_and_dates(self) -> None:
        for value in (
            "200000 RUB",
            "200000 российских рублей",
            "0.20 млн рублей",
            "200 тыс. ₽",
            "200 000 рублей РФ",
            "0.2 млн руб.",
            "200000",
        ):
            with self.subTest(value=value):
                req = parse_repayment(f"ЧДП {value} на 18.05.2026", BASE.as_of)

                self.assertEqual(req.amount, Decimal(200000))
                self.assertEqual(req.execution_date.isoformat(), "2026-05-18")
