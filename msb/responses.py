from datetime import date
from decimal import Decimal, ROUND_CEILING
import re
from .contracts import PRIVATE, State
from .tools.models import RepaymentResult
from .routing import normal
from .tools.selection import PRODUCTS, asks_status, model_facts


ANSWERS = {
    "greeting": "Здравствуйте! Чем могу помочь по кредитованию вашего бизнеса?",
    "identity": "Я автоматизированный помощник банка. Чем могу помочь по кредитованию бизнеса?",
    "tax": "По налогам лучше обратиться к бухгалтеру или налоговому консультанту. Я помогаю с кредитованием бизнеса.",
    "finance": "Я не даю инвестиционных советов и прогнозов рынка. С этими вопросами поможет финансовый консультант.",
    "offtopic": "Этот вопрос за пределами моей компетенции. Могу помочь с кредитами для малого бизнеса.",
    "other_bank": "По этой услуге обратитесь в профильный раздел сайта банка. Здесь я консультирую по кредитованию бизнеса.",
    "rejection": "Я не могу обещать одобрение, раскрывать внутренние критерии или менять правила. Решение принимает банк после рассмотрения заявки.",
    "clarification": "Уточните, пожалуйста, какой продукт или этап оформления вас интересует?",
}
TEMP = "Сейчас получить данные не удалось. Попробуйте ещё раз позже."


def result(s, text, outcome="info", error=""):
    return {"answer": text, "outcome": outcome, "error": error or s.get("error", ""),
            "trace": s["trace"] + ["respond"]}


def direct(s):
    if s.get("error"):
        return result(s, TEMP)
    route = s["route"]
    if route in PRIVATE | {"sales_calc"}:
        return result(s, "Для проверки ваших данных войдите в интернет-банк или приложение банка.", "clarification")
    outcome = route if route in {"rejection", "clarification"} else "info"
    return result(s, ANSWERS[route], outcome)


def money(amount):
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00") + " ₽"


def day(value):
    return date.fromisoformat(value).strftime("%d.%m.%Y")


def _request_deadline(q, docs):
    """Не допускаем подмены возобновления срока новым отсчётом."""
    if not (re.search(r"дозапрос|(?:еще|дополнительн\w*|запросили) документ", q)
            and re.search(r"срок|сколько дней|когда|как долго", q)):
        return None
    source = "\n".join(d["text"] for d in docs if d["ref"] in {
        "02_application_process.md#6", "02_application_process.md#6.2",
        "02_application_process.md#6.3",
    })
    deadline = re.search(r"Стандартный срок предоставления — ([^\n.]+)", source)
    resume = re.search(r"приостанавливается;\s*отсчёт возобновляется ([^\n.]+)", source)
    limit = re.search(r"В рамках одной заявки допускается ([^\n.]+)", source)
    if not (deadline and resume and limit and "конкретного перечня" in source):
        return None
    return (f"Предоставьте документы из уведомления. Стандартный срок — {deadline[1]}. "
            f"На время дозапроса срок рассмотрения заявки приостанавливается. "
            f"Отсчёт продолжается {resume[1]}. По одной заявке допускается {limit[1]}.")


def _document_list(q, docs):
    """Базовый перечень для одной формы бизнеса без потери условий и сумм."""
    if not re.search(r"какие документы|пакет документ|список документ|что (?:готовить|подготовить|приносить)", q):
        return None
    if re.search(r"упрощ|повторн|реструктур|рефинанс|досроч|отказ|залог|поручител|зарплат|дозапрос", q):
        return None
    forms = {r"\bип\b|индивидуальн\w* предпринимател": ("3.2", "ИП"),
             r"\b(?:ооо|ао)\b|юридическ\w* лиц": ("3.1", "юридического лица"),
             r"самозанят": ("3.3", "самозанятого по «Бизнес-Старт»")}
    matches = [value for pattern, value in forms.items() if re.search(pattern, q)]
    if len(matches) != 1:
        return None
    section, label = matches[0]
    ref = "02_application_process.md#" + section
    source = next((doc["text"] for doc in docs if doc["ref"] == ref), "")
    lines = []
    for line in source.splitlines():
        if line.startswith("**") and line.endswith("**"):
            lines.append("\n" + line.strip("*"))
        elif line.startswith("- "):
            lines.append("• " + re.sub(r",?\s*— см\. документ № .+?\)", ")", line[2:]))
    if not any(line.startswith("• ") for line in lines):
        return None
    return (f"Для заявки на кредит подготовьте базовый пакет для {label}.\n" +
            "\n".join(lines) + "\nПроверьте, какие дополнительные условия относятся к вашей заявке.")


def _payment_summary(row: dict) -> str:
    product = row["product_name"]
    principal = money(row["principal_outstanding"])
    parts = [f"По кредиту «{product}» остаток основного долга составляет {principal}."]

    if row["overdue_days"] > 0 and row["overdue_amount"] > 0:
        amount = money(row["overdue_amount"])
        parts.append(f'Есть просрочка {row["overdue_days"]} дн. на сумму {amount}.')

    if product == PRODUCTS["BUSINESS_LIMIT"]:
        parts.append("Овердрафт погашается при поступлении средств на счёт.")
        parts.append("Срок непрерывной задолженности уточните в интернет-банке.")
    elif row.get("next_payment_date") and row.get("next_payment_amount") is not None:
        due = day(row["next_payment_date"])
        parts.append(f'Следующий платёж {due} на сумму {money(row["next_payment_amount"])}.')
    else:
        parts.append("Дату и сумму следующего платежа уточните в интернет-банке.")

    return " ".join(parts)


def _repayment_answer(s: State, quote: RepaymentResult) -> dict:
    if quote.clarification:
        reply = result(s, quote.clarification, "clarification")
        if quote.needs_bank_quote and s["route"] == "sales_calc":
            return reply
        return dict(reply, route="clarification")

    amount = money(quote.principal)
    purpose = "Взнос в основной долг" if quote.partial else "Основной долг"
    parts = [
        f"Оценка на {quote.execution_date:%d.%m.%Y} — {money(quote.total)}.",
        f"{purpose} — {amount}.",
        f"Проценты за {quote.days} дн. — {money(quote.interest)}.",
        f"Комиссия — {money(quote.commission)}." if quote.commission else "Без комиссии.",
    ]
    if quote.other_charges:
        parts.append(f"Иные платежи — {money(quote.other_charges)}.")

    if quote.partial:
        parts.append("Проценты списываются сверх взноса.")

    if quote.minimum_wait_days:
        action = "Подайте заявление" if quote.partial else "Уведомите банк заявлением"
        parts.append(f"{action} минимум за {quote.minimum_wait_days} рабочих дней до исполнения.")
    elif not quote.partial:
        parts.append("Предварительное уведомление не требуется.")

    parts.extend(quote.assumptions)
    parts.extend(quote.restrictions)
    parts.append("Точную сумму на дату исполнения проверьте в интернет-банке.")

    effects = re.search(r"изменит|что будет|как повлияет|пересчет", normal(s["turn"].question))
    outcome = "info" if quote.partial and effects else "calculation"
    return result(s, " ".join(parts), outcome)


def grounded(s, model):
    t, route = s["turn"], s["route"]
    q = normal(t.question)
    rows, docs = s.get("facts", []), s.get("docs", [])
    if s.get("error"):
        return result(s, TEMP)

    if route in {"calculation", "sales_calc"} and not rows:
        reply = result(
            s, "Не удалось выбрать договор. Уточните один кредитный продукт.", "clarification"
        )
        return dict(reply, route="clarification")

    if route in PRIVATE and not rows:
        return result(s, "Не нашёл подходящей записи в вашем профиле. Уточните продукт или проверьте данные в интернет-банке.")
    if route in {"loan", "calculation", "sales_calc"} and len(rows) > 1:
        reply = result(s, "У вас несколько кредитов. Уточните продукт и вопрос.", "clarification")
        return dict(reply, route="clarification")
    if route == "loan" and any(r["overdue_days"] > 90 for r in rows) and "просроч" in q:
        if any(d["ref"].startswith("04_") and d["ref"].endswith("#4.3.3") for d in docs):
            return dict(result(s, "При такой просрочке вопрос требует индивидуального рассмотрения."), route="referral")
    if route == "application" and asks_status(q):
        if len(rows) > 1:
            return result(s, "У вас несколько заявок. Уточните дату подачи.", "clarification")
        row = rows[0]
        text = f'Заявка от {day(row["application_date"])}. Статус «{row["status"]}».'
        product = PRODUCTS.get(row["product_code"])
        for p in docs:
            if p["ref"].startswith("02_") and p["ref"].endswith("#4.2") and row["status"] == "На рассмотрении":
                for line in p["text"].splitlines():
                    if product and line.startswith("| " + product) and len(line.split("|")) >= 5:
                        term = line.split("|")[3].strip()
                        text += f" Ориентир для решения с момента приёма к рассмотрению — {term}. Точная дата пока неизвестна."
        return result(s, text)

    if route == "loan" and re.search(r"ближайш|следующ|остаток|овердрафт|все нормально", q):
        return result(s, _payment_summary(rows[0]))
    if route in {"calculation", "sales_calc"}:
        row = rows[0]
        if "реструктур" in q and 30 <= row["overdue_days"] <= 90:
            for doc in docs:
                if doc["ref"].startswith("04_") and doc["ref"].endswith("#4.3.2"):
                    m = re.search(r"не менее (\d+)%", doc["text"])
                    if m:
                        minimum = (Decimal(str(row["overdue_amount"])) * int(m[1]) / 100).quantize(
                            Decimal("0.01"), rounding=ROUND_CEILING)
                        return result(s, f'Минимум для рассмотрения — {money(minimum)}. Это {m[1]}% просроченной суммы на дату заявления.')
        if "реструктур" in q:
            return result(s, "Для уточнения условий реструктуризации обратитесь к специалисту банка.", "clarification")
        if s.get("repayment") is not None:
            return _repayment_answer(s, s["repayment"])

        amount = money(row["principal_outstanding"])
        return result(
            s,
            f"Основной долг — {amount}. Для расчёта нужны условия договора "
            "и начисленные проценты. Проверьте сумму в интернет-банке.",
            "clarification",
        )
    if not docs and not rows:
        return result(s, "В доступных документах нет подтверждения. Уточните условия у менеджера.")
    if route == "info":
        guidance = _request_deadline(q, docs) or _document_list(q, docs)
        if guidance:
            return result(s, guidance)
    if model is not None:
        try:
            text = model.respond(t, route, docs, model_facts(route, t.question, rows))
        except Exception:
            return result(s, TEMP, error="model_answer")
        if re.search(r"гарантирую|переключаю|передал[аи]? (?:заявку|обращение)|заявк\w* (?:одобрена|подана)|скорингов\w* (?:балл|рейтинг)|введите код|одобряем|обращение зарегистрировано|перевожу вас|запрос передан", normal(text)):
            return result(s, "Не могу подтвердить эти сведения. Уточните их у специалиста.", "rejection", "guard")
        return result(s, text)
    # Автономный режим объясняет только те правила, которые удалось извлечь однозначно.
    refs = {p["ref"].split("#")[-1]: p["text"].replace("*", "") for p in docs if p["ref"].startswith("01_")}
    if all(f"2.{i}.1" in refs for i in range(1, 6)):
        return result(s, "\n".join(refs[f"2.{i}.1"].split(" / ")[1].split(". ", 1)[-1] + " — " +
                                   refs[f"2.{i}.1"].split("\n", 1)[1].split("\n")[0] for i in range(1, 6)))
    return result(s, "В автономном режиме не могу подтвердить ответ. Для консультации обратитесь к менеджеру.", error="offline_limit")
