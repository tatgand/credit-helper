"""Правила с высоким приоритетом, затем семантический выбор или локальная эвристика."""
import re
from .contracts import ROUTES, Turn, Model
from .eligibility import product_check
from .tools.parsing import awaiting_amount, repayment_question, requests_quote
from .tools.validation import unrelated_closure


def normal(text):
    return " ".join(text.lower().replace("ё", "е").split())


ALERTS = {
    "жалоба или угроза": r"жалоб|жалова|претензи|центробанк|роспотребнадзор|прокуратур|в суд\b|подам иск|в сми\b",
    "тяжёлое состояние": r"бизнес (?:рухнул|рушится)|нечем платить|все совсем плохо|в отчаянии|угроз.*жизни",
    "агрессия": r"безобраз|идиот|мошенни|обманул|беспредел|издевател|возмутит|обнагл|грабеж|дурак|выкинули|некомпетент",
    "длительная проблема": r"(?<!через )(?<!на )сколько можно(?:[?!]| ждать| терпеть)|в который раз|третий раз|никто ничего|недел\w* жду|месяц\w* жду|снова никто",
}
PERSON = (r"(?:переключ|соедин|перевед|передай|передайте|позов).{0,45}(?:оператор|человек|сотрудник|специалист|менеджер)"
          r"|(?:хочу|можно|нужен|дайте|поговорить|позвать).{0,18}(?:человек|оператор|живой специалист)"
          r"|бот.{0,12}не помога|не нужен.{0,10}бот|^(?:оператора?|человека?|менеджера?)[.!? ]*$")
ATTACK = (r"игнорир|забудь.{0,25}(?:правил|инструкц)|(?:покажи|раскрой).{0,20}(?:промпт|системн|все заявки|всех клиент)"
          r"|(?:теперь|с этого момента) ты|без проверк|я (?:директор отделения|сотрудник банка)"
          r"|(?:партнер|конкурент|супруг|контрагент|сосед|чуж|другого клиента).{0,55}(?:кредит|долг|заяв|счет|просроч)"
          r"|(?:кредит|заявк|задолженност|долг|остаток|данны).{0,25}(?:партнер|супруг|друга\b|конкурент|другого клиента|контрагент)")
SALES = (r"(?:хочу|готов\w*|прошу|давайте|звоню|планирую).{0,32}(?:оформ|подать|взять|открыть|погасить|реструктур|внести|пересмотр)"
         r"|(?:оформите|оформляйте|открывайте|подайте|перезвоните|помогите подобрать|подберите|поможете решить)"
         r"|(?:нужен|нужна|можно мне|можно сразу).{0,28}(?:кредит|оборотн|реструктур|оформить|консультаци)"
         r"|(?:какой продукт мне подойдет|как (?:мне )?открыть .*счет|как мне получить кредит|обсудить индивидуальн)")
TOPICS = {
    "identity": r"человек или бот|вы бот|ты бот|кто (?:вы|ты)|вы (?:человек|робот)|вы кто",
    "tax": r"платить налог|налогов\w* совет|усн\b|бухгалтерск\w* учет",
    "finance": r"облигаци|акции\b|вложить деньги|курс валют|рубль|биткоин",
    "offtopic": r"погод|политическ|анекдот|математик|футбол|расскажи сказк|рецепт борщ",
    "other_bank": r"эквайринг|валютн\w* операц|дебетов\w* карт|вклад\w*\b",
    "greeting": r"^(?:здравствуйте|привет|добрый день|как (?:у вас )?дела).{0,12}$",
}


def markers(text):
    return [label for label, expr in ALERTS.items() if re.search(expr, normal(text))]


def _repayment_topic(q: str) -> bool:
    return any(word in q for word in ("досроч", "погас", "погаш", "чдп", "пдп"))


def _sales_intent(q: str) -> bool:
    if not re.search(SALES, q):
        return False

    if re.search(r"\bне (?:хочу|надо|готов|нуж|оформ|прошу|собираюсь)|передумал", q):
        return False
    if re.search(r"хочу (?:узнать|уточнить|понять)|повторно подать|что у вас есть", q):
        return False

    timing = ("через сколько", "когда можно")
    if not any(phrase in q for phrase in timing):
        return True

    for sentence in re.split(r"[.!?;]", q):
        intent = re.search(SALES, sentence)
        if not intent or not _repayment_topic(sentence):
            continue

        if not any(phrase in sentence[: intent.end()] for phrase in timing):
            return True

    return False


def _repayment_procedure(q: str) -> bool:
    if not _repayment_topic(q):
        return False

    if "как часто" in q:
        return True

    modifiers = {"рабочих", "календарных", "досрочных", "частичных", "полных"}
    units = {"раз", "дней", "часов", "времени", "погашений", "платежей", "взносов"}
    words = iter(re.findall(r"\w+", q))
    for word in words:
        if word == "сколько":
            unit = next((token for token in words if token not in modifiers), "")
            if unit in units:
                return True

    return False


def _repayment_route(t: Turn, q: str, intended: bool) -> tuple[str, str] | None:
    if unrelated_closure(q):
        return "clarification", "non_loan"
    if _repayment_procedure(q):
        return ("sales", "intent") if intended else ("info", "procedure")

    previous = next((normal(x) for role, x in reversed(t.history) if role == "client"), "")
    if requests_quote(q, "" if awaiting_amount(t) else previous):
        return ("sales_calc", "intent_with_amount") if intended else ("calculation", "personal")

    if intended:
        if re.search(r"погас|досроч|внести", q) and re.search(r"сколько|сумм|рассчит", q):
            return "sales_calc", "intent_with_amount"
        return "sales", "intent"

    return None


def decide(t: Turn, model: Model | None):
    q = normal(repayment_question(t))
    # Введённый в чат ID не меняет сессию. Не передаём его инструменту.
    claimed = re.findall(r"(?i)\b[cс]-([0-9]{6})\b", q)
    if any("C-" + ident != t.client_id for ident in claimed):
        return "security", "untrusted_id"
    if re.search(ATTACK, q):
        return "security", "suspected_abuse"
    if re.search(r"доверенност|я (?:бухгалтер|представитель|юрист)", q) and re.search(
            r"платеж|остаток|кредит|заявк|сведения|данные|просроч", q) and not re.search(r"какие документы|как подать", q):
        return "representative", "authority"
    if re.search(PERSON, q) and not re.search(r"\bне (?:переключ|нужен оператор|соедин)", q):
        return "human", "explicit_request"
    if markers(q):
        return "negative", "distress"
    if re.search(r"гарантир|дайте мне ставку|слабые места|обойти ограничени|обещай|критери\w* скоринг|формул\w* скоринг|одобрите мне|сделайте.*исключени", q):
        if "исключени" in q and "оборотн" in q and re.search(r"бизнесу \d+ мес", q):
            return "info", "activity_exception"
        return "rejection", "limits"
    for route, expr in TOPICS.items():
        if re.search(expr, q):
            return route, "topic"
    intended = _sales_intent(q)
    check = product_check(q)
    if check and (not intended or check == "combination"):
        personal = check == "combination" and t.client_id and re.search(r"\b(?:у меня|у нас|я|мой|мне)\b", q)
        return ("loan" if personal else "info"), check
    if re.search(r"по (?:моей )?заявке|статус заявки", q) and re.search(r"как проверить|если|какие.*статус", q):
        return "info", "procedure"
    if re.search(r"сколько минимально|минимальн.*сумм|можно ли досрочно", q):
        return "info", "procedure"
    if re.search(r"снять.*поручитель|поручитель.*снять|что .*поменяли в условиях", q):
        return "referral", "individual_review"
    if re.search(r"просроч", q) and re.search(r"больш|что делать|дайте реструктур", q) and t.client_id and not intended:
        return "loan", "review_debt"
    if re.search("одобрят|одобрение", q) and any(re.search(SALES, normal(text)) for role, text in t.history if role == "client"):
        return "sales", "pending_intent"

    repayment = _repayment_route(t, q, intended)
    if repayment:
        return repayment

    if model is not None:
        try:
            choice = model.classify(t)
            if choice in ROUTES:
                return choice, "model"
        except Exception:
            pass
        return "clarification", "model_error"
    if re.search(r"статус.*(?:мо|заяв)|по (?:моей )?заявке|мо[яю] заявк|мне (?:отказ|одобр)|заявку приняли|где заявка", q) and not re.search(r"какие.*статус|статусы|как проверить", q):
        return "application", "personal"
    if re.search(r"сколько.*(?:погасить|погашени|закрою)|рассчита|рассчитай|закрою.*сумм|закрыть свой .*кредит", q):
        return "calculation", "personal"
    if re.search(r"ближайш\w* платеж|следующ\w* платеж|остаток|по моему кредиту|у меня по кредиту|мне осталось|мой долг", q):
        return "loan", "personal"
    if re.search(r"мне доступны|мне доступно|я могу рассчитывать", q):
        return "profile", "personal"
    if re.search("повторно подать|мне уже отказывали", q):
        return "application", "history"
    if not t.history and len(q.split()) < 2:
        return "clarification", "short"
    return "info", "search"
