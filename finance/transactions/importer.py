"""Parse bank / credit-card CSV exports into Transaction objects.

Tolerant of the many shapes banks produce. It works out money-in vs money-out
from whatever the file provides, in this order:

  1. a single Amount column PLUS a Credit/Debit indicator column
     (many US banks export the amount as always-positive and put the
      direction in a separate "Credit Debit Indicator" column) -> sign by indicator
  2. a single signed Amount column (negative = out)
  3. separate Debit / Credit columns

It also uses the bank's own Category column when present (mapped to our
categories), and flags transfers between your accounts so they don't count as
spending or income. Rows it can't parse are skipped.
"""

import csv
import io
from datetime import datetime
from typing import List, Optional

from finance.transactions.models import Transaction, Category

_DATE_HEADERS = ["transaction date", "posting date", "posted date", "date", "trans date"]
_DESC_HEADERS = ["description", "name", "memo", "payee", "details", "merchant"]
_AMOUNT_HEADERS = ["amount", "amount (usd)", "transaction amount", "value"]
_DEBIT_HEADERS = ["debit", "withdrawal", "withdrawals", "money out", "outflow"]
_CREDIT_HEADERS = ["credit", "deposit", "deposits", "money in", "inflow"]
_INDICATOR_HEADERS = ["credit debit indicator", "debit credit indicator",
                      "credit/debit", "debit/credit", "cr/dr", "dr/cr", "indicator"]
_TYPE_HEADERS = ["type group", "type", "transaction type"]
_BANKCAT_HEADERS = ["category"]

_DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%Y/%m/%d",
                 "%m-%d-%Y", "%b %d, %Y", "%d-%b-%Y"]

# Map common bank category labels to our categories. Unmapped -> left as "other"
# so the AI / keyword categorizer handles it.
_BANK_CATEGORY_MAP = {
    "restaurants/dining": "dining", "restaurants": "dining", "dining": "dining",
    "fast food": "dining", "food & dining": "dining", "coffee shops": "dining",
    "groceries": "groceries", "supermarkets": "groceries", "grocery": "groceries",
    "gasoline/fuel": "transport", "gas": "transport", "fuel": "transport",
    "automotive": "transport", "auto & transport": "transport", "parking": "transport",
    "public transportation": "transport", "rideshare": "transport",
    "travel": "travel", "airlines": "travel", "airline": "travel", "lodging": "travel",
    "hotel": "travel", "rental car": "travel",
    "entertainment": "entertainment", "recreation": "entertainment", "movies": "entertainment",
    "shopping": "shopping", "merchandise": "shopping", "retail": "shopping",
    "department stores": "shopping", "electronics": "shopping", "general merchandise": "shopping",
    "clothing": "shopping", "online shopping": "shopping",
    "healthcare": "health", "medical": "health", "pharmacy": "health", "health & fitness": "health",
    "utilities": "bills", "bills & utilities": "bills", "bills": "bills", "insurance": "bills",
    "rent": "bills", "mortgage": "bills", "cable/satellite": "bills", "telephone": "bills",
    "phone": "bills", "internet": "bills",
    "subscriptions": "subscriptions",
    "deposits": "income", "income": "income", "payroll": "income", "paycheck": "income",
    "interest": "income", "interest income": "income", "refund": "income",
    "transfers": "transfer", "transfer": "transfer",
    "fees": "bills", "service charges": "bills", "bank fees": "bills",
}


def _find(headers, candidates) -> Optional[str]:
    lower = {h.lower().strip(): h for h in headers}
    for c in candidates:                       # exact header match first
        if c in lower:
            return lower[c]
    for key, original in lower.items():        # then substring match
        if any(c in key for c in candidates):
            return original
    return None


def _parse_date(value) -> Optional[str]:
    value = (value or "").strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_money(value) -> Optional[float]:
    if value is None:
        return None
    s = str(value).strip().replace("$", "").replace(",", "")
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):   # (12.34) = accounting negative
        neg, s = True, s[1:-1]
    try:
        num = float(s)
    except ValueError:
        return None
    return -num if neg else num


def _row_amount(row, amount_col, indicator_col, debit_col, credit_col) -> Optional[float]:
    # Case 1: single amount column + a Credit/Debit indicator -> sign by indicator.
    if amount_col and indicator_col:
        mag = _parse_money(row.get(amount_col))
        if mag is None:
            return None
        mag = abs(mag)
        ind = (row.get(indicator_col) or "").strip().lower()
        if ind.startswith("debit") or ind in ("dr", "d", "w", "withdrawal"):
            return -mag                          # money OUT
        if ind.startswith("credit") or ind in ("cr", "c", "dep", "deposit"):
            return mag                           # money IN
        return mag                               # unknown indicator: leave as-is
    # Case 2: single signed amount column.
    if amount_col:
        return _parse_money(row.get(amount_col))
    # Case 3: separate debit / credit columns.
    if debit_col or credit_col:
        debit = _parse_money(row.get(debit_col)) if debit_col else None
        credit = _parse_money(row.get(credit_col)) if credit_col else None
        return (credit or 0.0) - abs(debit or 0.0)
    return None


def _row_category(row, type_col, bankcat_col) -> str:
    type_val = (row.get(type_col) or "").strip().lower() if type_col else ""
    bankcat = (row.get(bankcat_col) or "").strip().lower() if bankcat_col else ""
    # Transfers between your own accounts: never spending or income.
    if "transfer" in type_val or "transfer" in bankcat:
        return Category.TRANSFER.value
    if bankcat:
        mapped = _BANK_CATEGORY_MAP.get(bankcat)
        if mapped:
            return mapped
    return Category.OTHER.value


def parse_csv(text: str, account: str = "") -> List[Transaction]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []
    headers = reader.fieldnames

    date_col = _find(headers, _DATE_HEADERS)
    desc_col = _find(headers, _DESC_HEADERS)
    amount_col = _find(headers, _AMOUNT_HEADERS)
    debit_col = _find(headers, _DEBIT_HEADERS)
    credit_col = _find(headers, _CREDIT_HEADERS)
    indicator_col = _find(headers, _INDICATOR_HEADERS)
    type_col = _find(headers, _TYPE_HEADERS)
    bankcat_col = _find(headers, _BANKCAT_HEADERS)

    account = (account or "").strip()
    txns: List[Transaction] = []
    for row in reader:
        date = _parse_date(row.get(date_col, "")) if date_col else None
        desc = (row.get(desc_col, "") or "").strip() if desc_col else ""
        if not date or not desc:
            continue

        amount = _row_amount(row, amount_col, indicator_col, debit_col, credit_col)
        if amount is None:
            continue

        category = _row_category(row, type_col, bankcat_col)

        txns.append(Transaction(date=date, description=desc, amount=amount,
                                category=category, account=account))
    return txns
