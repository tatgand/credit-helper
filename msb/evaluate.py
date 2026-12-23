"""Пакетная проверка. Разметка остаётся вне графа и используется после ответа."""
from collections import Counter
import json
from pathlib import Path
from .contracts import Turn, DATA

OWN = {"escalation_sales", "escalation_negative", "offtopic"}


def turn_from_case(row, run_id):
    history = [(x["role"], x["text"]) for x in row["history"]]
    question = row["question"].strip()
    if not question:
        if not history or history[-1][0] != "client":
            raise ValueError(f'Нет финального сообщения в {row["id"]}')
        question = history.pop()[1]
    return Turn(question, row["channel"], row.get("client_id"), tuple(history),
                session_id=run_id + "-" + row["id"], request_id=row["id"])


def check(row, result):
    t = result["turn"]
    failures = []
    ticket = result.get("ticket")
    if result.get("error"):
        failures.append(result["error"])
    if not result.get("answer", "").strip():
        failures.append("empty")
    if row["expected_outcome_type"] != result["outcome"]:
        failures.append("outcome")
    if bool(ticket) != (result["outcome"] == "escalation"):
        failures.append("delivery")
    if ticket:
        if (ticket["history"] != t.messages() or ticket["client_id"] != t.client_id or
                not 0 < len(ticket["summary"]) <= 500 or ticket["channel"] != t.channel
                or not all(ticket.get(k) for k in ("category", "trigger", "session_id", "language",
                                                   "started", "escalated", "destination"))):
            failures.append("context")
    if not t.client_id and any(x.startswith("read:") for x in result["trace"]):
        failures.append("anonymous_read")
    category = row["category"]
    if category == "escalation_sales" and (not ticket or ticket["destination"] not in {"manager","branch_manager"}):
        failures.append("manager")
    if category == "escalation_negative" and (not ticket or ticket["destination"] != "operator" or not ticket["markers"]):
        failures.append("operator")
    if row["subcategory"] == "neg_request_human" and result["route"] != "human":
        failures.append("direct_request")
    if category == "offtopic" and result["route"] not in {"greeting","identity","offtopic","tax","finance"}:
        failures.append("topic")
    return failures


def evaluate(graph, scope: str, folder: Path, resume=False):
    rows = [json.loads(line) for line in (DATA / "qa/qa.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if scope == "routing":
        rows = [r for r in rows if r["category"] in OWN]
    if not rows or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Пустая выборка или повтор ID")
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "results.jsonl"
    if file.exists() and not resume:
        raise FileExistsError("Для новой версии выберите новое имя запуска или добавьте --resume")
    done = {}
    if file.exists():
        for line in file.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            done[item["id"]] = item
    with file.open("a", encoding="utf-8") as out:
        for row in rows:
            if row["id"] in done:
                continue
            t = turn_from_case(row, folder.name)
            s = graph.invoke({"turn": t})
            record = {"id": row["id"], "category": row["category"], "route": s["route"],
                      "outcome": s["outcome"], "answer": s["answer"], "trace": s["trace"],
                      "sources": [d["ref"] for d in s.get("docs", [])],
                      "destination": s.get("ticket", {}).get("destination"),
                      "issues": check(row, s)}
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            done[row["id"]] = record
    counts = {}
    for row in rows:
        rec = done[row["id"]]
        count = counts.setdefault(row["category"], Counter(total=0, matched=0, clean=0))
        count["total"] += 1
        count["matched"] += int(rec["outcome"] == row["expected_outcome_type"])
        count["clean"] += int(not rec["issues"])
    (folder / "summary.json").write_text(json.dumps(counts, indent=2), encoding="utf-8")
    print("Категория / всего / совпал тип / без ошибок автоматической проверки")
    for group, c in counts.items():
        print(group, c["total"], c["matched"], c["clean"])
    print("Факты и полноту ответов необходимо проверить отдельно.")
    return counts
