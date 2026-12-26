import csv
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import Mock

from msb.evaluate import turn_from_case
from msb.evaluation.metrics import amount_check, summarize
from msb.evaluation.reporting import write_reports
from msb.evaluation.runner import run, run_case
from msb.evaluation.selection import Selection, load_rows, select
from msb.tools import RepaymentResult


def example(key: str, category: str = "info") -> dict:
    return {
        "id": key,
        "category": category,
        "subcategory": "sample",
        "channel": "chat_site",
        "question": "Вопрос",
        "history": [],
        "expected_outcome_type": "info",
        "expected_behavior": "Эталон",
        "referenced_documents": ["a#1", "a#2"],
    }


def reply(payload: dict) -> dict:
    return {
        "turn": payload["turn"],
        "route": "info",
        "answer": "Ответ",
        "outcome": "info",
        "trace": ["retrieve"],
        "docs": [{"ref": "a#1"}, {"ref": "a#1"}],
    }


class EvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "offline" / "eval" / "check"

        self.rows = [example("A"), example("B", "offtopic"), example("C")]
        self.graph = Mock()
        self.graph.invoke.side_effect = reply

    def test_intersection_and_routing(self) -> None:
        choice = Selection(ids=("C", "B", "C"), categories=("info",))

        self.assertEqual(select(self.rows, "eval", choice), self.rows[2:])
        self.assertEqual(select(self.rows, "routing", Selection()), self.rows[1:2])

    def test_unknown_and_empty_selection(self) -> None:
        for choice in (
            Selection(("X",)),
            Selection(categories=("bad",)),
            Selection(("B",), ("info",)),
        ):
            with self.assertRaises(ValueError):
                select(self.rows, "eval", choice)

    def test_duplicate_and_invalid_json(self) -> None:
        source = self.folder.parents[2] / "data.jsonl"
        for text in ('{"id":"A"}\n{"id":"A"}', "bad"):
            source.write_text(text, encoding="utf-8")

            with self.assertRaises(ValueError):
                load_rows(source)

    def test_graph_never_receives_labels(self) -> None:
        run_case(self.graph, self.rows[0], "check")
        payload = self.graph.invoke.call_args.args[0]

        self.assertEqual(set(payload), {"turn"})
        self.assertNotIn("Эталон", repr(payload))

    def test_resume_after_interrupt(self) -> None:
        self.graph.invoke.side_effect = [
            sample_reply(self.rows[0]),
            KeyboardInterrupt(),
        ]

        with self.assertRaises(KeyboardInterrupt):
            run(self.graph, self.rows, self.folder, False)

        self.graph.invoke.side_effect = reply
        records = run(self.graph, self.rows, self.folder, True)

        self.assertEqual([r["id"] for r in records], ["A", "B", "C"])
        self.assertEqual(self.graph.invoke.call_count, 4)
        self.assertEqual(run(self.graph, self.rows, self.folder, True), records)
        self.assertEqual(self.graph.invoke.call_count, 4)

    def test_no_overwrite_or_mixed_runs(self) -> None:
        run(self.graph, self.rows, self.folder, False)

        with self.assertRaises(FileExistsError):
            run(self.graph, self.rows, self.folder, False)

        self.rows[0]["question"] = "Другой текст"
        with self.assertRaises(ValueError):
            run(self.graph, self.rows, self.folder, True)

    def test_retry_issues_only(self) -> None:
        run(self.graph, self.rows, self.folder, False)
        choice = Selection(retry_from=self.folder / "results.jsonl")

        self.assertEqual(select(self.rows, "eval", choice), self.rows[1:2])

    def test_failure_does_not_expose_exception_or_stop_batch(self) -> None:
        self.graph.invoke.side_effect = [
            RuntimeError("secret path"),
            sample_reply(self.rows[1]),
        ]

        records = run(self.graph, self.rows[:2], self.folder, False)

        self.assertEqual(len(records), 2)
        self.assertNotIn("secret path", repr(records))
        self.assertEqual(summarize(records)["technical_errors"], 1)

    def test_escalation_is_measured_by_delivery(self) -> None:
        row = run_case(self.graph, self.rows[0], "check")
        records = [
            row,
            {**row, "expected": "escalation"},
            {**row, "delivered": True},
            {**row, "expected": "escalation", "delivered": True},
        ]

        stats = summarize(records)

        self.assertEqual((stats["tp"], stats["fp"], stats["fn"]), (1, 1, 1))
        self.assertEqual(stats["f1"], 0.5)
        self.assertIsNone(summarize([row])["precision"])

    def test_sources_and_latency(self) -> None:
        row = run_case(self.graph, self.rows[0], "check")

        stats = summarize([{**row, "elapsed_ms": n} for n in range(1, 21)])

        self.assertEqual(stats["source_recall"], 0.5)
        self.assertEqual(stats["p95_ms"], 19)
        self.assertEqual(stats["median_ms"], 10.5)

    def test_reports_and_csv_safety(self) -> None:
        records = run(self.graph, self.rows, self.folder, False)
        records[0]["answer"] = "=1+1"

        with redirect_stdout(StringIO()):
            write_reports(self.folder, records, self.rows)

        summary = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual(summary["info"]["total"], 2)

        with (self.folder / "cases.csv").open(encoding="utf-8-sig") as file:
            items = list(csv.DictReader(file, delimiter=";"))
        self.assertEqual(items[0]["answer"], "'=1+1")

    def test_missing_question_does_not_block_reports(self) -> None:
        self.rows[0].update(question="", history=[])
        records = run(self.graph, self.rows, self.folder, False)

        with redirect_stdout(StringIO()):
            write_reports(self.folder, records, self.rows)

        with (self.folder / "cases.csv").open(encoding="utf-8-sig") as file:
            items = list(csv.DictReader(file, delimiter=";"))

        self.assertEqual(len(items), len(self.rows))
        self.assertEqual(items[0]["question"], "")
        self.assertIn("exception", items[0]["issues"])

    def test_inconsistent_amount(self) -> None:
        quote = RepaymentResult(
            execution_date=date(2026, 1, 1),
            references=(),
            principal=Decimal(100),
            interest=Decimal(2),
            commission=Decimal(3),
            total=Decimal(105),
            days=30,
        )

        answer = (
            "Оценка на 01.01.2026 — 105 ₽. Основной долг — 100 ₽. "
            "Проценты за 30 дн. — 2 ₽. Комиссия — 3 ₽."
        )
        state = {"repayment": quote, "answer": answer}

        for part in ("01.01.2026", "100 ₽", "30 дн.", "2 ₽", "3 ₽"):
            with self.subTest(part=part):
                changed = {**state, "answer": answer.replace(part, "0")}
                self.assertFalse(amount_check(changed)["amount_ok"])

        self.assertTrue(amount_check(state)["amount_ok"])
        self.assertFalse(amount_check({**state, "answer": "105"})["amount_ok"])

        state["repayment"] = replace(quote, interest=Decimal(7))
        self.assertFalse(amount_check(state)["amount_ok"])


def sample_reply(row: dict) -> dict:
    return reply({"turn": turn_from_case(row, "check")})
