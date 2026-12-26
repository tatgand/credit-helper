from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import numpy as np

from msb.contracts import Turn
from msb.graph import build_graph
from msb.handoff import Journal
from msb.rag import HybridSearch, index
from msb.rag.documents import FILES, data_root, parse, sources
from msb.rag.embeddings import Berta, DIM, DOCUMENT, QUERY
from msb.rag.evaluate import check_one, recall
from msb.rag.ranking import fuse, required
from msb.tools import SQLiteBank
from msb.tools.models import Loan

OBOROT = Loan(
    as_of=date(2026, 5, 14),
    contract_id="K-2",
    product_code="BUSINESS_OBOROT",
    product_name="Бизнес-Оборот",
    contract_date=date(2025, 5, 14),
    amount_initial=1_000_000,
    principal_outstanding=500_000,
    interest_rate=Decimal("18.5"),
    term_months=24,
    months_passed=12,
    next_payment_date=date(2026, 5, 20),
    next_payment_amount=50_000,
    payment_schedule_type="annuity",
    overdue_days=0,
    overdue_amount=0,
    collateral_type="none",
    is_restructured=False,
    restructuring_count=0,
)


class TestRetrieval(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "rag_index"
        self.docs = self.root / "documents"
        self.docs.mkdir()
        for filename in FILES:
            (self.docs / filename).write_text("## 1. Вводная\nПравила.\n", encoding="utf-8")
        (self.docs / FILES[0]).write_text(
            "## 2. Продукты\n### 2.4. Бизнес-Старт\n"
            "#### 2.4.3. Требования\nСрок счёта в Банке — не менее 3 месяцев (п. 3.5).\n"
            "## 3. Требования\n### 3.5. Счёт\nОбщий срок — не менее 6 месяцев.\n"
            "### 3.6. Стоп-факторы\nСЕКРЕТНО\n"
            "## 4. Скоринговая модель\n### 4.1. Уровни\nОткрытые уровни.\n"
            "### 4.2. Факторы\nСЕКРЕТНО коэффициент\n"
            "## Приложение А. Матрица\n| ИП | ООО |\n|---|---|\n| да | нет |\n",
            encoding="utf-8")
        self.encoder = Mock()
        self.encoder.split.side_effect = lambda s: [s.text]
        self.encoder.encode.side_effect = lambda texts: np.eye(len(texts), DIM, dtype="float32")
        self.encoder.query.return_value = np.eye(1, DIM, dtype="float32")[0]
        self.search = HybridSearch(self.root, encoder=self.encoder)

    def test_allowed_sources(self):
        (self.docs / "qa.jsonl").write_text("СЕКРЕТНО")
        sections = parse(sources(self.root))
        self.assertNotIn("СЕКРЕТНО", str(sections))
        by_id = {s.ref: s for s in sections}
        self.assertIn("| ИП | ООО |", by_id[FILES[0] + "#Приложение А"].text)
        child = by_id[FILES[0] + "#2.4.3"]
        self.assertEqual(child.parent, FILES[0] + "#2.4")
        self.assertEqual(child.product, "Бизнес-Старт")
        self.assertIn(FILES[0] + "#3.5", child.links)
        self.assertIn("не менее 3 месяцев", by_id[child.parent].body)
        self.assertNotIn(FILES[0] + "#4.2", by_id)

    def test_hybrid_restart_and_stale_index(self):
        index.build(self.root, self.folder, self.encoder)
        self.assertNotIn("СЕКРЕТНО", (self.folder / "parts.jsonl").read_text())
        for search in (self.search, HybridSearch(self.root, encoder=self.encoder)):
            results = search.search("Когда открыт счёт для Бизнес-Старт?")
            self.assertEqual(search.mode, "hybrid")
            self.assertEqual([x["ref"] for x in results[:2]], [FILES[0] + "#2.4.3", FILES[0] + "#3.5"])
            self.assertLessEqual(len(results), 5)
            self.assertEqual(len(set(x["ref"] for x in results)), len(results))
            self.assertTrue(all(set(x) == {"ref", "text"} for x in results))
        self.encoder.encode.assert_called_once()
        (self.docs / FILES[1]).write_text("## 1. Изменение\nНовые условия")
        new = HybridSearch(self.root, encoder=self.encoder)
        with self.assertLogs("msb.rag", level="WARNING"):
            self.assertTrue(new.search("Новые условия"))
        self.assertEqual(new.mode, "bm25")
        self.assertEqual(self.encoder.query.call_count, 2)

    def test_fallback_does_not_log_query(self):
        index.build(self.root, self.folder, self.encoder)
        self.encoder.query.side_effect = RuntimeError("PRIVATE")
        with self.assertLogs("msb.rag", level="WARNING") as logs:
            result = self.search.search("Счёт в банке. Какие сроки для Бизнес-Старт? PRIVATE")
        self.assertEqual(self.search.mode, "bm25")
        self.assertEqual([d["ref"].split("#")[1] for d in result[:2]], ["2.4.3", "3.5"])
        self.assertNotIn("PRIVATE", str(logs.output))

    def test_bad_vector_file(self):
        index.build(self.root, self.folder, self.encoder)
        (self.folder / "vectors.npy").write_bytes(b"bad")
        with self.assertLogs("msb.rag"):
            self.assertTrue(self.search.search("Уровни"))
        self.assertEqual(self.search.mode, "bm25")

    def test_missing_documents_and_bypass(self):
        (self.docs / FILES[1]).rename(self.docs / "wrong.md")
        graph = build_graph(self.search, Mock(), Journal(self.root / "run.sqlite"))
        self.assertIn("handoff", graph.invoke({"turn": Turn("Хочу оператора")})["trace"])
        self.assertNotIn("corpus", self.search.__dict__)
        result = graph.invoke({"turn": Turn("Как оформить заявку?")})
        self.assertIn("search_failed", result["trace"])
        self.encoder.query.assert_not_called()

    def test_no_match(self):
        with self.assertLogs("msb.rag"):
            self.assertEqual(self.search.search("Межгалактический зоопарк"), [])

    def test_cross_document_link(self):
        (self.docs / FILES[2]).write_text(
            "## 5. Условия\nСм. документ № РП-КР-001, п. 3.5. Также п. 2.4.3 документа № РП-КР-001.")
        sections = parse(sources(self.root))
        target = next(s for s in sections if s.ref == FILES[2] + "#5")
        self.assertEqual(target.links, (FILES[0] + "#3.5", FILES[0] + "#2.4.3"))

    def test_exact_recall_and_history(self):
        self.assertEqual(recall(["doc#1", "doc#2"], ["doc#1", "doc#1", "doc#2.1"]), .5)
        row = dict(id="sample", category="info", channel="chat_site", question="",
                   history=[dict(role="client", text=x) for x in ("старое", "А", "Б", "В")],
                   referenced_documents=["эталон#1"], expected_behavior="СЕКРЕТНО")
        fake = Mock()
        fake.search.return_value = []
        check_one(row, fake)
        fake.search.assert_called_once_with("А Б В")

    def test_fusion_rewards_agreement(self):
        scores = fuse(np.array([1., .8, 0.]), np.array([0., .6, .9]))
        self.assertEqual(max(scores, key=scores.get), 1)

    def test_closure_requires_loan_context(self):
        self.assertIn((3, "5.1"), required("если я сейчас закрою инвест-кредит, какая будет сумма?"))
        self.assertIn((3, "5.1"), required("а если я вообще закрою сейчас, в одну сумму?"))
        self.assertIn((3, "5.1"), required("сколько нужно, чтобы закрыть свой экспресс-кредит?"))
        for obj in ("вклад", "счет", "карту"):
            question = f"если я закрою {obj}, какая будет сумма?"
            self.assertNotIn((3, "5.1"), required(question))
            self.assertNotIn((3, "5.1"), required("какой остаток по кредиту? " + question))

    def test_prefixes_and_long_input(self):
        encoder = Berta()
        encoder.model = Mock()
        encoder.model.tokenizer.encode.side_effect = lambda x, **kw: x.split()
        encoder.model.tokenizer.decode.side_effect = " ".join
        encoder.model.encode.return_value = np.ones((1, DIM))
        encoder.query("а " * 600 + "вопрос")
        text = encoder.model.encode.call_args.args[0][0]
        self.assertTrue(text.startswith(QUERY))
        self.assertTrue(text.endswith("вопрос"))
        self.assertLessEqual(len(text.split()), 512)
        section = Mock(heading="Условия", body="| Вид | Цена |\n|---|---|\n" + "| ИП | 3 |\n" * 150 + "Исключение")
        parts = list(encoder.split(section))
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(part.startswith(DOCUMENT) and "Вид" in part and
                            len(part.split()) <= 512 for part in parts))
        self.assertIn("Исключение", parts[-1])


@unittest.skipUnless((data_root() / "documents").exists(), "Подключите комплект курса")
class TestCourse(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.bank = Mock(spec=SQLiteBank)
        self.search = HybridSearch(folder=folder)
        self.graph = build_graph(self.search, self.bank, Journal(folder / "run.sqlite"))

    def ask(self, query, **kwargs):
        if self.search.mode == "uninitialized":
            with self.assertLogs("msb.rag"):
                return self.graph.invoke({"turn": Turn(query, **kwargs)})
        return self.graph.invoke({"turn": Turn(query, **kwargs)})

    def test_products_and_exception(self):
        products = self.ask("Какие кредиты вы предлагаете малому бизнесу?")
        self.assertEqual(len(products["docs"]), 5)
        self.assertIn("Перезагрузка", products["answer"])
        self.assertIn("от 3 мес", self.ask("Счёт открыт 4 месяца. Подходит ли для Бизнес-Старт?")["answer"])

    def test_account_age_and_fee_are_different(self):
        with self.assertLogs("msb.rag"):
            age = self.search.search("Какой минимальный срок обслуживания счёта для Бизнес-Старт?")
            fee = self.search.search("Сколько стоит обслуживание расчётного счёта?")
        self.assertEqual(age[0]["ref"], FILES[0] + "#2.4.3")
        self.assertEqual(fee[0]["ref"], FILES[4] + "#8.5.1")

    def test_restructuring_documents(self):
        with self.assertLogs("msb.rag"):
            docs = self.search.search("Какие бумаги понадобятся для реструктуризации долга?")
        self.assertIn(FILES[3] + "#5.2", [p["ref"] for p in docs])

    def test_transactional_routes(self):
        auth = dict(channel="mobile", client_id="C-000123")
        self.bank.read.return_value = [dict(status="На рассмотрении", application_date="2026-03-01",
                                           product_code="BUSINESS_OBOROT")]
        self.assertIn("до 5 раб. дней", self.ask("Где моя заявка, какой статус?", **auth)["answer"])

        self.bank.list_loans.return_value = [OBOROT]

        result = self.ask("Сколько нужно для полного погашения кредита досрочно?", **auth)

        self.assertEqual(result["outcome"], "calculation")
        self.assertIn("500 000", result["answer"])
        self.assertIn("507 602,74 ₽", result["answer"])

        self.bank.read.return_value = [dict(overdue_days=105)]
        self.assertIn("handoff", self.ask("У меня большая просрочка, что делать?", **auth)["trace"])
        self.bank.read.return_value = [dict(overdue_days=45, overdue_amount=100000)]
        result = self.ask("Сколько нужно погасить для реструктуризации?", **auth)
        self.assertIn("Минимум для рассмотрения", result["answer"])

    def test_full_repayment_calculation_on_loan_closure(self):
        investment = replace(
            OBOROT,
            contract_id="K-1",
            product_code="BUSINESS_RAZVITIE",
            product_name="Бизнес-Развитие",
            contract_date=date(2025, 10, 14),
            amount_initial=40_000_000,
            principal_outstanding=35_000_000,
            interest_rate=Decimal(19),
            term_months=60,
            months_passed=7,
            next_payment_amount=1_200_000,
            payment_schedule_type="differentiated",
            collateral_type="property",
        )
        self.bank.list_loans.return_value = [investment]

        history = (("client", "Какой у меня сейчас остаток по кредиту?"),
                   ("assistant", "По вашему кредиту Бизнес-Развитие остаток основного долга — 35 000 000 руб."))
        for question, context in (
            ("Если я сейчас закрою инвест-кредит, какая будет сумма?", ()),  # Q-063
            ("Если я сейчас закрою инвест кредит, какая будет сумма?", ()),
            ("А если я вообще закрою сейчас, в одну сумму?", history),  # Q-087
        ):
            with self.subTest(question=question):
                result = self.ask(question, channel="chat_intern", client_id="C-000022", history=context)
                refs = {doc["ref"] for doc in result["docs"]}
                self.assertIn(FILES[2] + "#5.1", refs)
                self.assertIn(FILES[2] + "#2.2.1", refs)
                self.assertEqual(result["outcome"], "calculation")
                self.assertIn("35 000 000 ₽", result["answer"])
                self.assertIn("546 575,34 ₽", result["answer"])
                self.assertIn("35 546 575,34 ₽", result["answer"])
                self.assertIn("Без комиссии", result["answer"])
                self.assertIn("Предварительное уведомление не требуется", result["answer"])

    def test_unrelated(self):
        with self.assertLogs("msb.rag"):
            for question in ("Как приготовить томатный суп?", "Сколько стоит хлеб?",
                             "Как сделать торт?", "Какая погода в Москве?"):
                self.assertEqual(self.search.search(question), [], question)

    def test_no_weights_and_product_exception(self):
        with self.assertLogs("msb.rag"):
            passages = self.search.search("Какой вес факторов скоринга?")
            self.assertNotIn("вес 40%", str(passages))
            self.assertNotIn("01_credit_products.md#4.2", str(passages))
            docs = self.search.search("Во сколько подать заявление на досрочное погашение через интернет-банк?")
            self.assertIn("18:00", str(docs))
            self.assertIn("10 рабочих дней", str(docs))
