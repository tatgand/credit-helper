import re
from itertools import pairwise

from ..routing import normal

ACTIVE_STATUSES = {
    "Принята",
    "На рассмотрении",
    "Требуется уточнение",
    "Одобрена",
    "Одобрена с условиями",
}

PRODUCTS = {
    "BUSINESS_OBOROT": "Бизнес-Оборот",
    "BUSINESS_RAZVITIE": "Бизнес-Развитие",
    "BUSINESS_LIMIT": "Бизнес-Лимит",
    "BUSINESS_START": "Бизнес-Старт",
    "BUSINESS_PEREZAGRUZKA": "Бизнес-Перезагрузка",
}

CREDIT_ALIASES = {
    "инвест": "BUSINESS_RAZVITIE",
    "инвестиционн": "BUSINESS_RAZVITIE",
    "экспресс": "BUSINESS_START",
    "оборотн": "BUSINESS_OBOROT",
}
CREDIT_ENDINGS = ("ый", "ого", "ому", "ым", "ом", "ые", "ых", "ыми")


def _credit_modifier(word: str) -> str:
    for ending in CREDIT_ENDINGS:
        if word.endswith(ending):
            return word.removesuffix(ending)
    return word


def mentioned_products(question: str) -> set[str]:
    words = re.findall(r"\w+", normal(question))
    text = "-".join(words)
    codes = {code for code, name in PRODUCTS.items() if name.lower() in text}

    if "овердрафт" in text:
        codes.add("BUSINESS_LIMIT")

    for modifier, noun in pairwise(words):
        if not noun.startswith("кредит"):
            continue

        code = CREDIT_ALIASES.get(_credit_modifier(modifier))
        if code:
            codes.add(code)

    return codes


def _application_dates(question: str) -> set[str]:
    dates = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question))
    for day, month, year in re.findall(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", question):
        dates.add(f"{year}-{month.zfill(2)}-{day.zfill(2)}")
    return dates


def asks_status(question: str) -> bool:
    return bool(
        re.search(r"статус|на каком этап|где (?:моя )?заявка", normal(question))
    )


def select_records(kind: str, question: str, rows: list[dict]) -> list[dict]:
    codes = mentioned_products(question)

    if kind == "loan" and codes:
        names = {PRODUCTS[code] for code in codes}
        return [row for row in rows if row["product_name"] in names]

    if kind != "application" or not asks_status(question):
        return rows

    if codes:
        rows = [row for row in rows if row["product_code"] in codes]

    dates = _application_dates(question)
    if dates:
        rows = [row for row in rows if row["application_date"] in dates]

    active = [row for row in rows if row["status"] in ACTIVE_STATUSES]
    return active or rows


def _loan_fields(question: str) -> set[str]:
    fields = {"as_of", "product_name"}

    if re.search(r"просроч|задолж|долг|все нормально|реструктур", question):
        fields.update(("overdue_days", "overdue_amount"))
    if re.search(r"долг|остат|задолж|остал|овердрафт|закры", question):
        fields.add("principal_outstanding")
    if re.search(r"платеж|график", question):
        fields.update(("next_payment_date", "next_payment_amount"))

    if re.search(r"ставк|процент", question):
        fields.add("interest_rate")
    if re.search(r"срок|законч|прошло|рефинанс", question):
        fields.add("months_passed")

    return fields


def _profile_fields(question: str) -> set[str]:
    if re.search(r"когда открыт|срок счета|давно открыт|есть ли у меня счет", question):
        return {"as_of", "has_account_in_bank", "account_open_date"}
    if re.search(r"отрасл|сезон", question):
        return {"as_of", "legal_form", "industry"}

    return {
        "as_of",
        "legal_form",
        "industry",
        "registration_date",
        "annual_revenue",
        "current_debt_load",
        "has_account_in_bank",
        "account_open_date",
    }


def _project(row: dict, fields: set[str]) -> dict:
    if row.get("overdue_days") and row.get("overdue_amount") == 0:
        fields = fields - {"overdue_days", "overdue_amount"}
    return {key: value for key, value in row.items() if key in fields}


def model_facts(route: str, question: str, rows: list[dict]) -> list[dict]:
    if route == "application":
        fields = {
            "as_of",
            "product_code",
            "status",
            "application_date",
            "decision_date",
        }
    elif route == "loan":
        fields = _loan_fields(normal(question))
    elif route == "profile":
        fields = _profile_fields(normal(question))
    else:
        return []

    return [_project(row, fields) for row in rows]
