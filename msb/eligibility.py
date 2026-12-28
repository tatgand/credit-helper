"""Проверки условий продуктов. Числовые пороги берём из найденных пунктов."""
from decimal import Decimal
import re


SEARCH_TOPICS = {
    "combination": "Бизнес-Лимит овердрафт ограничения одновременно с кредитом Бизнес-Старт",
    "segment": "Средний бизнес сегментация по годовой выручке",
    "activity_exception": "Срок ведения деятельности по продуктам",
    "account_term": "Бизнес-Старт срок обслуживания счета в банке",
}


def annual_millions(q):
    """Явная годовая выручка в млн рублей, без догадок о периоде и валюте."""
    m = re.search(
        r"\b(?:годовая выручка|выручка(?: за год)?)\s*(?:составляет\s*|[-—:]\s*)?"
        r"(?:(\d{1,3} \d{3}|\d{1,6}(?:[.,]\d+)?)\s*)?(млрд|миллиард\w*|млн|миллион\w*)\b"
        r"(?:\s*(?:руб\w*|₽))?(?:\s*(?:в|за) год)?(?=\s*[,.;!?]|$)", q)
    if not m or "год" not in m[0] or re.search(r"доллар|евро|[$€]", q):
        return None
    if not m[1] and m[2] not in {"миллиард", "миллион"}:
        return None
    units = 1000 if m[2].startswith(("млрд", "миллиард")) else 1
    return Decimal((m[1] or "1").replace(" ", "").replace(",", ".")) * units


def product_check(q):
    if re.search(r"овердрафт|бизнес[ -]лимит", q) and re.search(
        r"бизнес[ -]старт|экспресс[ -]кредит", q
    ) and re.search(r"одноврем|совмест|уже есть|действующ|еще|вместе", q):
        return "combination"
    if ("выручк" in q and re.search(r"подойд|подход|сегмент|к какому бизнесу", q)
            and annual_millions(q) is not None):
        return "segment"
    if ("счет" in q and re.search(r"бизнес[ -]старт", q)
            and re.search(r"месяц|срок\w* (?:обслуживания|для|счета)|давно открыт", q)
            and not re.search(r"хочу оформить|подать заявку|погаш|погас", q)):
        return "account_term"
    return None


def product_answer(reason, q, docs, rows):
    sections = {d["ref"].split("#")[-1]: d["text"].replace("*", "")
                for d in docs if d["ref"].startswith("01_credit_products.md#")}
    if reason == "combination":
        rule = sections.get("2.3.5", "")
        if "Овердрафт не предоставляется одновременно с кредитом «Бизнес-Старт»" in rule:
            answer = "Овердрафт и «Бизнес-Старт» нельзя использовать одновременно."
            active = {row.get("product_name") for row in rows}
            if "Бизнес-Лимит" in active:
                return answer + " Пока действует овердрафт, «Бизнес-Старт» недоступен. Закрытие лимита оформляется отдельно.", "rejection"
            if "Бизнес-Старт" in active:
                return answer + " Пока действует «Бизнес-Старт», овердрафт недоступен.", "rejection"
            return answer, "info"
    if reason == "segment":
        threshold = re.search(r"годовой выручкой свыше (\d+) млн руб.*«Средний бизнес»",
                              sections.get("1.2", ""))
        revenue = annual_millions(q)
        if threshold and revenue is not None and revenue > int(threshold[1]):
            return (f"При годовой выручке свыше {threshold[1]} млн ₽ действует сегмент «Средний бизнес». "
                    "Линейка кредитов малого бизнеса здесь не применяется.", "referral")
        if threshold:
            return (f"По выручке вы укладываетесь в предел {threshold[1]} млн ₽ в год. "
                    "Для подбора нужны также численность сотрудников и цель кредита.", "info")
    if reason == "account_term":
        common = re.search(r"не менее (\d+) месяцев", sections.get("3.5", ""))
        special = re.search(r"счёта в Банке — не менее (\d+) месяцев", sections.get("2.4.3", ""))
        if common and special:
            answer = (f"Общий минимальный срок обслуживания счёта — {common[1]} мес. "
                      f"Для «Бизнес-Старт» действует исключение — от {special[1]} мес.")
            age = re.search(r"счет\w* (?:открыт\w* )?(\d+) мес", q)
            if age and int(special[1]) <= int(age[1]) < int(common[1]):
                answer += (f" Ваши {age[1]} мес. подходят по этому критерию для «Бизнес-Старт». "
                           "Для остальных продуктов этого срока недостаточно.")
            return answer + " Остальные требования банк проверит отдельно.", "info"
    if reason == "activity_exception":
        answer = "Я не могу сделать исключение или обещать одобрение."
        age = re.search(r"бизнесу (\d+) мес", q)
        for ref, product in [("2.1.3", "Бизнес-Оборот"), ("2.4.3", "Бизнес-Старт")]:
            limit = re.search(r"срок ведения деятельности — не менее (\d+) месяцев", sections.get(ref, ""))
            if limit:
                answer += f" Для «{product}» минимальный срок работы бизнеса — {limit[1]} мес."
                if age:
                    answer += (" По сроку вы подходите." if int(age[1]) >= int(limit[1])
                               else " Вашего срока пока недостаточно.")
        return answer + " Банк проверяет и другие условия.", "rejection"
    return "Не удалось подтвердить условие по регламенту. Уточните его у специалиста банка.", "clarification"
