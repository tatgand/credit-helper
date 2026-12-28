import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from langchain_core.messages import AIMessage

from msb.contracts import Turn
from msb.giga import GigaModel
from msb.graph import build_graph
from msb.handoff import Journal
from msb.tools import SQLiteBank
from msb.tools.selection import select_records

from .fixture import create_snapshot


class GraphToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        path = root / "clients.sqlite"
        create_snapshot(path)

        self.bank = Mock(wraps=SQLiteBank(path))
        self.search = Mock()
        self.search.search.return_value = []
        self.journal = Journal(root / "journal.sqlite")
        self.graph = build_graph(self.search, self.bank, self.journal)

    def ask(self, text: str, channel: str = "mobile", owner: str = "C-100001") -> dict:
        return self.graph.invoke({"turn": Turn(text, channel, owner)})

    def test_guest_no_read_including_sales(self) -> None:
        for channel in ("chat_site", "contact_center"):
            for question in (
                "Где моя заявка?",
                "Хочу досрочно погасить кредит. Сколько надо?",
            ):
                state = self.ask(question, channel)

                self.assertEqual(state["outcome"], "clarification")
                self.assertIn("войдите", state["answer"])

            self.ask("Хочу оформить кредит", channel)
        self.bank.read.assert_not_called()

    def test_untrusted_owner_never_reaches_bank(self) -> None:
        state = self.ask("Какой остаток у C-100002?")

        self.assertEqual(state["route"], "security")
        self.bank.read.assert_not_called()

    def test_ambiguous_contract_before_payment_or_handoff(self) -> None:
        for text in (
            "Когда следующий платёж?",
            "Хочу досрочно погасить кредит. Сколько надо?",
        ):
            state = self.ask(text)

            self.assertEqual(state["outcome"], "clarification")
            self.assertNotIn("ticket", state)
            self.assertNotIn("43 000", state["answer"])

    def test_product_and_owner(self) -> None:
        answer = self.ask("Когда следующий платёж по Бизнес-Старт?", "chat_intern")[
            "answer"
        ]

        self.assertIn("01.03.2026", answer)
        self.assertIn("43 000", answer)

        other = self.ask("Какой остаток по Бизнес-Старт?", owner="C-100002")
        self.assertEqual(other["facts"], [])
        self.assertNotIn("300 000", other["answer"])

    def test_stale_payment_and_overdraft(self) -> None:
        past = self.ask("Когда следующий платёж по Бизнес-Оборот?")["answer"]

        self.assertNotIn("25.02.2026", past)
        self.assertIn("просрочка", past)

        limit = self.ask("Какой остаток по овердрафту?", owner="C-100002")["answer"]

        self.assertIn("987 654", limit)
        self.assertNotIn("Следующий платёж", limit)
        self.assertNotIn("просрочка", limit)
        self.assertNotIn("25 дн", limit)

    def test_status_reports_overdue_without_inventing_future_date(self) -> None:
        text = "Что у меня по кредиту Бизнес-Оборот, всё нормально?"

        answer = self.ask(text)["answer"]

        self.assertIn("20 000", answer)
        self.assertNotIn("25.02.2026", answer)

    def test_profile_account_question_does_not_send_revenue(self) -> None:
        model = Mock()
        model.classify.return_value = "profile"
        model.respond.return_value = "Счёт открыт."
        graph = build_graph(self.search, self.bank, self.journal, model)
        turn = Turn("Когда открыт мой счёт?", "chat_intern", "C-100001")

        graph.invoke({"turn": turn})

        facts = model.respond.call_args.args[-1]
        self.assertEqual(
            set(facts[0]), {"as_of", "has_account_in_bank", "account_open_date"}
        )

    def test_application_selection(self) -> None:
        self.assertIn("Принята", self.ask("Где моя заявка?")["answer"])
        self.assertIn("Отказана", self.ask("Статус заявки от 01.01.2025?")["answer"])
        self.assertIn("Отказана", self.ask("Статус заявки Бизнес-Старт?")["answer"])
        self.assertFalse(self.ask("Статус заявки от 2024-01-01?")["facts"])
        self.assertEqual(
            len(self.ask("Мне уже отказывали, когда повторно подать?")["facts"]), 2
        )

    def test_two_active_applications_remain_ambiguous(self) -> None:
        self.bank.read.return_value = [
            {"status": "Принята"},
            {"status": "На рассмотрении"},
        ]

        self.assertEqual(self.ask("Статус заявки?")["outcome"], "clarification")

    def test_same_product_is_not_enough_to_choose(self) -> None:
        rows = [{"product_name": "Бизнес-Старт"}] * 2
        self.assertEqual(select_records("loan", "по Бизнес-Старт", rows), rows)

    def test_giga_receives_only_requested_facts(self) -> None:
        client = Mock()
        client.invoke.side_effect = [
            AIMessage(content="loan"),
            AIMessage(content="Ставка 18,5%."),
        ]
        graph = build_graph(self.search, self.bank, self.journal, GigaModel(client))
        turn = Turn("Какая у меня ставка по Бизнес-Старт?", "mobile", "C-100001")

        state = graph.invoke({"turn": turn})

        self.assertFalse(state["error"])

        payload = json.loads(client.invoke.call_args.args[0][-1].content)
        self.assertEqual(
            payload["facts"],
            [
                {
                    "as_of": "2026-03-01",
                    "product_name": "Бизнес-Старт",
                    "interest_rate": 18.5,
                }
            ],
        )
