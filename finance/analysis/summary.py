"""Spending and saving analytics over a list of Transactions. Pure functions."""

from collections import defaultdict
from typing import List, Optional

from finance.transactions.store import merchant_key

# Categories that are NOT real spending or income: money moved to savings and
# transfers between your own accounts. Excluded from spending, income, and net.
_EXCLUDED = {"savings", "transfer"}


def month_of(date_iso: str) -> str:
    return date_iso[:7]


def all_months(txns) -> List[str]:
    return sorted({month_of(t.date) for t in txns})


def current_month(txns) -> Optional[str]:
    months = all_months(txns)
    return months[-1] if months else None


def _is_spend(t) -> bool:
    return t.amount < 0 and t.category not in _EXCLUDED


def _is_income(t) -> bool:
    return t.amount > 0 and t.category not in _EXCLUDED


def spending_total(txns, month=None) -> float:
    return round(sum(-t.amount for t in txns
                     if _is_spend(t) and (month is None or month_of(t.date) == month)), 2)


def income_total(txns, month=None) -> float:
    return round(sum(t.amount for t in txns
                     if _is_income(t) and (month is None or month_of(t.date) == month)), 2)


def net_saved(txns, month=None) -> float:
    return round(income_total(txns, month) - spending_total(txns, month), 2)


def spending_by_category(txns, month=None) -> dict:
    d = defaultdict(float)
    for t in txns:
        if _is_spend(t) and (month is None or month_of(t.date) == month):
            d[t.category] += -t.amount
    return {k: round(v, 2) for k, v in sorted(d.items(), key=lambda kv: kv[1], reverse=True)}


def monthly_series(txns) -> List[dict]:
    return [{"month": m, "spent": spending_total(txns, m),
             "income": income_total(txns, m), "net": net_saved(txns, m)}
            for m in all_months(txns)]


def budget_status(txns, budgets, month) -> List[dict]:
    spend = spending_by_category(txns, month)
    rows = []
    for cat, limit in budgets.items():
        spent = spend.get(cat, 0.0)
        pct = round((spent / limit) * 100) if limit else 0
        rows.append({"category": cat, "spent": round(spent, 2), "limit": round(limit, 2),
                     "remaining": round(limit - spent, 2), "pct": pct, "over": spent > limit})
    rows.sort(key=lambda r: r["pct"], reverse=True)
    return rows


def detect_subscriptions(txns) -> List[dict]:
    """Merchants charged in 2+ distinct months - likely recurring subscriptions/bills."""
    by_merchant = defaultdict(lambda: {"months": set(), "amounts": []})
    for t in txns:
        if _is_spend(t):
            key = merchant_key(t.description)
            if key:
                by_merchant[key]["months"].add(month_of(t.date))
                by_merchant[key]["amounts"].append(-t.amount)
    subs = []
    for key, data in by_merchant.items():
        if len(data["months"]) >= 2:
            avg = sum(data["amounts"]) / len(data["amounts"])
            subs.append({"merchant": key, "avg_amount": round(avg, 2), "months": len(data["months"])})
    subs.sort(key=lambda s: s["avg_amount"], reverse=True)
    return subs


def insights(txns, budgets, month) -> List[str]:
    tips = []
    spend = spending_by_category(txns, month)
    if spend:
        top_cat, top_amt = next(iter(spend.items()))
        tips.append(f"Your biggest category this month is {top_cat} at ${top_amt:,.0f}.")
    for r in [r for r in budget_status(txns, budgets, month) if r["over"]]:
        tips.append(f"You're over budget on {r['category']} by ${-r['remaining']:,.0f}.")
    series = monthly_series(txns)
    if len(series) >= 2:
        prev, curr = series[-2], series[-1]
        diff = round(curr["spent"] - prev["spent"], 2)
        if diff > 0:
            tips.append(f"You spent ${diff:,.0f} more this month than in {prev['month']}.")
        elif diff < 0:
            tips.append(f"Nice - you spent ${-diff:,.0f} less this month than in {prev['month']}.")
    subs = detect_subscriptions(txns)
    if subs:
        total = sum(s["avg_amount"] for s in subs)
        tips.append(f"Found {len(subs)} recurring charges totaling about ${total:,.0f}/month - worth a review.")
    saved = net_saved(txns, month)
    if saved > 0:
        tips.append(f"You saved ${saved:,.0f} this month (income minus spending).")
    elif saved < 0:
        tips.append(f"You spent ${-saved:,.0f} more than you earned this month.")
    return tips


def build_context(txns, budgets, month, savings_goal=None) -> str:
    """Compact text summary fed to the chat assistant for grounded answers."""
    lines = [f"Month: {month}",
             f"Income: ${income_total(txns, month):,.2f}",
             f"Spending: ${spending_total(txns, month):,.2f}",
             f"Net saved: ${net_saved(txns, month):,.2f}",
             "(Transfers between your own accounts are excluded from the totals above.)"]
    if savings_goal:
        lines.append(f"Monthly savings goal: ${float(savings_goal):,.2f}")
    lines.append("Spending by category:")
    for cat, amt in spending_by_category(txns, month).items():
        lines.append(f"  - {cat}: ${amt:,.2f}")
    if budgets:
        lines.append("Budgets (spent / limit):")
        for r in budget_status(txns, budgets, month):
            lines.append(f"  - {r['category']}: ${r['spent']:,.2f} / ${r['limit']:,.2f}")
    subs = detect_subscriptions(txns)
    if subs:
        lines.append("Recurring charges: " +
                     ", ".join(f"{s['merchant']} (~${s['avg_amount']:,.0f})" for s in subs[:8]))
    if txns:
        lines.append("Recent transactions:")
        for t in txns[:15]:
            acct = f" {{{t.account}}}" if t.account else ""
            lines.append(f"  - {t.date} {t.description}: ${t.amount:,.2f} [{t.category}]{acct}")
    return "\n".join(lines)
