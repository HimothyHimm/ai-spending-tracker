"""
AI Spending & Savings Tracker - web app.

Upload a bank CSV (tagged to an account like Checking or Savings) and it
auto-categorizes every transaction, working out money-in vs money-out from the
file, using the bank's own category when present, and flagging transfers between
your accounts so they don't distort your totals. Stores everything locally in
SQLite (de-duped) and shows a dashboard: spending by category, monthly trend,
budgets, a savings goal, smart insights, an editable transaction list that
*learns* your corrections, and a chat assistant that answers about your money.

Run:
    python webapp.py
Then open http://127.0.0.1:8000
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

import uvicorn
from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from pydantic import BaseModel

from finance.core.llm_client import LLMClient
from finance.transactions import store, importer, categorizer
from finance.transactions.models import all_category_values, Category
from finance.analysis import summary

app = FastAPI(title="AI Spending & Savings Tracker")
_llm = LLMClient()

CATEGORY_COLORS = {
    "groceries": "#0E6B53", "dining": "#C0653A", "transport": "#3A6EA5",
    "shopping": "#9B4DA0", "bills": "#B4452F", "subscriptions": "#5B8C5A",
    "entertainment": "#D29B2E", "health": "#2E9B8F", "travel": "#7A5FB0",
    "income": "#0E6B53", "savings": "#1B7A5A", "transfer": "#6B6F76", "other": "#8A8577",
}


@app.on_event("startup")
def _startup():
    store.init_db()


# --------------------------------------------------------------------------- #
# Helpers                                                                       #
# --------------------------------------------------------------------------- #
def _today_month() -> str:
    return datetime.now().strftime("%Y-%m")


def _categorize_chunked(items, size=40):
    out = []
    for k in range(0, len(items), size):
        out.extend(categorizer.categorize_many(items[k:k + size]))
    return out


def _money(v: float) -> str:
    return f"${abs(v):,.2f}"


# --------------------------------------------------------------------------- #
# API models                                                                    #
# --------------------------------------------------------------------------- #
class ChatRequest(BaseModel):
    question: str
    month: Optional[str] = None


class CategoryUpdate(BaseModel):
    category: str


# --------------------------------------------------------------------------- #
# Endpoints                                                                     #
# --------------------------------------------------------------------------- #
@app.post("/upload")
async def upload(file: UploadFile = File(...), account: str = Form("")):
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    txns = importer.parse_csv(text, account=account)

    # Precedence: a learned correction wins; otherwise keep whatever the importer
    # already worked out (the bank's own category, or a transfer); only rows still
    # marked "other" go through the (batched) AI/keyword categorizer.
    needs, need_idx = [], []
    for i, t in enumerate(txns):
        learned = store.get_learned_category(t.description)
        if learned:
            t.category = learned
        elif t.category == Category.OTHER.value:
            needs.append((t.description, t.amount))
            need_idx.append(i)
    if needs:
        cats = _categorize_chunked(needs)
        for j, cat in enumerate(cats):
            txns[need_idx[j]].category = cat

    added = store.add_transactions(txns)
    return RedirectResponse(url=f"/?added={added}", status_code=303)


@app.post("/transaction/{txn_id}/category")
def set_category(txn_id: str, body: CategoryUpdate):
    store.update_category(txn_id, body.category)
    return JSONResponse({"ok": True})


@app.post("/budget")
def set_budget(category: str = Form(...), limit: float = Form(...)):
    store.set_budget(category, limit)
    return RedirectResponse(url="/", status_code=303)


@app.post("/savings-goal")
def set_goal(goal: float = Form(...)):
    store.set_setting("savings_goal", goal)
    return RedirectResponse(url="/", status_code=303)


@app.post("/chat")
def chat(req: ChatRequest):
    txns = store.get_transactions()
    month = req.month or summary.current_month(txns) or _today_month()
    context = summary.build_context(txns, store.get_budgets(), month,
                                    store.get_setting("savings_goal"))
    return JSONResponse({"reply": _llm.chat(req.question, context)})


@app.get("/", response_class=HTMLResponse)
def index(month: Optional[str] = None, added: Optional[int] = None, account: Optional[str] = None):
    return render_dashboard(month, added, account)


# --------------------------------------------------------------------------- #
# Dashboard rendering                                                           #
# --------------------------------------------------------------------------- #
def _cat_select(txn) -> str:
    opts = []
    for c in all_category_values():
        sel = " selected" if c == txn.category else ""
        opts.append(f'<option value="{c}"{sel}>{c}</option>')
    return (f'<select class="catsel" onchange="setCategory(\'{txn.id}\', this.value)">'
            + "".join(opts) + "</select>")


def render_dashboard(month: Optional[str], added: Optional[int],
                     account: Optional[str] = None) -> str:
    txns_every = store.get_transactions()
    accounts = store.list_accounts()

    # Optional per-account filter (applies to the whole dashboard).
    active_account = account if (account and account != "all" and account in accounts) else None
    txns_all = [t for t in txns_every if t.account == active_account] if active_account else txns_every

    months = summary.all_months(txns_all)
    if not month:
        month = summary.current_month(txns_all) or _today_month()
    budgets = store.get_budgets()
    goal = store.get_setting("savings_goal")

    income = summary.income_total(txns_all, month)
    spending = summary.spending_total(txns_all, month)
    saved = summary.net_saved(txns_all, month)
    by_cat = summary.spending_by_category(txns_all, month)
    series = summary.monthly_series(txns_all)
    bstatus = summary.budget_status(txns_all, budgets, month)
    tips = summary.insights(txns_all, budgets, month)
    month_txns = [t for t in txns_all if summary.month_of(t.date) == month]

    # known accounts feed the upload datalist
    acct_datalist = "".join(f'<option value="{a}">' for a in accounts)

    # ---- empty state ----
    if not txns_every:
        body = (
            '<div class="empty"><h2>Welcome to your money dashboard</h2>'
            '<p>Upload a bank or credit-card CSV to get started. Tag it with the account '
            "it's from (Checking, Savings, a card name), and every transaction gets "
            'auto-categorized - with transfers between your accounts handled automatically.</p>'
            '<form action="/upload" method="post" enctype="multipart/form-data" class="uploadform">'
            '<input type="text" name="account" placeholder="Account (e.g. Checking)" list="acctlist">'
            '<input type="file" name="file" accept=".csv" required>'
            '<button type="submit">Upload statement</button></form>'
            f'<datalist id="acctlist">{acct_datalist}</datalist>'
            '<p class="hint">No file handy? A <code>sample_transactions.csv</code> ships with the app.</p></div>'
        )
        return _PAGE.replace("__BODY__", body).replace("__CHART_DATA__", "null")

    # ---- month + account pickers ----
    month_opts = "".join(
        f'<option value="{m}"{" selected" if m == month else ""}>{m}</option>' for m in months
    )
    account_filter = ""
    if accounts:
        a_opts = ('<option value="all"'
                  + (" selected" if not active_account else "") + ">All accounts</option>")
        a_opts += "".join(
            f'<option value="{a}"{" selected" if a == active_account else ""}>{a}</option>'
            for a in accounts
        )
        account_filter = (
            '<div class="pick"><label>Account</label>'
            f'<select name="account" onchange="this.form.submit()">{a_opts}</select></div>'
        )

    # ---- stat cards ----
    saved_cls = "pos" if saved >= 0 else "neg"
    goal_block = ""
    if goal:
        goal_v = float(goal)
        pct = max(0, min(100, round((saved / goal_v) * 100))) if goal_v else 0
        goal_block = (
            f'<div class="card"><div class="label">Savings goal</div>'
            f'<div class="num">{_money(goal_v)}</div>'
            f'<div class="bar"><span style="width:{pct}%"></span></div>'
            f'<div class="sub">{pct}% of goal · saved {_money(saved)}</div></div>'
        )

    cards = (
        f'<div class="card"><div class="label">Income</div><div class="num pos">{_money(income)}</div>'
        f'<div class="sub">{month}</div></div>'
        f'<div class="card"><div class="label">Spending</div><div class="num">{_money(spending)}</div>'
        f'<div class="sub">{len(month_txns)} transactions</div></div>'
        f'<div class="card"><div class="label">Net saved</div><div class="num {saved_cls}">{_money(saved)}</div>'
        f'<div class="sub">income minus spending</div></div>'
        + goal_block
    )

    # ---- insights ----
    insights_html = "".join(f"<li>{t}</li>" for t in tips) or "<li>Add more data to see insights.</li>"

    # ---- budgets ----
    if bstatus:
        rows = []
        for r in bstatus:
            cls = "over" if r["over"] else ""
            pct = min(100, r["pct"])
            rows.append(
                f'<div class="budget {cls}"><div class="brow"><span>{r["category"]}</span>'
                f'<span>{_money(r["spent"])} / {_money(r["limit"])}</span></div>'
                f'<div class="bar"><span style="width:{pct}%"></span></div></div>'
            )
        budget_html = "".join(rows)
    else:
        budget_html = '<p class="hint">No budgets yet. Set one below to track a category.</p>'

    budget_opts = "".join(f'<option value="{c}">{c}</option>' for c in all_category_values())

    # ---- transactions ----
    if month_txns:
        trows = []
        for t in month_txns:
            amt_cls = "neg" if t.amount < 0 else "pos"
            sign = "-" if t.amount < 0 else "+"
            desc = (t.description[:42] + "…") if len(t.description) > 42 else t.description
            acct = t.account or "—"
            trows.append(
                f"<tr><td class='td-date'>{t.date}</td><td>{desc}</td>"
                f"<td class='td-acct'>{acct}</td>"
                f"<td class='td-amt {amt_cls}'>{sign}{_money(t.amount)}</td>"
                f"<td>{_cat_select(t)}</td></tr>"
            )
        txn_html = "".join(trows)
    else:
        txn_html = "<tr><td colspan='5' class='hint'>No transactions this month.</td></tr>"

    # ---- chart data ----
    chart_data = json.dumps({
        "cat_labels": list(by_cat.keys()),
        "cat_values": list(by_cat.values()),
        "cat_colors": [CATEGORY_COLORS.get(c, "#8A8577") for c in by_cat.keys()],
        "months": [r["month"] for r in series],
        "spent": [r["spent"] for r in series],
        "income": [r["income"] for r in series],
    })

    flash = f'<div class="flash">Imported {added} new transaction(s).</div>' if added else ""

    body = f"""
    <header class="top">
      <div><h1>Spending &amp; Savings</h1><p class="tagline">Your money, categorized and explained.</p></div>
      <form method="get" class="monthpick">
        <div class="pick"><label>Month</label>
        <select name="month" onchange="this.form.submit()">{month_opts}</select></div>
        {account_filter}
      </form>
    </header>
    {flash}
    <section class="cards">{cards}</section>

    <section class="grid2">
      <div class="panel"><h3>Spending by category</h3><canvas id="catChart" height="220"></canvas></div>
      <div class="panel"><h3>Monthly trend</h3><canvas id="trendChart" height="220"></canvas></div>
    </section>

    <section class="grid2">
      <div class="panel">
        <h3>Budgets</h3>{budget_html}
        <form action="/budget" method="post" class="inlineform">
          <select name="category">{budget_opts}</select>
          <input type="number" name="limit" step="0.01" min="0" placeholder="Monthly limit" required>
          <button type="submit">Set</button>
        </form>
      </div>
      <div class="panel">
        <h3>Insights</h3><ul class="insights">{insights_html}</ul>
        <form action="/savings-goal" method="post" class="inlineform">
          <label>Monthly savings goal</label>
          <input type="number" name="goal" step="0.01" min="0" placeholder="e.g. 500" required>
          <button type="submit">Save</button>
        </form>
      </div>
    </section>

    <section class="panel">
      <div class="paneltop"><h3>Ask about your money</h3></div>
      <div id="chatlog" class="chatlog"></div>
      <div class="chatbar">
        <input id="q" placeholder="e.g. How much did I spend on dining? Where can I cut back?">
        <button onclick="sendChat()">Ask</button>
      </div>
    </section>

    <section class="panel">
      <div class="paneltop">
        <h3>Transactions · {month}</h3>
        <form action="/upload" method="post" enctype="multipart/form-data" class="uploadform">
          <input type="text" name="account" placeholder="Account (e.g. Checking)" list="acctlist">
          <input type="file" name="file" accept=".csv" required>
          <button type="submit">Upload CSV</button>
        </form>
      </div>
      <datalist id="acctlist">{acct_datalist}</datalist>
      <table class="txns"><thead><tr><th>Date</th><th>Description</th><th>Account</th><th>Amount</th><th>Category</th></tr></thead>
      <tbody>{txn_html}</tbody></table>
    </section>
    """
    return _PAGE.replace("__BODY__", body).replace("__CHART_DATA__", chart_data)


# --------------------------------------------------------------------------- #
# Page shell (CSS + JS are plain strings so their braces don't clash)           #
# --------------------------------------------------------------------------- #
_STYLE = """
:root{
  --paper:#F8F5EE; --card:#FFFFFF; --ink:#1C1A15; --muted:#8A8577; --line:#E7E1D5;
  --green:#0E6B53; --red:#B4452F; --accent:#0E6B53;
}
*{box-sizing:border-box;}
body{margin:0;background:var(--paper);color:var(--ink);
  font-family:"Hanken Grotesk",system-ui,sans-serif;line-height:1.5;}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 80px;}
h1{font-family:"Fraunces",Georgia,serif;font-weight:600;font-size:30px;margin:0;letter-spacing:-.01em;}
h3{font-family:"Fraunces",Georgia,serif;font-weight:600;font-size:18px;margin:0 0 14px;}
.tagline{color:var(--muted);margin:4px 0 0;font-size:14px;}
.top{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;
  border-bottom:1px solid var(--line);padding-bottom:18px;margin-bottom:22px;}
.monthpick{display:flex;gap:12px;align-items:flex-end;}
.pick label{display:block;font-size:12px;color:var(--muted);margin-bottom:4px;}
select,input[type=number],input[type=text],input#q{font:inherit;padding:8px 10px;border:1px solid var(--line);
  border-radius:9px;background:#fff;color:var(--ink);}
button{font:inherit;font-weight:600;border:0;border-radius:9px;padding:9px 16px;background:var(--accent);
  color:#fff;cursor:pointer;}
button:hover{filter:brightness(1.06);}
.flash{background:#E7F3EE;color:var(--green);border:1px solid #BfE2D4;border-radius:9px;
  padding:10px 14px;margin-bottom:18px;font-size:14px;}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin-bottom:22px;}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;
  box-shadow:0 1px 2px rgba(0,0,0,.03);}
.label{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);}
.num{font-family:"Space Mono",ui-monospace,monospace;font-size:26px;font-weight:700;margin:6px 0 2px;}
.num.pos{color:var(--green);} .num.neg{color:var(--red);}
.sub{font-size:12px;color:var(--muted);}
.bar{height:7px;background:var(--line);border-radius:99px;overflow:hidden;margin:8px 0 2px;}
.bar span{display:block;height:100%;background:var(--accent);}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:16px;}
.panel{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;
  box-shadow:0 1px 2px rgba(0,0,0,.03);}
.paneltop{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;}
.budget{margin-bottom:12px;} .budget .brow{display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px;}
.budget.over .bar span{background:var(--red);} .budget.over .brow{color:var(--red);font-weight:600;}
.insights{margin:0;padding-left:18px;} .insights li{margin-bottom:7px;font-size:14px;}
.inlineform{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:14px;
  border-top:1px solid var(--line);padding-top:14px;}
.inlineform label{font-size:13px;color:var(--muted);}
.uploadform{display:flex;gap:8px;align-items:center;flex-wrap:wrap;}
.chatlog{min-height:40px;margin-bottom:12px;display:flex;flex-direction:column;gap:10px;}
.msg{max-width:85%;padding:9px 13px;border-radius:12px;font-size:14px;white-space:pre-wrap;}
.msg.user{align-self:flex-end;background:var(--accent);color:#fff;border-bottom-right-radius:4px;}
.msg.bot{align-self:flex-start;background:#F1EEE6;border-bottom-left-radius:4px;}
.chatbar{display:flex;gap:8px;} .chatbar input{flex:1;}
table.txns{width:100%;border-collapse:collapse;margin-top:14px;font-size:14px;}
.txns th{text-align:left;color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;
  letter-spacing:.05em;border-bottom:1px solid var(--line);padding:8px 6px;}
.txns td{border-bottom:1px solid var(--line);padding:9px 6px;}
.td-date{color:var(--muted);font-family:"Space Mono",monospace;font-size:12px;white-space:nowrap;}
.td-acct{color:var(--muted);font-size:12px;white-space:nowrap;}
.td-amt{font-family:"Space Mono",monospace;text-align:right;white-space:nowrap;}
.td-amt.neg{color:var(--ink);} .td-amt.pos{color:var(--green);}
.catsel{padding:5px 8px;font-size:13px;}
.hint{color:var(--muted);font-size:13px;} code{background:#EEE9DD;padding:1px 5px;border-radius:5px;}
.empty{max-width:520px;margin:60px auto;text-align:center;}
.empty h2{font-family:"Fraunces",serif;}
.empty .uploadform{justify-content:center;margin:22px 0 8px;}
@media(max-width:760px){.grid2{grid-template-columns:1fr;}.top{flex-direction:column;align-items:flex-start;}}
"""

_SCRIPT = """
const CHART = __CHART_DATA__;
if (CHART && document.getElementById('catChart')) {
  new Chart(document.getElementById('catChart'), {
    type:'doughnut',
    data:{labels:CHART.cat_labels, datasets:[{data:CHART.cat_values, backgroundColor:CHART.cat_colors, borderWidth:2, borderColor:'#fff'}]},
    options:{plugins:{legend:{position:'right', labels:{font:{family:'Hanken Grotesk'}}}}, cutout:'58%'}
  });
  new Chart(document.getElementById('trendChart'), {
    type:'line',
    data:{labels:CHART.months, datasets:[
      {label:'Spent', data:CHART.spent, borderColor:'#B4452F', backgroundColor:'rgba(180,69,47,.08)', fill:true, tension:.3},
      {label:'Income', data:CHART.income, borderColor:'#0E6B53', backgroundColor:'rgba(14,107,83,.08)', fill:true, tension:.3}
    ]},
    options:{plugins:{legend:{labels:{font:{family:'Hanken Grotesk'}}}}, scales:{y:{beginAtZero:true}}}
  });
}
function setCategory(id, cat){
  fetch('/transaction/'+id+'/category', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({category:cat})}).then(()=>location.reload());
}
function addMsg(text, who){
  const d=document.createElement('div'); d.className='msg '+who; d.textContent=text;
  document.getElementById('chatlog').appendChild(d);
}
function sendChat(){
  const q=document.getElementById('q'); const text=q.value.trim(); if(!text) return;
  q.value=''; addMsg(text,'user'); const t=document.createElement('div'); t.className='msg bot'; t.textContent='…';
  document.getElementById('chatlog').appendChild(t);
  const month=new URLSearchParams(location.search).get('month');
  fetch('/chat',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({question:text, month:month})})
    .then(r=>r.json()).then(d=>{t.textContent=d.reply;})
    .catch(()=>{t.textContent='Could not reach the server.';});
}
document.addEventListener('keydown', e=>{ if(e.key==='Enter' && document.activeElement.id==='q') sendChat(); });
"""

_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<title>AI Spending &amp; Savings Tracker</title>'
    '<link rel="preconnect" href="https://fonts.googleapis.com">'
    '<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500;9..144,600&family=Hanken+Grotesk:wght@400;500;600;700&family=Space+Mono:wght@400;700&display=swap" rel="stylesheet">'
    '<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>'
    "<style>" + _STYLE + "</style></head><body><div class='wrap'>__BODY__</div>"
    "<script>" + _SCRIPT + "</script></body></html>"
)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
