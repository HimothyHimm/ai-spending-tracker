"""Core data types for the spending tracker."""

from dataclasses import dataclass
from enum import Enum
import hashlib


class Category(str, Enum):
    GROCERIES = "groceries"
    DINING = "dining"
    TRANSPORT = "transport"
    SHOPPING = "shopping"
    BILLS = "bills"
    SUBSCRIPTIONS = "subscriptions"
    ENTERTAINMENT = "entertainment"
    HEALTH = "health"
    TRAVEL = "travel"
    INCOME = "income"
    SAVINGS = "savings"
    TRANSFER = "transfer"     # money moved between your own accounts - not spending or income
    OTHER = "other"


# Categories that DON'T count as money you spent: income, savings, and internal transfers.
def expense_category_values():
    return [c.value for c in Category
            if c not in (Category.INCOME, Category.SAVINGS, Category.TRANSFER)]


def all_category_values():
    return [c.value for c in Category]


@dataclass
class Transaction:
    """One line from a bank/credit-card statement.

    amount is SIGNED: negative = money out (spending), positive = money in (income).
    account is a user-supplied label (e.g. 'Checking', 'Savings') so multiple
    accounts can live side by side and transfers between them can be matched.
    """
    date: str          # ISO 'YYYY-MM-DD'
    description: str
    amount: float
    category: str = Category.OTHER.value
    account: str = ""
    id: str = ""

    def __post_init__(self):
        if not self.id:
            self.id = self.make_id(self.date, self.description, self.amount, self.account)

    @staticmethod
    def make_id(date: str, description: str, amount: float, account: str = "") -> str:
        """Stable fingerprint so re-importing the same row de-dupes instead of doubling.

        Account is part of the key so the same $18 transfer that appears in BOTH
        checking and savings is kept as two distinct rows, not collapsed into one.
        """
        raw = f"{date}|{description.strip().lower()}|{amount:.2f}|{account.strip().lower()}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    @property
    def is_expense(self) -> bool:
        return self.amount < 0
