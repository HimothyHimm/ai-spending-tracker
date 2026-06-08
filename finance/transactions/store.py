"""SQLite-backed storage. Keeps transactions, budgets, settings, and learned
category corrections so the tracker improves as you use it. All data stays in a
local file (data/finance.db) on your machine.
"""

import re
import sqlite3
from typing import List, Optional, Dict

from config import settings
from finance.transactions.models import Transaction


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id TEXT PRIMARY KEY,
                date TEXT NOT NULL,
                description TEXT NOT NULL,
                amount REAL NOT NULL,
                category TEXT NOT NULL,
                account TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS budgets (
                category TEXT PRIMARY KEY,
                monthly_limit REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS learned (
                merchant_key TEXT PRIMARY KEY,
                category TEXT NOT NULL
            );
            """
        )
        # Add the account column to databases created before this version.
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(transactions)").fetchall()]
        if "account" not in cols:
            conn.execute("ALTER TABLE transactions ADD COLUMN account TEXT NOT NULL DEFAULT ''")


def merchant_key(description: str) -> str:
    """Normalize a messy bank description into a stable key for learning."""
    s = description.lower()
    s = re.sub(r"[^a-z ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:24]


# ---- transactions ----------------------------------------------------------
def add_transactions(txns: List[Transaction]) -> int:
    """Insert transactions, ignoring duplicates. Returns the number actually added."""
    added = 0
    with _connect() as conn:
        for t in txns:
            cur = conn.execute(
                "INSERT OR IGNORE INTO transactions "
                "(id, date, description, amount, category, account) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (t.id, t.date, t.description, t.amount, t.category, t.account),
            )
            added += cur.rowcount
    return added


def get_transactions(month: Optional[str] = None, category: Optional[str] = None,
                     account: Optional[str] = None) -> List[Transaction]:
    query = "SELECT id, date, description, amount, category, account FROM transactions"
    clauses, params = [], []
    if month:
        clauses.append("substr(date, 1, 7) = ?")
        params.append(month)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if account:
        clauses.append("account = ?")
        params.append(account)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY date DESC, id"
    with _connect() as conn:
        rows = conn.execute(query, params).fetchall()
    return [Transaction(id=r["id"], date=r["date"], description=r["description"],
                        amount=r["amount"], category=r["category"], account=r["account"])
            for r in rows]


def list_accounts() -> List[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT account FROM transactions WHERE account <> '' ORDER BY account"
        ).fetchall()
    return [r["account"] for r in rows]


def update_category(txn_id: str, category: str) -> None:
    """Recategorize a transaction and remember the correction for next time."""
    with _connect() as conn:
        row = conn.execute("SELECT description FROM transactions WHERE id = ?", (txn_id,)).fetchone()
        conn.execute("UPDATE transactions SET category = ? WHERE id = ?", (category, txn_id))
        if row:
            key = merchant_key(row["description"])
            if key:
                conn.execute(
                    "INSERT INTO learned (merchant_key, category) VALUES (?, ?) "
                    "ON CONFLICT(merchant_key) DO UPDATE SET category = excluded.category",
                    (key, category),
                )


def get_learned_category(description: str) -> Optional[str]:
    key = merchant_key(description)
    if not key:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT category FROM learned WHERE merchant_key = ?", (key,)).fetchone()
    return row["category"] if row else None


# ---- budgets & settings ----------------------------------------------------
def set_budget(category: str, monthly_limit: float) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO budgets (category, monthly_limit) VALUES (?, ?) "
            "ON CONFLICT(category) DO UPDATE SET monthly_limit = excluded.monthly_limit",
            (category, monthly_limit),
        )


def get_budgets() -> Dict[str, float]:
    with _connect() as conn:
        rows = conn.execute("SELECT category, monthly_limit FROM budgets").fetchall()
    return {r["category"]: r["monthly_limit"] for r in rows}


def set_setting(key: str, value: str) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def get_setting(key: str, default=None):
    with _connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default
