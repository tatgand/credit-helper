"""Базовые адаптеры для совместной отладки. Контракты замены — в contracts.py."""
from contextlib import closing
from collections import Counter
import math
from pathlib import Path
import re
import sqlite3

from .contracts import DATA, Passage
from .routing import normal


class SQLiteBank:
    QUERIES = {
        "application": """SELECT product_code, application_date, status, decision_date
                          FROM applications WHERE client_id=? ORDER BY application_date DESC""",
        "loan": """SELECT product_name, principal_outstanding, interest_rate, next_payment_date,
                   next_payment_amount, months_passed, overdue_days, overdue_amount
                   FROM credit_products WHERE client_id=? ORDER BY contract_id""",
        "profile": """SELECT legal_form, industry, registration_date, annual_revenue,
                      current_debt_load, has_account_in_bank, account_open_date
                      FROM clients WHERE client_id=?""",
    }

    def __init__(self, path: Path = DATA / "clients/clients.sqlite"):
        self.path = path

    def read(self, client_id, kind):
        if not client_id or kind not in self.QUERIES:
            raise ValueError("Нет доступа к запрошенным данным")
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            day = db.execute("SELECT value FROM generation_metadata WHERE key='today'").fetchone()[0]
            return [dict(row, as_of=day) for row in db.execute(self.QUERIES[kind], (client_id,))]


def tokens(text):
    return {w[:6] for w in re.findall("[а-яa-z0-9]+", normal(text))
            if len(w) > 3 and w not in {"какие", "можно", "меня", "какой", "какая", "хочу", "сколько"}}


class LocalSearch:
    """Простой лексический поиск по заголовкам и тексту. Нет доступа к разметке QA."""
    def __init__(self, directory: Path = DATA / "documents"):
        self.index = []
        self.freq = Counter()
        for file in sorted(directory.glob("0[1-5]_*.md")):
            levels = {}
            blocks = re.split(r"(?m)^(?=#{2,4} )", file.read_text(encoding="utf-8"))
            for block in blocks:
                title, _, body = block.partition("\n")
                match = re.match(r"^(#{2,4}) (\d+(?:\.\d+)*)\. ", title)
                if not match:
                    continue
                depth, number = len(match[1]), match[2]
                levels = {k: v for k, v in levels.items() if k < depth}
                levels[depth] = title.strip("# ")
                if file.name.startswith("01_") and (number.startswith("4.") or number in {"4", "3.6"}):
                    continue
                body = "\n".join(line for line in body.splitlines() if not re.search(
                    r"скоринг|рейтинг|стоп-фактор|балл|модел[ьи] оценки", line, re.I))
                if not body.strip(" \n-"):
                    continue
                heading = " / ".join(levels.values())
                text = heading + "\n" + body.strip()
                ids = tokens(text)
                self.index.append((file.name, number, ids, tokens(heading), text))
                self.freq.update(ids)

    def search(self, query) -> list[Passage]:
        if not self.index:
            raise FileNotFoundError("Нет регламентов")
        q = normal(query)
        words = tokens(q)
        priority = []
        if "счет" in q and ("месяц" in q or "старт" in q):
            priority += [("01", "2.4.3"), ("01", "3.5")]
        if "нагруз" in q or "сезон" in q:
            priority += [("01", "3.4"), ("01", "2.2.5")]
        if "заяв" in q and re.search(r"статус|срок|решени|рассматр", q):
            priority += [("02", "5.1"), ("02", "4.2")]
        if "досроч" in q or "закро" in q or "закрыть" in q:
            priority += [("03", "5.1"), ("03", "5.2"), ("03", "2.2.1"), ("03", "2.1.1")]
        if "просроч" in q:
            priority += [("04", "4.3.3")]
        if "реструктур" in q and "погас" in q:
            priority += [("04", "4.3.2")]
        if re.search(r"какие (?:у вас )?(?:есть )?(кредит|продукт)", q):
            priority += [("01", f"2.{i}.1") for i in range(1, 6)]
        if "документ" in q and re.search(r"\bип\b", q):
            priority += [("02", "3.2")]
        ranked = []
        for file, section, ids, headers, text in self.index:
            key = (file[:2], section)
            score = sum(math.log(1 + len(self.index)/self.freq[w]) *
                        (3 if w in headers else 1) for w in words & ids)
            if key in priority:
                score += 1000 - 50 * priority.index(key)
            if score:
                ranked.append((score, {"ref": file + "#" + section, "text": text}))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [p for _, p in ranked[:5]]
