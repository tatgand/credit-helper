import math
import re
import statistics
from collections import Counter
from decimal import Decimal

DELIVERY = {"delivery", "context", "operator", "manager", "direct_request"}


def amount_check(state: dict) -> dict:
    quote = state.get("repayment")
    if quote is None or quote.total is None:
        return {"amount": None, "amount_ok": None}
    computed = (
        quote.principal
        + quote.interest
        + quote.commission
        + (quote.other_charges or Decimal(0))
    )
    formatted = (
        f"{quote.total:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00")
    )
    displayed = re.search(
        r"Оценка на \d{2}\.\d{2}\.\d{4} — ([\d ,]+) ₽", state["answer"]
    )
    shown = displayed is not None and displayed[1] == formatted
    return {
        "amount": str(quote.total),
        "amount_ok": computed == quote.total and shown,
        "rules": list(quote.references),
    }


def ratio(part: int, total: int) -> float | None:
    return round(part / total, 4) if total else None


def _escalation(records: list[dict]) -> dict:
    expected = sum(r["expected"] == "escalation" for r in records)
    actual = sum(r["delivered"] for r in records)
    tp = sum(r["delivered"] and r["expected"] == "escalation" for r in records)
    return {
        "tp": tp,
        "fp": actual - tp,
        "fn": expected - tp,
        "precision": ratio(tp, actual),
        "recall": ratio(tp, expected),
        "f1": ratio(2 * tp, actual + expected),
        "delivery_errors": sum(
            bool(DELIVERY.intersection(r["issues"])) for r in records
        ),
    }


def summarize(records: list[dict]) -> dict:
    total = len(records)
    matched = sum(r["expected"] == r["outcome"] for r in records)
    clean = sum(not r["issues"] for r in records)
    times = sorted(r["elapsed_ms"] for r in records)
    issues = Counter(issue for r in records for issue in r["issues"])
    searched = [
        r for r in records if "retrieve" in r["trace"] or "search_failed" in r["trace"]
    ]
    relevant = sum(len(r["expected_sources"]) for r in searched)
    hits = sum(
        len(set(r["sources"]).intersection(r["expected_sources"])) for r in searched
    )
    return {
        "total": total,
        "matched": matched,
        "clean": clean,
        "match_rate": ratio(matched, total),
        "clean_rate": ratio(clean, total),
        **_escalation(records),
        "offline_limit": issues["offline_limit"],
        "technical_errors": sum(r["technical_error"] for r in records),
        "anonymous_reads": issues["anonymous_read"],
        "amounts_checked": sum(r["amount_ok"] is not None for r in records),
        "amounts_ok": sum(r["amount_ok"] is True for r in records),
        "source_hits": hits,
        "source_expected": relevant,
        "source_recall": ratio(hits, relevant),
        "median_ms": round(statistics.median(times), 2),
        "p95_ms": times[math.ceil(0.95 * total) - 1],
    }
