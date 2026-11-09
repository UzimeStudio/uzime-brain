import settings

from . import catalog, members
from .models import LendingError, Loan

LOANS = []


def active_loans(member_id):
    return [loan for loan in LOANS if loan.member_id == member_id and loan.day_back is None]


def checkout(member_id, isbn, day):
    members.require_active(member_id)
    catalog.require_available(isbn)
    if len(active_loans(member_id)) >= settings.MAX_ACTIVE_LOANS:
        raise LendingError(f'member {member_id} already holds {settings.MAX_ACTIVE_LOANS} books')
    catalog.take(isbn)
    loan = Loan(member_id, isbn, day_out=day, due_day=day + settings.LOAN_DAYS)
    LOANS.append(loan)
    return loan


def close_loan(member_id, isbn, day):
    for loan in active_loans(member_id):
        if loan.isbn == isbn:
            loan.day_back = day
            return loan
    raise LendingError(f'no active loan of {isbn} for {member_id}')
