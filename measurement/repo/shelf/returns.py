from . import catalog, fees, loans


def accept_return(member_id, isbn, day):
    loan = loans.close_loan(member_id, isbn, day)
    fee = fees.late_fee_cents(loan.due_day, day)
    catalog.release(isbn)
    return {'isbn': isbn, 'fee_cents': fee}
