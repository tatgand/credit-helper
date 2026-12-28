"""Один вызов графа обслуживает одну реплику. Историю хранит вызывающий слой."""
import sqlite3
from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from .contracts import Turn, State, Search, Bank, Model, TRANSFERS, PRIVATE
from .routing import decide, normal
from .eligibility import SEARCH_TOPICS, product_answer
from .tools.selection import select_records
from .tools.models import RepaymentResult
from .tools.parsing import repayment_question
from .tools.quotes import LoanReader, prepare_repayment
from .responses import direct, grounded
from .handoff import transfer, Journal

NOTICE = "Диалог записывается для контроля качества."


class _GraphInput(TypedDict):
    turn: Turn


class _GraphState(State, total=False):
    repayment: RepaymentResult | None


def build_graph(search: Search, bank: Bank, journal: Journal, model: Model | None = None):
    graph = StateGraph(_GraphState, input_schema=_GraphInput)

    def classify(s):
        route, reason = decide(s["turn"], model)
        return {"route": route, "reason": reason, "trace": ["classify"],
                "error": "model_route" if reason == "model_error" else ""}

    def branch(s):
        route = s["route"]
        if route in TRANSFERS - {"sales_calc"}:
            return "handoff"
        if route in PRIVATE | {"sales_calc"} and s["turn"].client_id:
            return "lookup"
        return "retrieve" if route == "info" else "direct"

    def lookup(s):
        kind = {"calculation": "loan", "sales_calc": "loan"}.get(s["route"], s["route"])
        try:
            turn = s["turn"]
            quote = None
            calculating = s["route"] in {"calculation", "sales_calc"}
            restructuring = "реструктур" in turn.question.lower()

            if calculating and not restructuring and isinstance(bank, LoanReader):
                rows, quote = prepare_repayment(bank, turn.client_id, repayment_question(turn))
            else:
                rows = select_records(kind, turn.question, bank.read(turn.client_id, kind))

            return {"facts": rows, "repayment": quote, "trace": s["trace"] + ["read:" + kind]}
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return {"error": "database", "facts": [], "trace": s["trace"] + ["read_failed"]}

    def retrieve(s):
        t = s["turn"]
        query = SEARCH_TOPICS.get(s["reason"]) or " ".join(
            [text for role, text in t.history if role == "client"][-2:] + [t.question])
        try:
            docs = search.search(query) if not s.get("error") else []
            if not isinstance(docs, list) or not all(
                isinstance(doc, dict) and isinstance(doc.get("ref"), str)
                and isinstance(doc.get("text"), str) for doc in docs
            ):
                raise ValueError("Некорректный результат поиска")
            return {"docs": docs, "trace": s["trace"] + ["retrieve"]}
        except Exception:
            return {"docs": [], "error": "search", "trace": s["trace"] + ["search_failed"]}

    def handoff(s):
        result = transfer(s, journal, bank)
        return {**result, "trace": result.get("trace", s["trace"]) + ["handoff"]}

    def answer(s):
        try:
            return grounded(s, model)
        except (ValueError, KeyError, TypeError, ArithmeticError, IndexError):
            return {"answer": "Сейчас не могу подтвердить данные. Попробуйте позже.",
                    "outcome": "info", "error": "invalid_facts", "trace": s["trace"] + ["invalid_facts"]}

    def after_retrieval(s):
        if not s.get("error") and s["reason"] in SEARCH_TOPICS:
            return "check_product"
        return "answer"

    def check_product(s):
        text, action = product_answer(s["reason"], normal(s["turn"].question),
                                      s["docs"], s.get("facts", []))
        # Успешную передачу может зафиксировать только узел handoff после записи в очередь.
        outcome = "info" if action in TRANSFERS else action
        return {"answer": text, "outcome": outcome, "route": action,
                "trace": s["trace"] + ["check_product"]}

    def after_answer(s):
        return "handoff" if s["route"] in TRANSFERS else "finish"

    def finish(s):
        t = s["turn"]
        answer = s["answer"]
        if not t.history:
            answer = NOTICE + " " + answer
        result = dict(s, answer=answer, trace=s["trace"] + ["finish"])
        try:
            journal.log(result)
        except (OSError, sqlite3.Error):
            result["error"] = result.get("error") or "log_failed"
        return result

    graph.add_node("classify", classify)
    graph.add_node("lookup", lookup)
    graph.add_node("retrieve", retrieve)
    graph.add_node("direct", direct)
    graph.add_node("answer", answer)
    graph.add_node("check_product", check_product)
    graph.add_node("handoff", handoff)
    graph.add_node("finish", finish)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", branch, ["lookup", "retrieve", "direct", "handoff"])
    graph.add_edge("lookup", "retrieve")
    graph.add_conditional_edges("retrieve", after_retrieval, ["check_product", "answer"])
    for node in ("check_product", "answer"):
        graph.add_conditional_edges(node, after_answer, ["handoff", "finish"])
    graph.add_edge("direct", "finish")
    graph.add_edge("handoff", "finish")
    graph.add_edge("finish", END)
    return graph.compile()
