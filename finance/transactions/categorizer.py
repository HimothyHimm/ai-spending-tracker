"""Categorize transactions into spending categories.

Order of precedence (the storage layer applies learned corrections first):
  1. LLM classification (reads messy merchant text by meaning)
  2. keyword rules (offline, deterministic fallback)
"""

from typing import List, Tuple

from finance.transactions.models import Category, all_category_values

_RULES = {
    Category.GROCERIES: ["grocery", "supermarket", "whole foods", "trader joe", "safeway",
                         "kroger", "aldi", "costco", "wegmans", "giant", "publix"],
    Category.DINING: ["restaurant", "cafe", "coffee", "starbucks", "mcdonald", "chipotle",
                      "doordash", "uber eats", "grubhub", "pizza", "tst*", "sq *", "dunkin", "bar "],
    Category.TRANSPORT: ["uber", "lyft", "shell", "exxon", "chevron", "gas", "fuel",
                         "parking", "metro", "transit", "toll", "bp "],
    Category.SUBSCRIPTIONS: ["netflix", "spotify", "hulu", "disney", "youtube premium", "icloud",
                             "patreon", "adobe", "microsoft 365", "openai", "prime"],
    Category.ENTERTAINMENT: ["cinema", "movie", "theater", "steam", "playstation", "xbox",
                             "concert", "ticketmaster"],
    Category.BILLS: ["electric", "water", "comcast", "xfinity", "verizon", "at&t", "t-mobile",
                     "rent", "mortgage", "insurance", "utility"],
    Category.HEALTH: ["pharmacy", "cvs", "walgreens", "doctor", "dental", "clinic", "hospital",
                      "gym", "fitness"],
    Category.TRAVEL: ["airline", "delta", "united air", "hotel", "airbnb", "expedia", "marriott",
                      "hilton", "rental car"],
    Category.SHOPPING: ["amazon", "amzn", "target", "walmart", "ebay", "best buy", "apple store",
                        "nike", "store", "shop"],
    Category.INCOME: ["payroll", "direct dep", "deposit", "salary", "interest paid", "refund",
                      "reimbursement"],
    Category.SAVINGS: ["transfer to savings", "savings", "investment", "vanguard", "fidelity",
                       "robinhood", "betterment"],
}

_llm = None


def _get_llm():
    global _llm
    if _llm is None:
        from finance.core.llm_client import LLMClient
        _llm = LLMClient()
    return _llm


def rule_categorize(description: str, amount: float) -> Category:
    text = description.lower()
    for category, keywords in _RULES.items():
        if any(k in text for k in keywords):
            return category
    if amount > 0:           # an unmatched deposit is most likely income
        return Category.INCOME
    return Category.OTHER


def categorize(description: str, amount: float) -> str:
    """LLM-first categorization of a single transaction; rule fallback. Returns a value."""
    try:
        result = _get_llm().classify(description, all_category_values(), amount=amount)
    except Exception:
        result = None
    if result in all_category_values():
        return result
    return rule_categorize(description, amount).value


def categorize_many(items: List[Tuple[str, float]]) -> List[str]:
    """Batch-categorize (description, amount) pairs in one LLM call; rule fallback per item."""
    valid = set(all_category_values())
    results = None
    try:
        results = _get_llm().classify_batch([d for d, _ in items], all_category_values())
    except Exception:
        results = None
    out = []
    for i, (desc, amt) in enumerate(items):
        cat = results[i] if (results and i < len(results) and results[i] in valid) else None
        out.append(cat or rule_categorize(desc, amt).value)
    return out
