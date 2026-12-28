import re
from datetime import date, timedelta
from decimal import Decimal

from ..contracts import Turn
from .models import RepaymentRequest
from .repayment import AMOUNT_PROMPT
from .validation import RUBLES, check_currency, check_date_remainder

DATE_TOKEN = re.compile(r"\b(?:\d{4}-\d\d-\d\d|\d{1,2}\.\d{1,2}\.\d{4})\b")
RELATIVE = re.compile(r"\b(?:послезавтра|завтра|сегодня|через \d+ (?:день|дня|дней))\b")

MONEY = re.compile(
    r"(?<![\w.,])(?P<number>[+-]?(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?)"
    r"\s*(?P<scale>тыс(?:яч[аиу]?)?|млн|миллион(?:а|ов)?|[кk])?(?!\w)"
)

PARTIAL = re.compile(r"частич|чдп\b|сократ\w* срок|уменьш\w* (?:платеж|срок)")
DEPOSIT = re.compile(r"внес[ту]|вношу|взнос")
FULL = re.compile(r"полност|полн\w* (?:досроч|погаш)|закр(?:ыть|ою|ой)|пдп\b|весь долг")


def awaiting_amount(turn: Turn) -> bool:
    if len(turn.history) < 2:
        return False

    (sender, previous), (role, prompt) = turn.history[-2:]
    return (
        sender == "client"
        and role == "assistant"
        and prompt.endswith(AMOUNT_PROMPT)
        and bool(PARTIAL.search(previous.lower()))
    )


def repayment_question(turn: Turn) -> str:
    if not awaiting_amount(turn):
        return turn.question

    text = " ".join(turn.question.lower().split()).rstrip(".!")
    amount = MONEY.search(text)
    if not amount:
        return turn.question

    prefix = text[: amount.start()].strip(" :—")
    if prefix not in {"", "внесу", "вношу", "взнос", "сумма", "сумма взноса"}:
        return turn.question
    if text[amount.end() :].strip(". ") not in RUBLES | {""}:
        return turn.question

    previous = turn.history[-2][1]
    return f"{previous} {turn.question}"


def requests_quote(question: str, previous: str = "") -> bool:
    if "реструктур" in question:
        return False

    subject = re.search(
        r"досроч|погаш|погас|закрыть кредит|закрою|чдп\b|пдп\b", question
    )
    deposit = PARTIAL.search(question) or DEPOSIT.search(question)
    follow_up = deposit and re.search(r"досроч|погаш|погас", previous)
    amount = bool(re.search(r"\d", DATE_TOKEN.sub("", question)))

    if follow_up and amount:
        return True
    if not subject:
        return False

    if amount and (deposit or re.search(r"\d\s*(?:тыс|млн|миллион|руб|₽)", question)):
        return True

    return bool(
        re.search(
            r"рассчит|посчита|сколько|сумм\w* (?:на|для|погаш)|точн\w* сумм", question
        )
    )


def _parse_day(token: str, as_of: date) -> date:
    if "." in token:
        day, month, year = map(int, token.split("."))
        return date(year, month, day)

    if "-" in token:
        return date.fromisoformat(token)

    if token.startswith("через"):
        return as_of + timedelta(days=int(token.split()[1]))
    return as_of + timedelta(days={"сегодня": 0, "завтра": 1, "послезавтра": 2}[token])


def _dates(text: str, as_of: date) -> tuple[date, date | None, str]:
    last = None
    last_label = None
    execution = None

    for match in re.finditer(f"{DATE_TOKEN.pattern}|{RELATIVE.pattern}", text):
        try:
            day = _parse_day(match.group(), as_of)
        except (ValueError, OverflowError) as exc:
            raise ValueError("Уточните дату в формате ДД.ММ.ГГГГ.") from exc

        prefix = text[: match.start()]
        label = re.search(
            r"последн\w* платеж(?:а)?(?: был)?(?: от)?\s*[:—-]?\s*$", prefix
        )
        if label:
            if last:
                raise ValueError("Укажите одну дату последнего платежа.")
            last = day
            last_label = label
        elif execution is not None:
            raise ValueError("Укажите одну дату досрочного погашения.")
        else:
            execution = day

    if last_label:
        text = text[: last_label.start()] + " " + text[last_label.end() :]

    rest = RELATIVE.sub(" ", DATE_TOKEN.sub(" ", text))
    if re.search(
        r"\bчерез (?!интернет|приложение|отделение|банк|мобильн)|\bвчера\b|"
        r"\b(?:понедельник|вторник|среду|четверг|пятниц|суббот|воскресень)|"
        r"\b(?:следующ|ближайш)\w* (?:недел|месяц|год|выходн)|"
        r"\d+\s*(?:янв|фев|мар|апр|ма[яй]|ию[нл]|авг|сен|окт|ноя|дек)",
        rest,
    ):
        raise ValueError("Укажите дату погашения в формате ДД.ММ.ГГГГ.")

    check_date_remainder(rest)
    return execution or as_of, last, rest


def _amount(text: str) -> Decimal | None:
    matches = list(MONEY.finditer(text))
    if not matches and not re.search(r"\d", text):
        return None

    remainder = MONEY.sub("", text)
    if len(matches) != 1 or re.search(
        r"\d|%|доллар|евро|копе|юан|тенге|фунт|[$€£¥]|\b(?:usd|eur|gbp|cny|kzt|коп)\b",
        remainder,
    ):
        raise ValueError("Укажите одну сумму взноса в рублях без других чисел.")

    match = matches[0]
    check_currency(text[: match.start()], text[match.end() :])
    number, scale = match.groups()
    if re.search(r"[-−]\s*$", text[: matches[0].start()]):
        raise ValueError("Укажите положительную сумму взноса.")

    value = Decimal(number.replace(" ", "").replace(",", "."))
    if len(value.as_tuple().digits) > 16:
        raise ValueError("Проверьте размер взноса в рублях.")

    if not scale:
        return value
    return value * (1_000_000 if scale.startswith("м") else 1_000)


def parse_repayment(question: str, as_of: date) -> RepaymentRequest:
    text = " ".join(question.lower().replace("ё", "е").replace("−", "-").split())
    when, last, rest = _dates(text, as_of)
    rest = re.sub(r"\b[cс]-\d{6}\b", "", rest)
    amount = _amount(rest)

    partial = bool(PARTIAL.search(rest)) or amount is not None
    if partial and FULL.search(rest):
        raise ValueError("Уточните, нужно ли погасить долг полностью или частично.")
    if not partial and DEPOSIT.search(rest) and not FULL.search(rest):
        raise ValueError("Уточните, нужно ли погасить долг полностью или частично.")
    if not partial and not re.search(r"досроч|погас|погаш|закр|пдп\b", rest):
        raise ValueError("Уточните, какой расчёт вам нужен.")

    return RepaymentRequest(
        partial=partial,
        amount=amount,
        execution_date=when,
        bank_demand=bool(
            re.search(r"по требованию банка|банк (?:по)?треб(?:овал|ует)", text)
        ),
        last_payment_date=last,
        exact=bool(re.search(r"\bточн(?:о|ую|ая|ый|ые)\b|до копейк", text)),
        shorten_term=bool(re.search(r"сократ\w* срок|уменьш\w* срок", text)),
    )
