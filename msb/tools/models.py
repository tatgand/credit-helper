from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class Profile:
    as_of: date
    legal_form: str
    industry: str
    registration_date: date

    annual_revenue: int
    current_debt_load: int
    has_account_in_bank: bool
    account_open_date: date | None

    okved_main: str
    avg_monthly_turnover: int | None
    has_payroll_project: bool
    has_active_overdue: bool
    product_codes: tuple[str, ...]


@dataclass(frozen=True)
class Application:
    as_of: date
    application_id: str
    product_code: str

    application_date: date
    status: str
    decision_date: date | None

    amount_requested: int
    term_requested_months: int
    decision_reason_category: str | None


@dataclass(frozen=True)
class Payment:
    due_date: date
    amount: int


@dataclass(frozen=True)
class Loan:
    as_of: date
    contract_id: str
    product_code: str
    product_name: str

    contract_date: date
    amount_initial: int
    principal_outstanding: int
    interest_rate: Decimal
    term_months: int
    months_passed: int

    next_payment_date: date | None
    next_payment_amount: int | None
    payment_schedule_type: str

    overdue_days: int
    overdue_amount: int

    collateral_type: str
    is_restructured: bool
    restructuring_count: int


@dataclass(frozen=True, kw_only=True)
class RepaymentRequest:
    partial: bool = False
    amount: Decimal | None = None
    execution_date: date | None = None
    last_payment_date: date | None = None
    other_charges: Decimal | None = None
    shorten_term: bool = False
    exact: bool = False
    bank_demand: bool = False


@dataclass(frozen=True, kw_only=True)
class RepaymentResult:
    execution_date: date
    references: tuple[str, ...]
    partial: bool = False

    principal: Decimal | None = None
    interest: Decimal | None = None
    commission: Decimal | None = None
    other_charges: Decimal | None = None
    total: Decimal | None = None
    days: int | None = None

    minimum_wait_days: int = 0
    assumptions: tuple[str, ...] = ()
    restrictions: tuple[str, ...] = ()
    clarification: str = ""
    needs_bank_quote: bool = False

    @property
    def notice_days(self) -> int:
        return 0 if self.partial else self.minimum_wait_days

    @property
    def is_estimate(self) -> bool:
        return self.total is not None


def get_next_payment(loan: Loan) -> Payment | None:
    if loan.product_code == "BUSINESS_LIMIT":
        return None
    if loan.next_payment_date is None or loan.next_payment_date < loan.as_of:
        return None
    if loan.next_payment_amount is None or loan.next_payment_amount <= 0:
        return None

    return Payment(loan.next_payment_date, loan.next_payment_amount)
