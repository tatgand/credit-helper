import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from langchain_core.messages import AIMessage

from msb.contracts import Turn
from msb.giga import GigaModel
from msb.graph import build_graph
from msb.handoff import Journal
from msb.tools import SQLiteBank

from .fixture import create_snapshot


class AccessTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.path = root / "snapshot.sqlite"
        create_snapshot(self.path)

        self.bank = SQLiteBank(self.path)
        self.journal = Journal(root / "journal.sqlite")
        self.search = Mock()
        self.search.search.return_value = []
        self.graph = build_graph(self.search, self.bank, self.journal)

    def test_only_turn_accepted_as_input(self) -> None:
        old = self.graph.invoke(
            {"turn": Turn("Хочу оформить кредит", "mobile", "C-100001")}
        )
        self.assertIn("ticket", old)

        state = self.graph.invoke({**old, "turn": Turn("Где моя заявка?")})

        self.assertNotIn("ticket", state)
        self.assertNotIn("C-100001", repr(state))

    def test_stale_facts_cannot_enter_guest_ticket(self) -> None:
        state = self.graph.invoke(
            {
                "turn": Turn("Хочу оформить кредит"),
                "facts": self.bank.read("C-100002", "loan"),
            }
        )

        self.assertFalse(state.get("facts"))
        self.assertNotIn("987654", repr(state))

    def test_invalid_identity_is_rejected_at_session_boundary(self) -> None:
        for value in ("C-１２３４５６", "C-100001 ", "", 123456):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Turn("Мой долг", "mobile", value)

    def test_model_does_not_receive_identity_or_internal_fields(self) -> None:
        client = Mock()
        client.invoke.side_effect = [
            AIMessage(content="application"),
            AIMessage(content="Ответ"),
        ]
        graph = build_graph(self.search, self.bank, self.journal, GigaModel(client))
        turn = Turn(
            "Почему мне отказали, мой ID C-100001?",
            "mobile",
            "C-100001",
            history=(("client", "Мой номер C-100001"),),
        )

        graph.invoke({"turn": turn})

        self.assertEqual(client.invoke.call_count, 2)
        for call in client.invoke.call_args_list:
            payload = call.args[0][-1].content
            for forbidden in (
                "C-100001",
                "credit_score",
                "scoring",
                "private note",
                "private phone",
            ):
                self.assertNotIn(forbidden, payload)

        self.assertEqual(len(json.loads(payload)["facts"]), 2)

    def test_guest_calculation_never_loads_contracts(self) -> None:
        bank = Mock(spec=SQLiteBank)
        graph = build_graph(self.search, bank, self.journal)

        for channel in ("chat_site", "contact_center", "mobile", "chat_intern"):
            owner = "C-100001" if channel in {"chat_site", "contact_center"} else None
            turn = Turn("Рассчитай полное досрочное погашение", channel, owner)

            state = graph.invoke({"turn": turn})

            self.assertEqual(state["outcome"], "clarification")

        bank.read.assert_not_called()
        bank.list_loans.assert_not_called()

    def test_failed_calculation_keeps_explicit_handoff_without_amount(self) -> None:
        for source in ("database", "search"):
            with self.subTest(source=source):
                bank = Mock(spec=SQLiteBank)
                bank.list_loans.return_value = self.bank.list_loans("C-100001")
                if source == "database":
                    bank.list_loans.side_effect = sqlite3.OperationalError(
                        "private path"
                    )
                else:
                    self.search.search.side_effect = OSError("private path")

                graph = build_graph(self.search, bank, self.journal)
                turn = Turn(
                    "Хочу досрочно погасить Бизнес-Старт. Сколько надо?",
                    "mobile",
                    "C-100001",
                )

                state = graph.invoke({"turn": turn})

                self.assertEqual(state["error"], source)
                self.assertNotIn("private path", repr(state))
                self.assertEqual(state["ticket"]["destination"], "manager")
                self.assertEqual(state["trace"].count("handoff"), 1)
                self.assertNotIn("₽", state["answer"])

        with closing(sqlite3.connect(self.journal.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 2)

    def test_parallel_owners_share_no_data(self) -> None:
        owners = ["C-100001", "C-100002"] * 8

        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = pool.map(self.bank.list_loans, owners)

            for owner, loans in zip(owners, rows, strict=True):
                expected = ["K-1", "K-2"] if owner == "C-100001" else ["K-3"]
                self.assertEqual([loan.contract_id for loan in loans], expected)

    def test_same_id_cannot_replay_another_clients_ticket(self) -> None:
        first, second = [
            self.graph.invoke(
                {
                    "turn": Turn(
                        "Хочу оформить кредит",
                        "mobile",
                        owner,
                        session_id="shared",
                        request_id="same",
                    )
                }
            )
            for owner in ("C-100001", "C-100002")
        ]

        self.assertIn("ticket", first)
        self.assertEqual(second["error"], "queue")
        self.assertNotIn("ticket", second)
        self.assertNotIn("C-100001", repr(second))
