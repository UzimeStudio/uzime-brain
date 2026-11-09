from . import loans, returns
from .models import LendingError


def scenario():
    lines = []
    loan = loans.checkout('m1', '978-1', day=1)
    lines.append(f'checked out {loan.isbn} due day {loan.due_day}')
    result = returns.accept_return('m1', '978-1', day=20)
    lines.append(f'returned {result["isbn"]} fee {result["fee_cents"]} cents')
    try:
        loans.checkout('m3', '978-2', day=21)
    except LendingError as error:
        lines.append(f'refused: {error}')
    return lines


if __name__ == '__main__':
    print('\n'.join(scenario()))
