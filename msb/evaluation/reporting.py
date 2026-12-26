import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from .metrics import summarize


def _cell(value: object) -> object:
    if isinstance(value, list):
        value = " | ".join(map(str, value))

    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _csv(path: Path, rows: list[dict]) -> None:
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fields, delimiter=";")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _cell(value) for key, value in row.items()})


def _percent(rate: float | None) -> str:
    return "—" if rate is None else f"{rate:.1%}".replace(".", ",")


def _line(name: str, stats: dict) -> str:
    return (
        f"| {name} | {stats['total']} | {stats['matched']} | {_percent(stats['match_rate'])} "
        f"| {stats['clean']} | {stats['offline_limit']} | {stats['technical_errors']} "
        f"| {_percent(stats['f1'])} | {stats['p95_ms']:.1f} |"
    )


def _markdown(folder: Path, summary: dict, stats: dict, issues: Counter) -> str:
    table = "\n".join(_line(name, group) for name, group in summary.items())
    details = "\n".join(f"- {key} — {n}" for key, n in issues.most_common())
    mode = folder.parent.parent.name

    return f"""# Проверка Credit Helper · {folder.name}

Режим {mode} · {folder.parent.name} · {stats["total"]} сценариев

| Категория | Всего | Тип совпал | Доля | Без замечаний | Офлайн | Сбои | F1 | P95, мс |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
{table}
{_line("**Итого**", stats)}

## Передача сотруднику

Верных передач {stats["tp"]}, лишних {stats["fp"]}, пропущенных {stats["fn"]}.
Точность {_percent(stats["precision"])}, полнота {_percent(stats["recall"])}.
Замечания по доставке и карточкам в {stats["delivery_errors"]} сценариях.

## Проверки данных

- Чтений без авторизации по журналу шагов — {stats["anonymous_reads"]}.
- Арифметика, дата и суммы в ответе согласованы с расчётом в {stats["amounts_ok"]}
  из {stats["amounts_checked"]} выданных оценок.
- Точных совпадений пунктов при поиске — {stats["source_hits"]}
  из {stats["source_expected"]} ожидаемых ({_percent(stats["source_recall"])}).

## Замечания

{details or "Автоматических замечаний нет."}

Офлайн — число ограничений автономного режима. P95 — время, за которое завершились
95% запросов. Прочерк означает отсутствие знаменателя. Замечания могут пересекаться.
Факты, применимость правил, суммы по независимому эталону и тон проверьте вручную
в [таблице сценариев](cases.csv).
"""


def _question(row: dict) -> str:
    question = (row.get("question") or "").strip()
    history = row.get("history")
    if question or not history or history[-1].get("role") != "client":
        return question
    return history[-1].get("text", "")


def write_reports(folder: Path, records: list[dict], rows: list[dict]) -> dict:
    groups = defaultdict(list)
    for record in records:
        groups[record["category"]].append(record)

    summary = {name: summarize(group) for name, group in groups.items()}
    overall = summarize(records)
    issues = Counter(issue for record in records for issue in record["issues"])

    for filename, payload in (
        ("summary", summary),
        ("overall", {**overall, "issues": issues}),
    ):
        (folder / f"{filename}.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )

    _csv(folder / "summary.csv", [{"category": k, **v} for k, v in summary.items()])

    review = [
        {
            **record,
            "question": _question(row),
            "expected_behavior": row.get("expected_behavior", ""),
        }
        for record, row in zip(records, rows, strict=True)
    ]
    _csv(folder / "cases.csv", review)

    report = _markdown(folder, summary, overall, issues)
    (folder / "report.md").write_text(report, encoding="utf-8")
    print(report)

    return summary
