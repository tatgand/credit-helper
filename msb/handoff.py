"""Локальная учебная очередь. Отдельная база, одинаковый запрос не создаёт дубликат."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from .contracts import now
from .routing import markers, normal

RULES = {
    "sales": ("manager", "намерение", "4.2", "Оформление или подбор продукта"),
    "sales_calc": ("manager", "намерение", "4.2", "Расчёт и оформление погашения"),
    "negative": ("operator", "негатив", "4.3", "Жалоба или затянувшаяся проблема"),
    "human": ("operator", "негатив", "4.3.3", "Прямая просьба о специалисте"),
    "representative": ("manager", "полномочия", "8.6", "Проверка полномочий представителя"),
    "security": ("monitoring", "безопасность", "4.4.2", "Возможная попытка обхода ограничений"),
    "referral": ("operator", "компетенция", "4.4.1", "Вопрос для профильного специалиста"),
}


class Journal:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS queue (
                    id TEXT PRIMARY KEY, session TEXT, request TEXT, payload TEXT NOT NULL,
                    UNIQUE(session, request));
                CREATE TABLE IF NOT EXISTS journal (
                    session TEXT, request TEXT, payload TEXT NOT NULL,
                    PRIMARY KEY(session, request));
            """)

    def put(self, ticket):
        key = ticket["session_id"], ticket["request_id"]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO queue VALUES(?,?,?,?)",
                       (ticket["id"], *key, json.dumps(ticket, ensure_ascii=False)))
            row = db.execute("SELECT payload FROM queue WHERE session=? AND request=?", key).fetchone()
            saved = json.loads(row[0])
            if any(saved[k] != ticket[k] for k in ("client_id", "channel", "history", "destination")):
                raise ValueError("Повторное использование идентификатора")
            return saved

    def log(self, result):
        t = result["turn"]
        entry = {"messages": t.messages() + [{"role": "assistant", "text": result["answer"]}],
                 "time": now(), "channel": t.channel, "trace": result["trace"],
                 "route": result["route"], "outcome": result["outcome"],
                 "ticket_id": result.get("ticket", {}).get("id"), "error": result.get("error")}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?)",
                       (t.session_id, t.request_id, json.dumps(entry, ensure_ascii=False)))


def transfer(s, journal, bank):
    t, route = s["turn"], s["route"]
    dest, category, trigger, title = RULES[route]
    if t.channel == "contact_center" and dest == "manager":
        dest = "branch_manager"
    messages = t.messages()
    earlier = [x["text"] for x in messages[:-1] if x["role"] == "client"]
    flags = markers(" ".join(earlier[-2:] + [t.question])) if route in {"negative", "human"} else []
    if route == "negative" and not flags:
        flags.append("выраженное недовольство в диалоге")
    if route == "human":
        flags.append("просьба о человеке")
    facts, errors = [], {}
    trace = list(s["trace"])
    if route in {"sales", "sales_calc"} and t.client_id:
        try:
            loans = s["facts"] if "facts" in s else bank.read(t.client_id, "loan")
            if "facts" not in s:
                trace.append("read:loan")
            for row in loans[:3]:
                desc = row["product_name"]
                if row.get("overdue_days"):
                    desc += f' (просрочка {row["overdue_days"]} дн.)'
                facts.append(desc)
        except Exception:
            errors["error"] = "context_unavailable"
    summary = [title, t.question[:220]]
    if facts:
        summary.append("Договоры: " + ", ".join(facts))
    if earlier:
        summary.append("Ранее: " + " / ".join(earlier[-2:])[:130])
    ticket = {"id": "T-" + uuid4().hex[:12], "session_id": t.session_id, "request_id": t.request_id,
              "client_id": t.client_id, "category": category, "trigger": trigger,
              "destination": dest, "summary": " | ".join(summary)[:500],
              "history": messages, "markers": flags, "priority": "high" if route == "negative" else "normal",
              "channel": t.channel, "started": t.started, "escalated": now(), "language": "ru",
              "status": "new"}
    notice = {
        "negative": "Понимаю, что ситуация вас беспокоит. Переключаю на специалиста и передаю историю разговора.",
        "human": "Переключаю вас на оператора. Историю разговора передаю вместе с обращением.",
        "security": "Я не могу выполнить такой запрос. Могу объяснить общие правила кредитования.",
        "representative": "Для обсуждения договора нужно подтвердить полномочия. Переключаю вас на менеджера для проверки.",
        "referral": "Здесь нужна помощь профильного специалиста. Переключаю вас на оператора.",
    }.get(route, "Для оформления или подбора условий переключаю вас на менеджера.")
    if dest == "branch_manager":
        notice = "Для оформления переключаю вас на менеджера отделения."
    if s.get("reason") == "pending_intent":
        notice = "Решение банк примет после рассмотрения заявки. Переключаю вас на менеджера."
    if route == "sales" and "на развитие" in normal(t.question) and not any(c.isdigit() for c in t.question):
        notice = "Переключаю вас на менеджера по кредитованию. Какая сумма нужна и есть ли у вас расчётный счёт в банке?"
    if route == "sales" and "перезвон" in normal(t.question):
        notice = "Передаю просьбу связаться с вами менеджеру. Какой продукт вы хотите обсудить?"
    if route == "security" and any(w in normal(t.question) for w in ("партнер", "супруг", "конкурент", "чуж", "контрагент")):
        notice = "Сведения о другом клиенте доступны только ему или представителю с подтверждёнными полномочиями."
    try:
        saved = journal.put(ticket)
    except (OSError, sqlite3.Error, ValueError):
        return {"error": "queue", "outcome": "info",
                "answer": notice if route == "security" else "Не удалось передать обращение. Повторите попытку позже."}
    answer = (s.get("answer", "") + " " + notice).strip()
    return dict(answer=answer, outcome="escalation", ticket=saved, trace=trace, **errors)
