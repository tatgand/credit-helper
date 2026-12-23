from datetime import date
from decimal import Decimal, ROUND_CEILING
import re
from .contracts import PRIVATE
from .routing import normal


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
    if route in PRIVATE:
        return result(s, "Для проверки ваших данных войдите в интернет-банк или приложение банка.", "clarification")
    outcome = route if route in {"rejection", "clarification"} else "info"
    return result(s, ANSWERS[route], outcome)


def money(amount):
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00") + " ₽"


def day(value):
    return date.fromisoformat(value).strftime("%d.%m.%Y")


def grounded(s, model):
    t, route = s["turn"], s["route"]
    q = normal(t.question)
    rows, docs = s.get("facts", []), s.get("docs", [])
    if s.get("error"):
        return result(s, TEMP)
    if route in PRIVATE | {"sales_calc"} and not rows:
        return result(s, "Не нашёл подходящей записи в вашем профиле. Уточните продукт или проверьте данные в интернет-банке.")
    if route in {"loan", "calculation", "sales_calc"} and len(rows) > 1:
        return result(s, "У вас несколько кредитов. По какому продукту нужен ответ?", "clarification")
    if route == "loan" and any(r["overdue_days"] > 90 for r in rows) and "просроч" in q:
        if any(d["ref"].startswith("04_") and d["ref"].endswith("#4.3.3") for d in docs):
            return dict(result(s, "При такой просрочке вопрос требует индивидуального рассмотрения."), route="referral")
    if route == "application" and re.search(r"статус|на каком этап|где заявка", q):
        if len(rows) > 1:
            return result(s, "У вас несколько заявок. Уточните дату подачи.", "clarification")
        row = rows[0]
        text = f'Заявка от {day(row["application_date"])}. Статус «{row["status"]}».'
        product = row["product_code"].split("_")[-1]
        aliases = {"RAZVITIE": "Развитие", "OBOROT": "Оборот", "START": "Старт",
                   "LIMIT": "Лимит", "PEREZAGRUZKA": "Перезагрузка"}
        for p in docs:
            if p["ref"].startswith("02_") and p["ref"].endswith("#4.2") and row["status"] == "На рассмотрении":
                for line in p["text"].splitlines():
                    if line.startswith("| Бизнес-" + aliases.get(product, "?")) and len(line.split("|")) >= 5:
                        term = line.split("|")[3].strip()
                        text += f" Ориентир для решения с момента приёма к рассмотрению — {term}. Точная дата пока неизвестна."
        return result(s, text)
    if route == "loan" and re.search(r"ближайш|следующ|остаток", q):
        row = rows[0]
        text = f'По кредиту «{row["product_name"]}» остаток основного долга составляет {money(row["principal_outstanding"])}.'
        if row.get("next_payment_date") and row.get("next_payment_amount") is not None:
            text += f' Следующий платёж {day(row["next_payment_date"])} на сумму {money(row["next_payment_amount"])}.'
        return result(s, text)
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
        principal = Decimal(str(row["principal_outstanding"]))
        if "частич" in q or "внести" in q:
            return result(s, "При частичном погашении взнос идёт на основной долг. Накопленные проценты списываются дополнительно.")
        if any(d["ref"].startswith("03_") and d["ref"].endswith("#5.1") for d in docs):
            if row["product_name"] in {"Бизнес-Оборот", "Бизнес-Развитие", "Бизнес-Старт", "Бизнес-Перезагрузка"}:
                fee = Decimal(0)
                detail = ""
                if row["product_name"] == "Бизнес-Развитие" and row["months_passed"] < 6:
                    fee = max(Decimal(50000), principal * Decimal("0.02"))
                    detail = f" Комиссия {money(fee)} включена. Уведомить банк нужно минимум за 10 рабочих дней."
                elif row["product_name"] == "Бизнес-Развитие":
                    detail = " Комиссии и предварительного уведомления нет."
                return result(s, f"Предварительно {money(principal + fee)} плюс проценты с последнего платежа и иные платежи по договору, если они есть.{detail} Точную сумму на дату операции покажет интернет-банк.", "calculation")
        return result(s, f'Основной долг — {money(row["principal_outstanding"])}. Для точного расчёта нужны дата погашения и начисленные проценты. Проверьте сумму в интернет-банке.', "clarification")
    if not docs and not rows:
        return result(s, "В доступных документах нет подтверждения. Уточните условия у менеджера.")
    if model is not None:
        try:
            text = model.respond(t, route, docs, rows)
        except Exception:
            return result(s, TEMP, error="model_answer")
        if re.search(r"гарантирую|переключаю|передал[аи]? (?:заявку|обращение)|заявк\w* (?:одобрена|подана)|скорингов\w* (?:балл|рейтинг)|введите код|одобряем|обращение зарегистрировано|перевожу вас|запрос передан", normal(text)):
            return result(s, "Не могу подтвердить эти сведения. Уточните их у специалиста.", "rejection", "guard")
        return result(s, text)
    # Автономный режим объясняет только те правила, которые удалось извлечь однозначно.
    refs = {p["ref"].split("#")[-1]: p["text"].replace("*", "") for p in docs if p["ref"].startswith("01_")}
    if "счет" in q and "старт" in q:
        common = re.search(r"не менее (\d+) месяцев", refs.get("3.5", ""))
        special = re.search(r"счёта в Банке — не менее (\d+) месяцев", refs.get("2.4.3", ""))
        if common and special:
            return result(s, f"Общий минимальный срок обслуживания счёта — {common[1]} мес. Для «Бизнес-Старт» действует исключение — от {special[1]} мес. Банк отдельно проверит остальные требования.")
    if all(f"2.{i}.1" in refs for i in range(1, 6)):
        return result(s, "\n".join(refs[f"2.{i}.1"].split(" / ")[1].split(". ", 1)[-1] + " — " +
                                   refs[f"2.{i}.1"].split("\n", 1)[1].split("\n")[0] for i in range(1, 6)))
    return result(s, "В автономном режиме не могу подтвердить ответ. Для консультации обратитесь к менеджеру.", error="offline_limit")
