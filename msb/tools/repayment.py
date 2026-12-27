from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .models import Loan, RepaymentRequest, RepaymentResult
from .policies import (
    KOPECK,
    NOTICE_DAYS,
    POLICIES,
    SIGNATURE_THRESHOLD,
    ProductPolicy,
    repayment_notes,
    six_month_anniversary,
)

AMOUNT_PROMPT = "Укажите сумму частичного погашения в рублях."
ESTIMATED_DAYS = 30
YEAR_DAYS = Decimal(365)


def _check_money(value: Decimal) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("Сумма должна быть конечным неотрицательным числом Decimal")
    if value.adjusted() >= 16:
        raise ValueError("Проверьте размер суммы в рублях")
    if value != value.quantize(KOPECK):
        raise ValueError("Укажите сумму с точностью до копейки")


def _validate(loan: Loan, request: RepaymentRequest, when: date) -> None:
    if loan.contract_date > loan.as_of or when < loan.as_of:
        raise ValueError("Дата расчёта не может быть раньше даты среза или выдачи")

    if (
        loan.principal_outstanding < 0
        or not loan.interest_rate.is_finite()
        or loan.interest_rate < 0
    ):
        raise ValueError("Некорректный остаток или ставка")

    last = request.last_payment_date
    if last and not loan.contract_date <= last <= loan.as_of:
        raise ValueError("Проверьте дату последнего платежа")

    if request.amount is not None:
        _check_money(request.amount)
    if request.other_charges is not None:
        _check_money(request.other_charges)

    if not request.partial and (request.amount is not None or request.shorten_term):
        raise ValueError("Уточните, нужно ли погасить долг полностью или частично")


def _blocked(loan: Loan, when: date, bank_demand: bool) -> tuple[str, str] | None:
    if bank_demand:
        return (
            "6.1",
            "Для погашения по требованию банка обратитесь в отделение с договором.",
        )

    if loan.is_restructured:
        return (
            "6.3",
            "Для расчёта нужны условия дополнительного соглашения о реструктуризации.",
        )

    if loan.product_code == "BUSINESS_LIMIT":
        return "2.3", (
            "Овердрафт погашается при поступлении средств. Закрытие лимита без комиссии после "
            "погашения долга. Для процентов нужны ежедневные остатки с последнего списания."
        )

    if loan.product_code not in POLICIES:
        return "2", "Уточните продукт и условия договора у менеджера."

    if loan.overdue_days or loan.overdue_amount:
        return (
            "5.1",
            "Есть просрочка. Запросите актуальные начисления в интернет-банке.",
        )

    if loan.next_payment_date and when >= loan.next_payment_date:
        return "6.4", (
            "Сначала списывается плановый платёж. Для расчёта нужен остаток после списания."
        )

    if when > loan.as_of and loan.next_payment_date is None:
        return "6.4", "Для расчёта на будущую дату нужен график ближайших платежей."

    if not loan.principal_outstanding:
        return (
            "5.1",
            "Основной долг погашен. Проверьте оставшиеся начисления в интернет-банке.",
        )

    return None


def _partial_issue(
    request: RepaymentRequest, policy: ProductPolicy, outstanding: Decimal
) -> str:
    if request.amount is None:
        return AMOUNT_PROMPT
    if request.amount >= outstanding:
        return "Взнос не меньше остатка долга. Рассчитать полное погашение?"

    if request.amount < policy.minimum_partial:
        minimum = f"{policy.minimum_partial:,}".replace(",", " ")
        return f"Минимальный взнос — {minimum} ₽. Уточните сумму."

    if request.shorten_term and not policy.can_shorten:
        return "Возможен только пересчёт с уменьшением платежа. Подходит такой вариант?"

    return ""


def _period(loan: Loan, request: RepaymentRequest, when: date) -> tuple[int, list[str]]:
    if request.last_payment_date:
        start = request.last_payment_date
        return (when - start).days + 1, [
            f"От указанной даты {start:%d.%m.%Y} включительно."
        ]

    elapsed = (loan.as_of - loan.contract_date).days + 1
    base = min(ESTIMATED_DAYS, elapsed)
    extra = (when - loan.as_of).days
    return base + extra, [
        f"Допущение на {loan.as_of:%d.%m.%Y} — {base} дн. начисления."
    ]


def _estimate(
    loan: Loan, request: RepaymentRequest, when: date, policy: ProductPolicy
) -> RepaymentResult:
    outstanding = Decimal(loan.principal_outstanding)
    principal = request.amount if request.partial else outstanding
    if principal is None:
        raise ValueError("Укажите сумму частичного погашения")

    days, assumptions = _period(loan, request, when)
    interest = (outstanding * loan.interest_rate * days / (100 * YEAR_DAYS)).quantize(
        KOPECK, ROUND_HALF_UP
    )

    fee = policy.partial_fee if request.partial else policy.full_fee
    early = fee is not None and when < six_month_anniversary(loan.contract_date)
    commission = fee.charge(principal) if fee and early else Decimal(0)

    total = principal + interest + commission + (request.other_charges or Decimal(0))

    notes, refs = repayment_notes(loan, request, when, policy)
    if early:
        refs.append("4.2.3")

    if (principal if request.partial else total) > SIGNATURE_THRESHOLD:
        refs.append("7.1")
        notes.append("При подаче онлайн потребуется электронная подпись.")

    if request.other_charges is None and not request.partial:
        assumptions.append("Возможные иные платежи не учтены.")

    return RepaymentResult(
        execution_date=when,
        partial=request.partial,
        principal=principal,
        interest=interest,
        days=days,
        commission=commission,
        total=total,
        other_charges=request.other_charges,
        minimum_wait_days=NOTICE_DAYS if early else 0,
        assumptions=tuple(assumptions),
        restrictions=tuple(notes),
        references=tuple(refs),
    )


def calculate_repayment(loan: Loan, request: RepaymentRequest) -> RepaymentResult:
    when = request.execution_date or loan.as_of
    _validate(loan, request, when)

    blocked = _blocked(loan, when, request.bank_demand)
    if blocked:
        section, reason = blocked
        return RepaymentResult(
            execution_date=when,
            partial=request.partial,
            references=(section, "5.3"),
            clarification=reason,
        )

    policy = POLICIES[loan.product_code]
    issue = (
        _partial_issue(request, policy, Decimal(loan.principal_outstanding))
        if request.partial
        else ""
    )

    needs_bank_quote = request.exact and not issue
    if needs_bank_quote:
        issue = (
            "Для точной суммы нужны период начисления и все платежи по договору. "
            "Запросите расчёт на дату исполнения в интернет-банке."
        )

    if issue:
        return RepaymentResult(
            execution_date=when,
            partial=request.partial,
            references=(policy.reference(request.partial), "5.3"),
            clarification=issue,
            needs_bank_quote=needs_bank_quote,
        )

    return _estimate(loan, request, when, policy)
