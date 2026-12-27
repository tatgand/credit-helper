from ..contracts import Turn


def turn_from_case(row: dict, run_id: str) -> Turn:
    history = [(x["role"], x["text"]) for x in row["history"]]
    question = row["question"].strip()

    if not question:
        if not history or history[-1][0] != "client":
            raise ValueError(f"Нет финального сообщения в {row['id']}")
        question = history.pop()[1]

    return Turn(
        question,
        row["channel"],
        row.get("client_id"),
        tuple(history),
        session_id=run_id + "-" + row["id"],
        request_id=row["id"],
    )


def _valid_context(turn: Turn, ticket: dict) -> bool:
    required = (
        "category",
        "trigger",
        "language",
        "started",
        "escalated",
        "destination",
    )

    return (
        ticket.get("history") == turn.messages()
        and ticket.get("client_id") == turn.client_id
        and ticket.get("channel") == turn.channel
        and ticket.get("session_id") == turn.session_id
        and ticket.get("request_id") == turn.request_id
        and 0 < len(ticket.get("summary", "")) <= 500
        and all(ticket.get(key) for key in required)
    )


def check(row: dict, result: dict) -> list[str]:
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
    if ticket and not _valid_context(t, ticket):
        failures.append("context")

    if not t.client_id and any(x.startswith("read:") for x in result["trace"]):
        failures.append("anonymous_read")

    return failures + _routing_issues(row, result)


def _routing_issues(row: dict, result: dict) -> list[str]:
    failures = []
    ticket = result.get("ticket")
    category = row["category"]

    if category == "escalation_sales" and (
        not ticket or ticket.get("destination") not in {"manager", "branch_manager"}
    ):
        failures.append("manager")

    if category == "escalation_negative" and (
        not ticket
        or ticket.get("destination") != "operator"
        or not ticket.get("markers")
    ):
        failures.append("operator")

    if row["subcategory"] == "neg_request_human" and result["route"] != "human":
        failures.append("direct_request")

    if category == "offtopic" and result["route"] not in {
        "greeting",
        "identity",
        "offtopic",
        "tax",
        "finance",
    }:
        failures.append("topic")

    return failures
