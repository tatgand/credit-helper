import argparse
import json
from dataclasses import dataclass
from pathlib import Path

ROUTING = {"escalation_sales", "escalation_negative", "offtopic"}
COMMANDS = {"all", "routing", "eval"}


@dataclass(frozen=True)
class Selection:
    ids: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    retry_from: Path | None = None


def add_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--id", action="extend", nargs="+", help="Один или несколько ID"
    )
    parser.add_argument("--category", action="extend", nargs="+", help="Категории QA")
    parser.add_argument("--retry-from", type=Path, help="Предыдущий results.jsonl")
    parser.add_argument("--all", action="store_true", help="Полный набор для eval")


def options(args: argparse.Namespace) -> Selection:
    filtered = args.id or args.category or args.retry_from
    if args.command != "eval" and (filtered or args.all):
        raise ValueError("Для фильтров используйте команду eval.")
    if args.command == "eval" and bool(filtered) == args.all:
        raise ValueError(
            "Выберите --all или укажите --id, --category либо --retry-from."
        )

    return Selection(tuple(args.id or ()), tuple(args.category or ()), args.retry_from)


def load_rows(path: Path) -> list[dict]:
    rows = []
    seen = set()

    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue

        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}, строка {number}: повреждён JSON") from exc

        key = row.get("id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key or key in seen:
            raise ValueError(f"{path.name}, строка {number}: нет ID или повтор ID")

        seen.add(key)
        rows.append(row)

    return rows


def _validate(values: set[str], known: set[str], label: str) -> None:
    if unknown := values - known:
        raise ValueError(f"Неизвестные {label}: {', '.join(sorted(unknown))}")


def select(rows: list[dict], scope: str, choice: Selection) -> list[dict]:
    if scope not in COMMANDS:
        raise ValueError("Неизвестный режим оценки")

    ids = set(choice.ids)
    categories = ROUTING if scope == "routing" else set(choice.categories)
    known = {row["id"] for row in rows}
    _validate(ids, known, "ID")
    if choice.categories:
        _validate(categories, {row["category"] for row in rows}, "категории")

    if choice.retry_from:
        previous = load_rows(choice.retry_from)
        failed = {r["id"] for r in previous if r.get("issues")}
        _validate(failed, known, "ID прошлого запуска")
        rows = [r for r in rows if r["id"] in failed]

    selected = [
        row
        for row in rows
        if (not ids or row["id"] in ids)
        and (not categories or row["category"] in categories)
    ]

    if not selected:
        raise ValueError("Нет сценариев, соответствующих выборке.")

    return selected
