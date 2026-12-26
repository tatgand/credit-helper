from typing import Protocol, runtime_checkable

from .bank import loan_facts
from .models import Loan, RepaymentResult
from .parsing import parse_repayment
from .repayment import calculate_repayment
from .selection import mentioned_products


@runtime_checkable
class LoanReader(Protocol):
    def list_loans(self, client_id: str) -> list[Loan]: ...


def prepare_repayment(
    bank: LoanReader, client_id: str, question: str
) -> tuple[list[dict], RepaymentResult | None]:
    codes = mentioned_products(question)
    loans = bank.list_loans(client_id)
    if codes:
        loans = [loan for loan in loans if loan.product_code in codes]
    facts = [loan_facts(loan) for loan in loans]
    if len(loans) != 1:
        return facts, None
    loan = loans[0]
    try:
        request = parse_repayment(question, loan.as_of)
        quote = calculate_repayment(loan, request)
    except ValueError as exc:
        quote = RepaymentResult(
            execution_date=loan.as_of, references=(), clarification=str(exc)
        )
    return facts, quote
