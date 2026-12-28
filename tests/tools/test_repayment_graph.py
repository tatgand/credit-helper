import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

from msb.contracts import Turn
from msb.graph import build_graph
from msb.handoff import Journal
from msb.tools import SQLiteBank
from msb.tools.parsing import parse_repayment

from .fixture import create_snapshot

TODAY = date(2026, 5, 14)


class RepaymentParsingTests(unittest.TestCase):
    def test_scales_and_formats(self) -> None:
        for text, value in (
            ("внесу 200 тысяч", "200000"),
            ("внести 1 миллион", "1000000"),
            ("частично 0,25 млн ₽", "250000"),
            ("ЧДП 200 000,50 руб.", "200000.50"),
            ("внести 120 тыс.", "120000"),
        ):
            with self.subTest(text=text):
                request = parse_repayment(text, TODAY)

                self.assertTrue(request.partial)
                self.assertEqual(request.amount, Decimal(value))

    def test_dates_are_not_amounts(self) -> None:
        text = "Полное погашение на 2026-05-17, последний платёж был 30.04.2026"

        request = parse_repayment(text, TODAY)

        self.assertEqual(request.execution_date, date(2026, 5, 17))
        self.assertEqual(request.last_payment_date, date(2026, 4, 30))
        self.assertIsNone(request.amount)
        self.assertFalse(request.partial)

    def test_relative_dates_use_snapshot(self) -> None:
        for when, day in (("сегодня", 14), ("завтра", 15), ("через 5 дней", 19)):
            request = parse_repayment("Внесу 50000 " + when, TODAY)

            self.assertEqual(request.execution_date, date(2026, 5, day))
            self.assertEqual(request.amount, 50000)

    def test_ambiguous_request(self) -> None:
        for text in (
            "ЧДП на 31.02.2026",
            "Погасить полностью через неделю",
            "Хочу внести 100 или 200 тысяч",
            "Внести 50000 долларов",
            "Закрою полностью или частично",
            "Погашение на 01.06.2026 или 02.06.2026",
            "Внести 100 000 под 20%",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_repayment(text, TODAY)


class RepaymentGraphTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        path = root / "synthetic.sqlite"
        create_snapshot(path)

        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "UPDATE credit_products SET next_payment_date='2026-03-20' WHERE contract_id='K-1'"
            )

        self.bank = SQLiteBank(path)
        self.journal = Journal(root / "journal.sqlite")
        self.search = Mock()
        self.search.search.return_value = []
        self.graph = build_graph(self.search, self.bank, self.journal)

    def ask(self, text: str, history: tuple = ()) -> dict:
        return self.graph.invoke({"turn": Turn(text, "mobile", "C-100001", history)})

    def test_single_lookup_and_no_internal_fields(self) -> None:
        model = Mock()
        graph = build_graph(self.search, self.bank, self.journal, model)
        turn = Turn(
            "Сколько нужно для полного погашения Бизнес-Старт?", "mobile", "C-100001"
        )

        state = graph.invoke({"turn": turn})

        self.assertEqual(state["outcome"], "calculation")
        self.assertEqual(state["repayment"].total, Decimal("304561.64"))
        self.assertIn("304 561,64", state["answer"])
        self.assertIn("30", state["answer"])
        self.assertIn("Оценка", state["answer"])
        self.assertNotIn("K-1", repr(state))

        self.assertEqual(state["trace"].count("read:loan"), 1)
        model.respond.assert_not_called()

    def test_sales_after_calculation(self) -> None:
        state = self.ask(
            "Хочу 50 тысяч внести как ЧДП по Бизнес-Старт. Сколько спишется?"
        )

        self.assertEqual(state["ticket"]["destination"], "manager")
        self.assertIn("54 561,64", state["answer"])
        self.assertEqual(state["trace"].count("read:loan"), 1)
        self.assertLess(
            state["trace"].index("respond"), state["trace"].index("handoff")
        )

    def test_clarify_before_handoff(self) -> None:
        state = self.ask(
            "Хочу внести 5 тысяч в досрочное погашение Бизнес-Старт. Сколько нужно?"
        )

        self.assertEqual(state["outcome"], "clarification")
        self.assertNotIn("ticket", state)
        self.assertIn("30 000", state["answer"])

    def test_no_total_for_exact_amount(self) -> None:
        state = self.ask("Рассчитай точную сумму досрочного погашения Бизнес-Старт")

        self.assertIsNone(state["repayment"].total)
        self.assertEqual(state["outcome"], "clarification")
        self.assertIn("интернет-банке", state["answer"])

    def test_follow_up_partial_does_not_repeat_full_repayment(self) -> None:
        history = (("client", "Сколько нужно для полного погашения?"),)

        state = self.ask("Если внесу 50 тысяч по Бизнес-Старт, что изменится?", history)

        self.assertEqual(state["outcome"], "info")
        self.assertTrue(state["repayment"].partial)
        self.assertNotIn("ticket", state)

    def test_full_amount_with_deposit_verb(self) -> None:
        state = self.ask(
            "Сколько внести для полного досрочного погашения Бизнес-Старт?"
        )

        self.assertFalse(state["repayment"].partial)
        self.assertEqual(state["outcome"], "calculation")

    def test_no_handoff_for_unmatched_product(self) -> None:
        state = self.ask("Хочу погасить Бизнес-Лимит досрочно. Сколько нужно?")

        self.assertNotIn("ticket", state)
        self.assertEqual(state["outcome"], "clarification")

    def test_intent_survives_wait_and_exact_amount_questions(self) -> None:
        for question in (
            "Сколько дней ждать?",
            "Через сколько дней это возможно?",
            "Когда можно это сделать?",
            "Назовите точную сумму.",
        ):
            with self.subTest(question=question):
                state = self.ask("Хочу досрочно погасить Бизнес-Старт. " + question)

                self.assertEqual(state["trace"].count("handoff"), 1)
                self.assertEqual(state["ticket"]["destination"], "manager")
                self.assertNotIn("₽", state["answer"])

    def test_general_timing_and_cancelled_intent_do_not_transfer(self) -> None:
        for text in (
            "Через сколько дней можно досрочно погасить кредит?",
            "Хочу узнать, через сколько дней можно оформить досрочное погашение?",
            "Хочу оформить досрочное погашение. Передумал. Сколько дней ждать?",
        ):
            with self.subTest(text=text):
                state = self.ask(text)

                self.assertEqual(state["route"], "info")
                self.assertNotIn("ticket", state)
                self.assertNotIn("read:loan", state["trace"])

    def test_product_and_reapplication_queries_do_not_transfer(self) -> None:
        for text in (
            "Мне нужен кредит на оборудование. Что у вас есть?",
            "Хочу подать заявку после отказа. Через сколько дней можно?",
        ):
            with self.subTest(text=text):
                state = self.ask(text)

                self.assertNotIn("ticket", state)
                self.assertNotIn("handoff", state["trace"])

    def test_exact_quote_still_requires_a_single_contract(self) -> None:
        state = self.ask("Хочу досрочно погасить кредит. Назовите точную сумму.")

        self.assertEqual(state["outcome"], "clarification")
        self.assertNotIn("ticket", state)
        self.assertNotIn("₽", state["answer"])

    def test_frequency_uses_documents_only(self) -> None:
        for channel in ("mobile", "chat_site", "contact_center"):
            with self.subTest(channel=channel):
                text = "Сколько раз можно досрочно погасить кредит?"
                turn = Turn(text, channel, "C-100001")

                state = self.graph.invoke({"turn": turn})

                self.assertEqual(state["route"], "info")
                self.assertIn("retrieve", state["trace"])
                self.assertNotIn("read:loan", state["trace"])
                self.assertNotIn("ticket", state)

    def test_count_of_repayments_is_not_a_balance_query(self) -> None:
        for question in (
            "Сколько досрочных погашений можно сделать?",
            "Сколько частичных досрочных погашений разрешено в месяц?",
            "Как часто можно погашать кредит досрочно?",
        ):
            with self.subTest(question=question):
                state = self.ask(question)

                self.assertEqual(state["route"], "info")
                self.assertIn("retrieve", state["trace"])
                self.assertNotIn("read:loan", state["trace"])
                self.assertNotIn("₽", state["answer"])
                self.assertNotIn("ticket", state)

    def test_amount_reply_keeps_product_and_intent(self) -> None:
        first = (
            "Хочу оформить частичное досрочное погашение Бизнес-Старт. Сколько нужно?"
        )
        reply = self.ask(first)
        self.assertEqual(reply["outcome"], "clarification")
        self.assertNotIn("ticket", reply)

        history = (("client", first), ("assistant", reply["answer"]))
        for text in ("50 000 рублей", "Внесу 50 000 рублей", "Вношу 50 тысяч"):
            with self.subTest(text=text):
                state = self.ask(text, history)

                self.assertEqual(state["repayment"].principal, Decimal(50000))
                self.assertEqual(state["ticket"]["destination"], "manager")
                self.assertEqual(state["trace"].count("handoff"), 1)
                self.assertEqual(state["ticket"]["history"][-1]["text"], text)

    def test_amount_prompt_does_not_override_cancellation_or_topic_change(self) -> None:
        first = "Хочу оформить ЧДП по Бизнес-Старт. Сколько спишется?"
        reply = self.ask(first)
        self.assertIn("сумму частичного", reply["answer"])
        history = (("client", first), ("assistant", reply["answer"]))

        for text in (
            "Передумал, не внесу 50 000 рублей",
            "Лучше внесу 50 000 рублей на другой счёт",
            "Внесу 50 000 рублей, но оформлять не хочу",
        ):
            with self.subTest(text=text):
                state = self.ask(text, history)

                self.assertNotIn("ticket", state)
                self.assertNotIn("read:loan", state["trace"])

    def test_amount_does_not_revive_unrelated_intent(self) -> None:
        first = "Хочу оформить частичное досрочное погашение Бизнес-Старт."
        history = (("client", first), ("assistant", "Какой у вас доход?"))

        state = self.ask("50 000 рублей", history)

        self.assertNotIn("read:loan", state["trace"])
        self.assertNotIn("ticket", state)

    def test_general_notice_question_does_not_read_account(self) -> None:
        state = self.ask(
            "За сколько рабочих дней уведомить банк о досрочном погашении?"
        )

        self.assertNotIn("read:loan", state["trace"])
        self.assertEqual(state["route"], "info")

    def test_demand_from_bank_requires_branch_visit(self) -> None:
        state = self.ask(
            "По требованию банка сколько нужно для погашения Бизнес-Старт?"
        )

        self.assertIn("6.1", state["repayment"].references)
        self.assertIsNone(state["repayment"].total)
        self.assertIn("отделение", state["answer"])

    def test_partial_amount_without_explicit_keyword(self) -> None:
        state = self.ask("Хочу погасить досрочно 50 тысяч по Бизнес-Старт")

        self.assertEqual(state["repayment"].principal, 50000)
        self.assertEqual(state["ticket"]["destination"], "manager")

    def test_guest_no_read(self) -> None:
        state = self.graph.invoke(
            {"turn": Turn("Рассчитай ЧДП 60 тыс.", "chat_site", "C-100001")}
        )

        self.assertNotIn("read:loan", state["trace"])
        self.assertEqual(state["outcome"], "clarification")
