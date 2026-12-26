import hashlib
import json
import sqlite3
from pathlib import Path
from time import perf_counter
from typing import Protocol

from .checks import check, turn_from_case
from .metrics import amount_check
from .selection import load_rows


class Graph(Protocol):
    def invoke(self, input: dict) -> dict: ...


def _evaluate_case(graph: Graph, row: dict, run_id: str) -> dict:
    turn = turn_from_case(row, run_id)
    state = graph.invoke({"turn": turn})
    ticket = state.get("ticket") or {}

    failures = check(row, state)
    amount = amount_check(state)
    if amount["amount_ok"] is False:
        failures.append("amount")
    if not turn.client_id and state.get("facts") and "anonymous_read" not in failures:
        failures.append("anonymous_read")

    return {
        "route": state["route"],
        "outcome": state["outcome"],
        "answer": state["answer"],
        "trace": state["trace"],
        "sources": [d["ref"] for d in state.get("docs", [])],
        "destination": ticket.get("destination"),
        "delivered": bool(ticket),
        "technical_error": state.get("error")
        not in (None, "", "offline_limit", "guard"),
        "issues": failures,
        **amount,
    }


def run_case(graph: Graph, row: dict, run_id: str) -> dict:
    record = {
        "id": row["id"],
        "category": row["category"],
        "subcategory": row["subcategory"],
        "expected": row["expected_outcome_type"],
        "expected_sources": sorted(set(row.get("referenced_documents", []))),
    }

    start = perf_counter()
    try:
        result = _evaluate_case(graph, row, run_id)
    except (
        RuntimeError,
        ValueError,
        TypeError,
        LookupError,
        ArithmeticError,
        OSError,
        sqlite3.Error,
    ) as exc:
        result = {
            "route": None,
            "outcome": None,
            "answer": "",
            "trace": [],
            "sources": [],
            "destination": None,
            "delivered": False,
            "technical_error": True,
            "issues": ["exception", "outcome"],
            "exception_type": type(exc).__name__,
            "amount": None,
            "amount_ok": None,
        }

    elapsed = round((perf_counter() - start) * 1000, 2)
    return {**record, **result, "elapsed_ms": elapsed}


def _prepare(folder: Path, rows: list[dict], resume: bool) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "results.jsonl"
    manifest = folder / "manifest.json"

    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    metadata = {
        "run": folder.name,
        "scope": folder.parent.name,
        "mode": folder.parent.parent.name,
        "cases": [row["id"] for row in rows],
        "dataset_sha256": digest,
    }

    if resume:
        if (
            not manifest.exists()
            or json.loads(manifest.read_text(encoding="utf-8")) != metadata
        ):
            raise ValueError(
                "Для --resume укажите исходную выборку, режим и имя запуска."
            )

        done = load_rows(file) if file.exists() else []
        if [r["id"] for r in done] != metadata["cases"][: len(done)]:
            raise ValueError("Порядок записанных результатов не соответствует выборке.")
        return {r["id"]: r for r in done}

    if file.exists() or manifest.exists():
        raise FileExistsError(
            "Запуск уже существует. Выберите другое имя или --resume."
        )

    with manifest.open("x", encoding="utf-8") as out:
        json.dump(metadata, out, indent=2)
    return {}


def run(graph: Graph, rows: list[dict], folder: Path, resume: bool) -> list[dict]:
    done = _prepare(folder, rows, resume)
    path = folder / "results.jsonl"

    with path.open("a", encoding="utf-8", newline="\n") as out:
        for row in rows:
            if row["id"] in done:
                continue

            record = run_case(graph, row, folder.name)
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            done[row["id"]] = record

    return list(done.values())
