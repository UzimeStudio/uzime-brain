from .models import Book, LendingError

BOOKS = {
    '978-1': Book('978-1', 'Tidal Maps'),
    '978-2': Book('978-2', 'Quiet Engines'),
    '978-3': Book('978-3', 'Paper Orchards'),
}


def get(isbn):
    if isbn not in BOOKS:
        raise LendingError(f'unknown book {isbn}')
    return BOOKS[isbn]


def require_available(isbn):
    book = get(isbn)
    if not book.available:
        raise LendingError(f'{isbn} is already on loan')
    return book


def take(isbn):
    require_available(isbn).available = False


def release(isbn):
    get(isbn).available = True
