from dataclasses import dataclass


class LendingError(Exception):
    """Raised when a lending rule refuses an action."""


@dataclass
class Book:
    isbn: str
    title: str
    available: bool = True


@dataclass
class Member:
    member_id: str
    name: str
    active: bool = True


@dataclass
class Loan:
    member_id: str
    isbn: str
    day_out: int
    due_day: int
    day_back: int | None = None
