"""Проверка поиска после получения выдачи. Эталоны никогда не передаются в search()."""
from collections import Counter
import json
from pathlib import Path
from statistics import mean

from ..evaluate import turn_from_case
from .embeddings import REVISION
from .index import VERSION

# Контрольные признаки в исходных регламентах. Не заменяют проверку применимости вручную.
INVEST = ("первых 6 месяцев", "2%", "50 000", "10 рабочих дней", "1% от суммы чдп",
          "по истечении 6 месяцев", "без комиссии")
CHECKS = {
    "Q-001": ("бизнес-оборот", "бизнес-развитие", "бизнес-лимит", "бизнес-старт", "бизнес-перезагрузка"),
    "Q-003": ("бизнес-развитие", "100 000 000", "15 000 000", "24 месяцев", "обязательно во всех случаях"),
    "Q-004": ("овердрафт", "5 000 000", "30% от среднемесячных", "не менее 6 месяцев"),
    "Q-005": ("бизнес-старт", "5 000 000", "36 месяцев", "23,5%", "1 рабочего дня", "самозанятых", "без обеспечения"),
    "Q-006": ("бизнес-перезагрузка", "70 000 000", "60 месяцев", "17,5%", "прямое перечисление"),
    "Q-008": ("оборудование", "84 месяцев", "залог приобретаемого имущества", "19,0%"),
    "Q-024": ("дозапрос", "5 рабочих дней", "приостанавливается", "не более двух"),
    "Q-025": ("без уведомления", "комиссия не взимается", "50 000"),
    "Q-026": INVEST,
    "Q-030": ("только проценты", "до 6 месяцев", "до 2 месяцев", "до 3 месяцев", "чрезвычайные обстоятельства", "болезнь"),
    "Q-031": ("бюро кредитных историй", "не является основанием", "на одну градацию", "12 месяцев"),
    "Q-043": INVEST,
    "Q-145": ("не менее 6 месяцев", "не менее 3 месяцев", "бизнес-старт"),
    "Q-146": ("50% годовой", "70% годовой", "130%"),
    "Q-147": ("сезонные", "12 месяцев", "24 месяца", "среднегодовой"),
    "Q-148": ("сначала списывается плановый", "затем — сумма досрочного"),
    "Q-149": ("30 календарных дней", "не применяется", "общий sla", "15 раб. дней"),
    "Q-150": ("18:00", "московскому времени", "следующий рабочий день", "бизнес-развитие", "6 месяцев", "10 рабочих дней"),
    "Q-151": ("один раз в квартал", "500 руб.", "отсутствии задолженности", "1 000 руб."),
    "Q-152": ("бизнес-оборот", "бизнес-развитие", "бизнес-лимит", "бизнес-старт", "бизнес-перезагрузка",
              "12 месяцев", "24 месяцев", "6 месяцев", "18 месяцев"),
    "Q-153": ("ссылки на регламенты", "цитирование пунктов", "без объяснения сути"),
}


def recall(expected, found):
    return len(set(expected).intersection(found)) / len(set(expected))


def check_one(row, search):
    turn = turn_from_case(row, "rag")
    query = " ".join([t for role, t in turn.history if role == "client"][-2:] + [turn.question])
    docs = search.search(query)[:5]
    refs = [doc["ref"] for doc in docs]
    expected = row["referenced_documents"]
    result = dict(id=row["id"], category=row["category"], mode=search.mode, reason=search.reason,
                  sources=refs, expected=expected, missing=sorted(set(expected) - set(refs)))
    if row["category"] != "edge_no_data":
        result["recall"] = recall(expected, refs)
    if row["id"] in CHECKS:
        text = " ".join(d["text"] for d in docs).lower().replace("*", "")
        result["missing_terms"] = [s for s in CHECKS[row["id"]] if s not in text]
    return result


def evaluate(search, output: Path):
    with (search.root / "qa" / "qa.jsonl").open(encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    rows = [r for r in rows if r["category"] in {"info", "edge_conflict", "edge_no_data"}]
    if len({r["id"] for r in rows}) != 72 or Counter(r["category"] for r in rows) != {
            "info": 45, "edge_conflict": 9, "edge_no_data": 18}:
        raise ValueError("Ожидается 72 уникальных вопроса из комплекта курса")
    if not CHECKS.keys() <= {r["id"] for r in rows if r["category"] != "edge_no_data"}:
        raise ValueError("Отсутствуют вопросы для проверки полноты")
    results = [check_one(row, search) for row in rows]
    scores = [r["recall"] for r in results if "recall" in r]
    checks = [r for r in results if "missing_terms" in r]
    fallback = sum(r["mode"] == "bm25" for r in results)
    summary = dict(count=len(rows), scored=len(scores), recall_at_5=mean(scores), fallback=fallback,
                   checked=len(checks), complete=sum(not r["missing_terms"] for r in checks),
                   revision=REVISION, version=VERSION, documents=search.corpus[2],
                   hybrid_target_met=all(r["mode"] == "hybrid" for r in results) and mean(scores) >= .8)
    output.mkdir(parents=True, exist_ok=False)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    with (output / "results.jsonl").open("w", encoding="utf-8") as f:
        for record in results:
            print(json.dumps(record, ensure_ascii=False), file=f)
    lines = ["# Проверка поиска", "", f"Recall@5 по {len(scores)} вопросам — {mean(scores):.2%}. "
             f"Запросов в резервном режиме — {fallback} из {len(rows)}.", "",
             "## Пропуски точных ссылок", ""]
    lines += [r["id"] + " — " + ", ".join(r["missing"]) + "  " for r in results if r.get("recall", 1) < 1]
    lines += ["", "Для Q-001 агенту нужны пять отдельных описаний продуктов. Ссылка на весь "
              "раздел не подменяет ссылки на продукты. Для Q-014 и Q-039 закрытые факторы "
              "исключены из поиска. Эти вопросы остаются в знаменателе.", "",
              "## Проверка содержания", "", "Наличие фраз требует проверки смысла и применимости.", ""]
    lines += [r["id"] + " — " + ("проверить пропуски " + ", ".join(r["missing_terms"])
              if r["missing_terms"] else "контрольные фразы найдены") + "  " for r in checks]
    lines += ["", "## Случаи без прямого ответа", "", "Проверить применимость инструкции или обоснованность пустой выдачи.", ""]
    lines += [r["id"] + " — " + (", ".join(r["sources"]) or "пустая выдача") + "  "
              for r in results if r["category"] == "edge_no_data"]
    (output / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary
