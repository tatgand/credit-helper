"""Общий отбор для гибридного и резервного поиска."""
from collections import Counter
from dataclasses import replace
import re

import numpy as np

from .documents import FILES
from .index import tokens

ALIASES = {
    "Бизнес-Оборот": r"оборотн|бизнес[ -]оборот",
    "Бизнес-Развитие": r"инвест|бизнес[ -]развит|оборудован",
    "Бизнес-Лимит": r"овердрафт|бизнес[ -]лимит",
    "Бизнес-Старт": r"бизнес[ -]старт|экспресс|самозанят",
    "Бизнес-Перезагрузка": r"бизнес[ -]перезагруз|рефинанс|перевести .*кредит",
}
EARLY_REPAYMENT = r"досроч|раньше срока|чдп|пдп"
SYNONYMS = {
    r"доллар|евро|\bвалют": "валюта кредитования",
    r"снова|повторн|заново": "повторная подача",
    r"миллион|млн": "сумма руб",
    r"залог|первоначальн.*взнос": "обеспечение",
    r"истори.*кредит|кредитн.*истори": "БКИ",
    r"еще документ|дополнител.*документ": "дозапрос",
    r"зарплат[уы]|на что (?:можно )?потратить|целевое использование": "ограничения целевого использования",
    r"зарплат[уы]": "заработная плата",
    r"нерезидент": "резидентство резидент",
    r"документ|\bготовить|приносить": "базовый перечень",
    r"самозанят": "соответствие продуктов сегментам клиентов",
    r"подавать|подать": "каналы подачи особенности подачи по продуктам",
    r"выписк": "выписки финансовая прозрачность",
    r"зарплатный проект": "упрощенный перечень",
    r"подписан": "подписать договор",
    r"отказали": "учет отказов",
    r"реструктурир": "реструктуризация",
    r"в каких случаях|основани": "перечень оснований",
    r"(?:документ|бумаг|справк).*реструктур|реструктур.*(?:документ|бумаг|справк)": "документальное подтверждение основания",
    r"пересмотр графика|изменить график": "реструктуризация изменение графика платежей",
    r"комисси.*выдач|выдач.*комисси": "сводная таблица комиссий",
    r"ставк": "процентная ставка условия",
    r"сколько раз": "количество ограничение",
    r"досроч.*частич|частич.*досроч": "чдп",
    r"быстр|один день": "автоматизированный процесс бизнес-старт",
    r"субсиди|льготн.*ставк": "программы поддержки",
    r"сократ.*срок|уменьш.*платеж": "способ пересчета чдп",
}


def products_for_amount(amount, sections):
    """Используем диапазоны из регламентов, если подходит ровно один продукт."""
    matched = []
    for s in sections:
        if s.product and not s.overview and s.ref.startswith(FILES[0]):
            limits = re.search(r"\| (?:Сумма|Лимит) \| от ([\d ]+) до ([\d ]+) руб", s.body)
            if limits:
                lo, hi = (int(x.replace(" ", "")) for x in limits.groups())
                if lo <= amount <= hi:
                    matched.append(s.product)
    return matched if len(matched) == 1 else []


def loan_closure(q):
    """В продолжении диалога клиент может опустить слово «кредит»."""
    if re.search(r"\b(?:закрою|закрыть)\b[^,.?!]*\b(?:кредит|заем|займ|долг)\b", q):
        return True
    implicit = r"\bзакрою\b(?: сейчас| сегодня| его| полностью)*\s*(?:[,?.!]|$|в одну сумму|какая|сколько)"
    return bool(re.search(implicit, q) and re.search(r"сумм|сколько", q))


def terms(q, sections):
    names = [name for name, pattern in ALIASES.items() if re.search(pattern, q)]
    extra = [word for pattern, word in SYNONYMS.items() if re.search(pattern, q)]
    if loan_closure(q):
        extra.append("полное досрочное погашение")
    elif re.search(EARLY_REPAYMENT, q):
        extra.append("досрочное погашение")
    amount = re.search(r"\b(\d{1,6})\s*(?:млн|миллион)", q)
    if amount:
        extra.append(amount[1] + "000000")
        if not names and "выручк" not in q:
            names = products_for_amount(int(amount[1]) * 1_000_000, sections)
    return tokens(" ".join([q] + names + extra)), names


def fuse(lexical, semantic):
    scores = Counter()
    for values in (lexical, semantic):
        if values is None:
            continue
        for position, i in enumerate(np.argsort(-values, kind="stable")[:20], 1):
            if values[i] > 0:
                scores[int(i)] += 1 / (60 + position)
    return scores


def required(q):
    """Форматы, от которых зависит агент, и общие правила с исключениями."""
    if "счет" in q and re.search("месяц|старт|давно|открыт|срок", q):
        return [(1, "2.4.3"), (1, "3.5")]
    if re.search(r"эквайринг|ипотек|на жилье|лизинг|аккредитив|кэшбэк|бонус|как физлиц|"
                 r"обслуживани\w* (расчетного )?счета|комисси.*перевод", q):
        return [(5, "8.5.1")]
    if re.search(r"(?:другого банка|банк[ае]? [xх]) .*ставк|налогов\w* (?:выгод|совет)|"
                 r"по налогам|партнер.*долях", q):
        return [(5, "6.2")]
    if re.search(r"субсиди|госпрограмм|программ.*льготн", q):
        return [(4, "7.2"), (5, "6.2")]
    if re.search(r"выручк.*миллиард|средн\w+ бизнес", q):
        return [(1, "1.2")]
    if re.search(r"цитир|ссыл.*пункт", q) and re.search(r"объяс|значит|зачем|почему", q):
        return [(5, "4.3.5"), (5, "9.2")]
    if "скоринг" in q or "рейтинг" in q:
        return [(1, "4.1"), (2, "7.2")]
    if "просроч" in q:
        return [(4, "4.3.3"), (4, "4.3.2"), (4, "4.3.1")]
    if "реструктур" in q and "погас" in q:
        return [(4, "4.3.2")]
    if re.search("долгов.*нагруз|сезон", q):
        return [(1, "2.2.5"), (1, "3.4")]
    closure = loan_closure(q)
    if closure or re.search(EARLY_REPAYMENT, q) or re.search("полн.*погаш", q):
        if re.search(r"\bчас(?:а|ов)?\b|успеть|исполн|врем|интернет-банк|сроки? (?:для )?подачи", q):
            channel = "4.2.2" if "отделени" in q else "4.2.1"
            return [(3, "4.2"), (3, "4.2.3"), (3, channel)]
        if closure:
            return [(3, "5.1"), (3, "3")]
        if re.search("сколько|сумм|рассчит|закрыть", q):
            return [(3, "5.1"), (3, "5.2"), (3, "3")]
    if re.search("статус|рассматрива|решени|sla|когда одобр|где заявка", q) and "реструктур" not in q:
        return [(2, "4.2"), (2, "5.1")]
    if "страхован" in q and "залог" in q:
        return [(2, "3.5"), (5, "6.2")]
    if re.search(r"какие (?:у вас )?(?:есть )?(кредит|продукт)|линейк\w* кредит", q) and not any(
            re.search(p, q) for p in ALIASES.values()):
        return [(1, f"2.{i}.1") for i in range(1, 6)]
    return []


def activity_terms(by_ref):
    """Сравнение по линейке из исходных строк, включая продукт за пределами топ-5."""
    rows = [s for s in by_ref.values() if s.ref.startswith(FILES[0] + "#2.")
            and "Требования к заёмщику" in s.heading and s.product]
    root = by_ref.get(FILES[0] + "#2")
    lines = [f"{s.product} (п. {s.ref.split('#')[1]}) — {line.strip('- ')}" for s in rows
             for line in s.body.splitlines() if "срок ведения" in line.lower()]
    if root and lines:
        return [replace(root, body="\n".join(lines)), *rows[:4]]
    return []


def topic_file(q, names):
    if re.search("реструктур|каникул|пересмотр графика|изменить график", q):
        return FILES[3]
    if loan_closure(q) or re.search(EARLY_REPAYMENT, q):
        return FILES[2]
    if re.search(r"заяв|одобр|отказ|документ|паспорт|подписан|подать|\bготовить|решени", q):
        return FILES[1]
    if names or re.search("ставк|выручк|лимит|кредит|валют|резидент", q):
        return FILES[0]
    return None


def rank(sections, q, words, names, lexical, semantic):
    by_ref = {s.ref: s for s in sections}
    fixed = [FILES[i-1] + "#" + section for i, section in required(q)]
    if fixed and (fixed[0].startswith(FILES[4]) or "скоринг" in q or "рейтинг" in q
                  or fixed[-1].startswith(FILES[4])):
        return [by_ref[r] for r in fixed if r in by_ref]
    if not names and re.search(r"срок ведения|возраст бизнеса|лет.*работать фирм|бизнесу (?:полгода|\d+ мес)", q):
        comparison = activity_terms(by_ref)
        if comparison:
            return comparison

    topic = topic_file(q, names)
    best = lexical.max()
    # BM25 зависит от размера корпуса. Вне темы слабого совпадения с текстом
    # недостаточно, но точное совпадение с названием пункта полезно и в малой базе.
    if not fixed and not topic and semantic is not None and semantic.max() < .28:
        return []
    if not fixed and best < (1 if topic else 5) and (semantic is None or semantic.max() < .45):
        title = sections[lexical.argmax()].heading
        if best <= 0 or not set(tokens(q)).intersection(tokens(title)):
            return []
    scores = fuse(lexical, semantic)
    priority = {}
    query_terms = set(words)
    for i, score in scores.items():
        s = sections[i]
        if topic:
            score *= 1.5 if s.ref.startswith(topic) else 0.85
        if s.product and names:
            score *= 1.35 if s.product in names else .45
        if s.overview and s.product in names:
            score *= 1.5
        if lexical[i] > 0:
            # Учитываем точные термины в заголовке и силу лексического совпадения.
            heading = set(tokens(s.heading.split(" / ")[-1])[1:])
            overlap = len(query_terms.intersection(heading))
            score *= 1 + lexical[i] / best + .35 * min(overlap, 3)
            if len(heading) >= 2 and heading <= query_terms:
                score *= 2
        priority[s.ref] = score
    # Поднять обзор для лучшего тематического пункта, даже если его длинный
    # текст получил пониженный BM25. Не подмешивать разделы других продуктов.
    for ref in sorted(priority, key=priority.get, reverse=True)[:3]:
        parent = by_ref.get(by_ref[ref].parent)
        if parent and parent.overview and (parent.product or parent.ref.count(".") > 1):
            priority[parent.ref] = max(priority.get(parent.ref, 0), priority[ref] * .92)
    # Один переход по ссылке. При равной релевантности выше условие продукта.
    for ref in sorted(priority, key=priority.get, reverse=True)[:3]:
        for link in sections_by_link(by_ref, ref, names):
            priority[link.ref] = priority.get(link.ref, 0) + 0.01
    refs = dict.fromkeys(fixed + sorted(priority, key=priority.get, reverse=True))
    return [by_ref[r] for r in refs if r in by_ref][:5]


def sections_by_link(by_ref, ref, names):
    for target in by_ref[ref].links:
        s = by_ref.get(target)
        if s and (not names or not s.product or s.product in names):
            yield s
