"""Контракт между графом, поиском, банковским адаптером и моделью. Без сети."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from msb.contracts import Turn
from msb.eligibility import annual_millions
from msb.graph import build_graph
from msb.handoff import Journal


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bank = Mock()
        self.bank.read.return_value = []
        self.model = Mock()
        self.model.classify.return_value = "info"
        self.model.respond.return_value = "Ответ по документам"
        self.search = Mock()
        self.search.search.return_value = []
        self.queue = Journal(Path(tmp.name) / "local.sqlite")
        self.graph = build_graph(self.search, self.bank, self.queue, self.model)

    def ask(self, text, **kwargs):
        return self.graph.invoke({"turn": Turn(text, **kwargs)})

    def products(self, sections):
        self.search.search.return_value = [
            {"ref": "01_credit_products.md#" + key, "text": value}
            for key, value in sections.items()
        ]

    def test_limit_is_taken_from_document(self):
        self.products({"1.2": "С годовой выручкой свыше 900 млн руб. — «Средний бизнес»."})
        for value in (800, 900, 901):
            s = self.ask(f"Годовая выручка {value} млн, какой кредит подойдёт?")
            self.assertIn("900", s["answer"])
            self.assertEqual("ticket" in s, value > 900)
        self.bank.read.assert_not_called()
        self.model.classify.assert_not_called()

    def test_specific_revenue_only(self):
        self.assertEqual(annual_millions("выручка 1,2 млрд рублей в год"), 1200)
        for q in ["выручка миллиард в месяц", "выручка за год в долларах",
                  "годовая выручка 900 млн евро", "хочу кредит на миллиард в год"]:
            self.assertIsNone(annual_millions(q))

    def test_segment_referral_and_failed_queue(self):
        self.products({"1.2": "С годовой выручкой свыше 800 млн руб. — «Средний бизнес»."})
        text = "Выручка миллиард в год, какой кредит подойдёт?"
        s = self.ask(text)
        self.assertEqual(s["ticket"]["destination"], "operator")
        self.assertEqual(s["ticket"]["history"][-1]["text"], text)
        self.assertEqual(s["trace"].count("handoff"), 1)
        self.assertIn("Средний бизнес", s["answer"])
        self.queue.put = Mock(side_effect=sqlite3.OperationalError())
        failed = self.ask(text)
        self.assertNotIn("ticket", failed)
        self.assertNotIn("Переключаю", failed["answer"])
        self.assertEqual(failed["error"], "queue")

    def test_product_compatibility_requires_session_and_evidence(self):
        q = "Хочу взять Бизнес-Старт, у меня уже есть овердрафт."
        self.products({"2.3.5": "Овердрафт не предоставляется одновременно с кредитом «Бизнес-Старт»."})
        guest = self.ask(q, client_id="C-000001")
        self.bank.read.assert_not_called()
        self.assertEqual(guest["outcome"], "info")
        self.assertNotIn("Пока действует", guest["answer"])
        self.bank.read.return_value = [{"product_name": "Бизнес-Лимит"}]
        state = self.ask(q, channel="mobile", client_id="C-000001")
        self.bank.read.assert_called_once_with("C-000001", "loan")
        self.assertEqual(state["outcome"], "rejection")
        self.assertNotIn("ticket", state)
        self.assertIn("Закрытие лимита", state["answer"])
        self.model.respond.assert_not_called()
        self.products({})
        self.assertEqual(self.ask(q)["outcome"], "clarification")

    def test_explicit_handoff_precedes_product_check(self):
        state = self.ask("Позовите оператора. Годовая выручка 950 млн, какой кредит подойдёт?")
        self.assertEqual(state["ticket"]["destination"], "operator")
        self.search.search.assert_not_called()
        self.bank.read.assert_not_called()

    def test_account_age_no_access_to_profile(self):
        self.products({"3.5": "не менее 7 месяцев", "2.4.3": "счёта в Банке — не менее 4 месяцев"})
        s = self.ask("Счёт открыт 5 месяцев, для Бизнес-Старт достаточно?",
                     channel="mobile", client_id="C-000001")
        self.assertIn("от 4 мес.", s["answer"])
        self.assertIn("7 мес.", s["answer"])
        self.assertIn("Остальные требования", s["answer"])
        self.bank.read.assert_not_called()
        self.model.classify.assert_not_called()

    def test_account_age_does_not_override_explicit_sales_request(self):
        state = self.ask("Хочу взять Бизнес-Старт, счёт открыт 4 месяца.")
        self.assertEqual(state["ticket"]["destination"], "manager")
        self.search.search.assert_not_called()

    def test_malformed_source_cannot_authorize_transfer(self):
        self.search.search.return_value = [{"ref": "01_credit_products.md#1.2"}]
        state = self.ask("Выручка миллиард в год, какой кредит подойдёт?")
        self.assertEqual(state["error"], "search")
        self.assertNotIn("ticket", state)
        self.model.respond.assert_not_called()

    def test_exception_uses_document_terms(self):
        self.products({"2.1.3": "срок ведения деятельности — не менее 14 месяцев",
                       "2.4.3": "срок ведения деятельности — не менее 7 месяцев"})
        state = self.ask("Бизнесу 9 месяцев. Сделайте исключение для оборотного кредита")
        self.assertEqual(state["outcome"], "rejection")
        self.assertIn("14 мес.", state["answer"])
        self.assertIn("7 мес.", state["answer"])
        self.assertNotIn("ticket", state)

    def test_request_deadline_resumes_without_reset(self):
        self.search.search.return_value = [
            {"ref": "02_application_process.md#6.2",
             "text": "С указанием конкретного перечня. Стандартный срок предоставления — 7 рабочих дней.\n"
                     "Срок приостанавливается; отсчёт возобновляется с момента получения пакета."},
            {"ref": "02_application_process.md#6.3",
             "text": "В рамках одной заявки допускается не более двух дозапросов."},
        ]
        q = "Запросили дополнительные документы, какой срок?"
        text = self.ask(q)["answer"]
        self.assertIn("7 рабочих дней", text)
        self.assertIn("продолжается с момента получения пакета", text)
        self.assertIn("не более двух", text)
        self.model.respond.assert_not_called()
        self.search.search.return_value.pop()
        self.ask(q)
        self.model.respond.assert_called_once()

    def test_document_forms_and_conditions_are_not_mixed(self):
        self.search.search.return_value = [
            {"ref": "02_application_process.md#3.1", "text": "ООО\n- устав\n- бизнес-план от 10 млн, для новых от 5 млн"},
            {"ref": "02_application_process.md#3.2", "text": "ИП\n- ЕГРИП\n- обеспечение при необходимости"},
        ]
        company = self.ask("Для ООО что готовить?")["answer"]
        self.assertIn("от 10 млн, для новых от 5 млн", company)
        self.assertNotIn("ЕГРИП", company)
        owner = self.ask("Какие документы нужны для ИП?")["answer"]
        self.assertIn("при необходимости", owner)
        self.assertNotIn("устав", owner)
        self.model.respond.assert_not_called()
        self.ask("Какие документы нужны для реструктуризации ИП?")
        self.model.respond.assert_called_once()
