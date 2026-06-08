# AI Spending & Savings Tracker

A personal finance assistant that turns a bank or credit-card CSV into a
categorized, explained view of your money. Upload a statement and it
auto-categorizes every transaction with AI (with a keyword-rule fallback),
stores it locally, and shows your spending by category, monthly trends, budgets,
a savings goal, smart insights, and a chat assistant that answers questions about
your spending — and learns from your corrections over time.

Built on the Microsoft / Azure stack, designed to be used every day. Shares its
architecture with my AI Help Desk Assistant — the same patterns (LLM-assisted
classification with a rule fallback, a clean layered design, graceful
degradation) applied to a completely different domain.

## Features

- **CSV import** tolerant of common bank formats (single signed amount column, or separate debit/credit columns; multiple date formats auto-detected)
- **AI categorization** via Azure OpenAI, batched for speed, with a deterministic **keyword-rule fallback** so it works offline
- **Learns your corrections** — fix a category once and it remembers that merchant next time
- **Persistent local storage** (SQLite); re-importing an overlapping statement **de-dupes** instead of double-counting
- **Dashboard** — income, spending, net saved; spending-by-category chart; month-over-month trend
- **Budgets** per category with over-budget highlighting
- **Savings goal** tracking
- **Insights** — biggest category, recurring-charge detection, month-over-month changes
- **Chat assistant** grounded in your own transactions ("How much did I spend on dining? Where can I cut back?")
- **Private** — everything is stored in a local file on your machine

## Tech

Python · FastAPI · SQLite · Azure OpenAI · Chart.js

## Setup

Requires Python 3.10+. An Azure OpenAI resource (a chat deployment) enables AI
categorization and chat; without it, the app falls back to keyword rules and
still runs.

**Windows (one step):** double-click `run.bat` — it creates the virtual
environment, installs dependencies on first run, and launches the app.

**Manual:**

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
copy .env.example .env            # then fill in your Azure values (optional)
python webapp.py
```

Open <http://127.0.0.1:8000>. Upload the included `sample_transactions.csv` to
see it working immediately.

## CSV format

The importer looks for a **date**, a **description**, and an **amount**. Amount
can be a single signed column (negative = money out, positive = money in) or
separate **debit/credit** columns. Most bank exports work as-is.

## How categorization works

For each transaction: your **learned corrections win first**; otherwise the
**LLM** classifies it by meaning — which shines on messy merchant strings like
`SQ *BLUE BOTTLE 8837` — and if the AI is unavailable, **keyword rules** take
over. Smart when online, never broken when offline.

## Architecture

```
config/                 # settings (reads .env)
finance/
  core/llm_client.py    # Azure OpenAI: categorization + chat
  transactions/
    models.py           # Transaction + Category
    importer.py         # bank CSV -> transactions
    categorizer.py      # LLM-first categorization + keyword fallback
    store.py            # SQLite: transactions, budgets, settings, learned corrections
  analysis/summary.py   # spending/saving analytics
webapp.py               # FastAPI app + dashboard UI
```

## Privacy

All transactions live in a local SQLite file (`data/finance.db`, git-ignored).
The only data leaving your machine is the transaction descriptions sent to Azure
OpenAI for categorization and chat — and only if you configure it.

## Roadmap

- [ ] Microsoft Entra ID sign-in for multi-user use
- [ ] Recurring-bill reminders and alerts
- [ ] Export monthly reports (PDF/CSV)
- [ ] Direct bank import (Plaid) instead of manual CSV
