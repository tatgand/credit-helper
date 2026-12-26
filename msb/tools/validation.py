from itertools import pairwise
from string import punctuation
from unicodedata import category

PERIODS = ("месяц", "недел", "квартал", "выходн", "год")
MONTHS = (
    "январ",
    "феврал",
    "март",
    "апрел",
    "май",
    "мая",
    "мае",
    "июн",
    "июл",
    "август",
    "сентябр",
    "октябр",
    "ноябр",
    "декабр",
)

RUBLES = {"руб", "рубль", "рубля", "рублей", "рублях", "rub", "₽"}
AFTER_AMOUNT = frozenset(
    [
        "по",
        "на",
        "за",
        "для",
        "в",
        "при",
        "с",
        "со",
        "и",
        "то",
        "из",
        "до",
        "вместо",
        "чтобы",
        "как",
        "что",
        "сколько",
        "если",
        "а",
        "к",
        "без",
    ]
)

ACTIONS = ("внес", "внош", "погас", "погаш", "досроч", "частич", "сократ", "уменьш")


def _short_date(word: str) -> bool:
    day, separator, month = word.partition(".")
    return (
        separator == "."
        and 1 <= len(day) <= 2
        and day.isdecimal()
        and month.isdecimal()
        and len(month) == 2
        and 1 <= int(day) <= 31
        and 1 <= int(month) <= 12
    )


def check_date_remainder(text: str) -> None:
    words = text.split()
    for i, word in enumerate(words):
        token = word.strip(punctuation)
        unit = words[i + 1].strip(punctuation) if i + 1 < len(words) else ""
        scaled = unit in RUBLES or unit.startswith(("тыс", "миллион", "млн"))

        if token.startswith(PERIODS + MONTHS) or (_short_date(token) and not scaled):
            raise ValueError("Уточните дату погашения в формате ДД.ММ.ГГГГ.")
        if token[:1].isdigit() and ("/" in token or "-" in token):
            raise ValueError("Уточните дату погашения в формате ДД.ММ.ГГГГ.")


def _unknown_unit(word: str) -> bool:
    return (
        word not in RUBLES
        and word not in AFTER_AMOUNT
        and not word.startswith(ACTIONS + ("российск",))
    )


def _foreign_currency(text: str) -> bool:
    words = [w.strip(punctuation) for w in text.split()]
    for word in words:
        if len(word) == 3 and word.isascii() and word.isalpha() and word != "rub":
            return True

    return any(
        unit in RUBLES
        and modifier.endswith(("ских", "ские", "ском"))
        and not modifier.startswith("российск")
        for modifier, unit in pairwise(words)
    )


def check_currency(before: str, after: str) -> None:
    error = "Укажите взнос в российских рублях."
    if any(category(c) == "Sc" and c != "₽" for c in before + after):
        raise ValueError(error)
    if _foreign_currency(before) or _foreign_currency(after):
        raise ValueError(error)

    suffix = after.strip(punctuation + " ").split()
    if suffix and _unknown_unit(suffix[0].strip(punctuation)):
        raise ValueError(error)


def unrelated_closure(text: str) -> bool:
    text = text.lower().replace("ё", "е")
    words = {w.strip(punctuation) for w in text.split()}
    objects = {"счет", "счета", "карту", "карта", "карты", "вклад", "вклада", "депозит"}

    if not any(w.startswith(("закр", "погас", "погаш")) for w in words):
        return False

    if "со счета" in text or "с расчетного счета" in text:
        objects.discard("счета")
    if "с карты" in text:
        objects.discard("карты")

    return bool(words & objects)
