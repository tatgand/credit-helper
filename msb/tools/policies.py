from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .models import Loan, RepaymentRequest

EDITION = date(2026, 3, 1)
SIGNATURE_THRESHOLD = Decimal(5000000)
KOPECK = Decimal("0.01")
NOTICE_DAYS = 10


@dataclass(frozen=True)
class Fee:
    rate: Decimal
    minimum: Decimal

    def charge(self, principal: Decimal) -> Decimal:
        return max(self.minimum, principal * self.rate).quantize(KOPECK, ROUND_HALF_UP)


@dataclass(frozen=True)
class ProductPolicy:
    section: str
    minimum_partial: Decimal
    full_fee: Fee | None = None
    partial_fee: Fee | None = None
    can_shorten: bool = True

    def reference(self, partial: bool) -> str:
        return self.section + (".2" if partial else ".1")


POLICIES = {
    "BUSINESS_OBOROT": ProductPolicy("2.1", Decimal(50000)),
    "BUSINESS_RAZVITIE": ProductPolicy(
        "2.2",
        Decimal(200000),
        full_fee=Fee(Decimal("0.02"), Decimal(50000)),
        partial_fee=Fee(Decimal("0.01"), Decimal(25000)),
    ),
    "BUSINESS_START": ProductPolicy("2.4", Decimal(30000), can_shorten=False),
    "BUSINESS_PEREZAGRUZKA": ProductPolicy("2.5", Decimal(100000)),
}


def six_month_anniversary(start: date) -> date:
    offset, month_index = divmod(start.month - 1 + 6, 12)
    year, month = start.year + offset, month_index + 1
    return date(year, month, min(start.day, monthrange(year, month)[1]))


def repayment_notes(
    loan: Loan, request: RepaymentRequest, when: date, policy: ProductPolicy
) -> tuple[list[str], list[str]]:
    notes = []
    refs = [
        policy.reference(request.partial),
        "5.2" if request.partial else "5.1",
        "5.3",
    ]

    if loan.contract_date < EDITION:
        refs.append("8")
        notes.append(
            f"Договор заключён до {EDITION:%d.%m.%Y}. Сверьте его с прежней редакцией правил."
        )

    if request.partial:
        if request.shorten_term:
            notes.append("Выбрано сокращение срока.")
        elif policy.can_shorten:
            notes.append(
                "По умолчанию уменьшится платёж, можно выбрать сокращение срока."
            )
        else:
            notes.append("Уменьшится платёж, срок не меняется.")

        if loan.product_code == "BUSINESS_RAZVITIE":
            refs.append("2.2.3")
            notes.append(
                "При льготном периоде основной долг уменьшается до начала амортизации."
            )

        if loan.product_code == "BUSINESS_OBOROT":
            refs.append("2.1.3")
    elif loan.product_code == "BUSINESS_START" and when < six_month_anniversary(
        loan.contract_date
    ):
        notes.append(
            "Своими средствами закрыть можно. Рефинансирование — не ранее чем через 6 месяцев."
        )

    return notes, refs
