"""Один вызов графа обслуживает одну реплику. Историю хранит вызывающий слой."""
import sqlite3
from langgraph.graph import START, END, StateGraph
from .contracts import State, Search, Bank, Model, TRANSFERS, PRIVATE
from .routing import decide
from .responses import direct, grounded
from .handoff import transfer, Journal

NOTICE = "Диалог записывается для контроля качества."


def build_graph(search: Search, bank: Bank, journal: Journal, model: Model | None = None):
    graph = StateGraph(State)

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
        if route == "sales_calc":
            return "handoff"
        return "retrieve" if route == "info" else "direct"

    def lookup(s):
        kind = {"calculation": "loan", "sales_calc": "loan"}.get(s["route"], s["route"])
        try:
            rows = bank.read(s["turn"].client_id, kind)
            return {"facts": rows, "trace": s["trace"] + ["read:" + kind]}
        except Exception:
            return {"error": "database", "facts": [], "trace": s["trace"] + ["read_failed"]}

    def retrieve(s):
        t = s["turn"]
        query = " ".join([text for role, text in t.history if role == "client"][-2:] + [t.question])
        try:
            docs = search.search(query) if not s.get("error") else []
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
    graph.add_node("handoff", handoff)
    graph.add_node("finish", finish)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", branch, ["lookup", "retrieve", "direct", "handoff"])
    graph.add_edge("lookup", "retrieve")
    graph.add_edge("retrieve", "answer")
    graph.add_conditional_edges("answer", lambda s: "handoff" if s["route"] in TRANSFERS else "finish",
                                ["handoff", "finish"])
    graph.add_edge("direct", "finish")
    graph.add_edge("handoff", "finish")
    graph.add_edge("finish", END)
    return graph.compile()
