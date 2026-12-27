from pathlib import Path

from .contracts import DATA
from .evaluation.checks import check, turn_from_case
from .evaluation.reporting import write_reports
from .evaluation.runner import Graph, run
from .evaluation.selection import ROUTING, Selection, load_rows, select

OWN = ROUTING
__all__ = ["OWN", "check", "evaluate", "turn_from_case"]


def evaluate(
    graph: Graph,
    scope: str,
    folder: Path,
    resume: bool = False,
    selection: Selection | None = None,
) -> dict:
    rows = select(load_rows(DATA / "qa/qa.jsonl"), scope, selection or Selection())
    records = run(graph, rows, folder, resume)
    return write_reports(folder, records, rows)
