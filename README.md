# Cashflow

Self-hosted, local-first budgeting and payday cash-flow forecaster.
FastAPI + SQLite backend, React (Vite) frontend, served together on one port.

New here? Follow [SETUP.md](SETUP.md).

## Run

    ./run.sh            # builds UI, serves http://<this-mac>:8000 on your LAN
    ./dev.sh            # hot-reload dev: open http://localhost:5173
    ./backup.sh         # manual backup

First-time setup (already done on this machine):

    cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    cd frontend && npm install

Tests: `cd backend && .venv/bin/pytest -q`

## Data

- Database: `data/cashflow.db` (SQLite, WAL). Override with `CASHFLOW_DB_PATH`.
- Backups: `backups/` — nightly at 03:00 and before every schema migration.
  Retention: newest per day for 14 days + newest per week for 8 weeks; pre-migration backups are kept.
- Money is stored as signed integer cents (negative = money out).
- Every transaction has ≥1 split; categories live on splits.
- Transfers are two linked legs (`transfer_group_id`), excluded from spending.

## Forecast

`app/forecast.py` is a pure function (balances + dated events → daily projection + alerts);
`app/service.py` builds its inputs from the DB. Projection runs to the payday after next.

- **After bills** = lowest projected spendable total before the 2nd payday, minus buffers.
- **Safe to spend extra** = same, also reserving the usual daily discretionary spend (90-day average of discretionary categories).
- Paydays/bills on weekends or US federal holidays move earlier by default.
- *Match payee* on a schedule lets it learn amounts (variable = 3-mo average, conservative income = lowest of last 3)
  and skip occurrences already in the ledger, so nothing is double-counted.
- Credit cards with close day, due day and pay-from account get statement-balance payments automatically.
- Savings buckets are never suggested to cover a shortfall.

## Bill detection

`app/detect.py` scans the last ~15 months of posted, non-transfer, money-out transactions and suggests
recurring bills on the Plan page (`GET /api/bills/suggestions`; Add → `POST .../accept`, Dismiss → `POST .../dismiss`).

- Payees are normalized (lowercase; tokens containing digits, `#123`, `*AB12`, phone fragments dropped; first 4 words kept)
  and grouped per most-common account. Needs ≥3 hits.
- Median gap picks the frequency: weekly 6–8, biweekly 12–16, monthly 28–33, quarterly 85–97, yearly 355–375 days;
  all gaps but one (and ≥2/3) must fall in that range.
- Fixed if amount coefficient of variation < 5% (uses latest amount), else variable (average of last 3).
- Hidden when stale (last hit > 1.5 intervals ago; `?include_stale=true` shows them), already covered by a bill
  (its match payee is in the payees, or same name), or dismissed (`bill_dismissals` table).

## Budget

Budget tab: a monthly amount per category (type it in the table, click a 3-month average to use it,
or "Fill empty budgets"). View by pay period, month, quarter, year to date or custom dates; ‹ › steps back.
Budgets are prorated by calendar month for other ranges. Pay periods follow the income schedule that
brings in the most per month. Transfers aren't spending; refunds reduce their category. The tick on each
bar marks how much of the period has passed (amber = ahead of pace, red = over).

## Net worth

History = opening balance as of that day + transactions through it. A daily snapshot (23:55 and at
startup) records each account's opening balance, so value changes without transactions (investments,
"Update value" for a house or loan, bank reconciliation) keep their dates while back-dated imports still
appear. Before an account's first transaction it holds its opening balance; set an opening date on the
account to make it count as 0 before then. Credit cards and loans are liabilities.

## Phone access (passcode)

`./run.sh` prints the address for phones on your Wi-Fi (e.g. http://<mac-name>.local:8000/#Add).
Other devices are blocked until you set a passcode in **Settings** on the Mac; then each enters it once
and stays signed in for a year. The Mac itself never needs it. Changing it signs every device out;
5 wrong tries locks a device out for 5 minutes. Plain HTTP: fine at home, don't expose port 8000 to the internet.

## Goals / sinking funds

Goals tab: money set aside each month (emergency fund, 529, a yearly bill with a due date) inside an account. The balance is *earmarked*:
it is never part of safe-to-spend (spendable accounts) and never offered to cover a shortfall (reserve accounts). Each goal is added to on its
day each month; if safe-to-spend can't spare the full amount only what fits is set aside and the rest shows as "behind" (not made up
automatically; adding money makes it up). A goal is Shared or Private: the other person sees only "Private goal" and the monthly amount, and the
set-aside still lowers the household safe-to-spend. The older Plan-tab "Savings buckets" also now count as held back in spendable accounts.

## Budget rollover

Budget tab: a "Roll over" box per expense category carries what was left, or overspent, from earlier months of the year into this month.
It starts the month you switch it on, uses each category's current budget for past months, and starts fresh every January.
Month-aligned views (month, quarter, year) fold it into "Left"; pay-period and custom views show it but don't apply it.

## Two people, private accounts

Settings has a passcode for each person (names editable); the passcode a device enters decides who it is, and the Mac itself is always
the first person. Accounts → *Belongs to* marks an account as one person's or shared (default: shared). On the **other** person's
accounts you see date, amount, category and balance only: payee, memo, tags and the account's name are replaced, text search skips them,
and subscriptions, bill suggestions, forecast labels, AI reviews/queue and exports leave them out. The chatbot (and MCP started by the
chat) gets the same view via `CASHFLOW_VIEWER`. Chats are kept per person per device. Not covered: **Rules** (match text is shared
household config) and category names.

## Claude / MCP access

`backend/app/mcp_server.py` lets Claude Code (or any MCP client) work with your data through the running
app's API, so rules, duplicate checks and search stay consistent. Register once:

    claude mcp add cashflow --scope user -e PYTHONPATH=/path/to/cashflow/backend -- /path/to/cashflow/backend/.venv/bin/python -m app.mcp_server

Read tools: overview, search_transactions, spending_summary, trends, forecast, net_worth, list_categories,
list_rules, bill_suggestions, list_bills_and_income. Write tools: set_category, create_rule (preview first),
create_category, add_transaction (tagged `claude`), set_budget, import_file (dry run unless commit=true).
`CASHFLOW_MCP_READONLY=1` hides the write tools. Needs `./run.sh` running.

## AI (Phase 3)

AI tab. Uses a tool already on this Mac: the `claude` CLI (default), `codex`, or a local Ollama server;
pick one in AI settings and press "Test connection". If it says the login expired, run `claude` once in
Terminal to sign in.

- **Categorize with AI**: sends uncategorized payees (grouped), your category list and examples of how you've
  categorized before. Suggestions wait in a queue: Accept, Change…, or ✕. Accepting can also create a rule
  so that payee never needs AI again. Nothing changes until you accept.
- **Financial review**: Cashflow computes the numbers (6 months of category trends, subscriptions and price
  increases, unusual charges, budget pace, next 2 paydays); the AI writes the explanation. Reviews are saved.
- **Privacy**: sent = payee names, amounts, dates, category names, monthly totals. Never sent = account names,
  numbers or balances. "Mask long numbers in payees" (on by default) replaces 4+ digit runs with #.

## File import (CSV / OFX / QFX)

Import tab → drop a file exported from your bank → pick the account → check the preview → Import.

- CSV columns are guessed (date, amount or debit/credit, description, memo; bank preamble lines skipped).
  Fix any guess in the preview; tick "Flip +/−" for card exports that show purchases as positive.
- Name the setup to save it: next time a file with the same header row uses it (and its account) automatically.
- OFX/QFX needs no mapping and can set the account balance from the file's ledger balance.
- Same matcher as bank sync: re-importing or overlapping exports is safe, your manual entries are adopted,
  rules categorize new rows, uncertain matches go to the duplicate review list.

## Bank linking (SimpleFIN)

Banks tab → paste a SimpleFIN Bridge setup token → choose which local account each bank account feeds.

- The access URL is encrypted with the key in `data/secret.key` (0600, not in the DB or backups).
  Lose the key and you just reconnect with a new setup token; nothing else is affected.
- First sync reads history (default 1 year) in 45-day chunks; later syncs re-read the last 10 days.
- Auto-sync every 4 h by default (per connection; checked every 15 min while the app runs).
- Dedupe: same bank id → update; re-issued id (pending→posted or re-keyed) → update the old row;
  your manual entry with the same amount within 4 days → adopted; ambiguous → review queue.
  Pending rows the bank stops reporting are removed. Your categories/payee edits are kept.
- Account balance is set from the bank's reported balance; pending charges are subtracted on top.

## Schema changes

    cd backend && .venv/bin/alembic revision --autogenerate -m "describe change"

Migrations apply automatically at startup (after a backup).
If a migration alters the `transactions` table, call `fts_sql.restore(op)` at the end (tests enforce this).

## Roadmap

Phase 1: ledger ✅ · schedules (pay, bills, card statements, buckets) ✅ · forecast engine ✅ · dashboard ✅ · rules + FTS search ✅
Phase 2: SimpleFIN ✅, CSV/OFX import ✅, dedupe, bill detection ✅, net worth ✅, notifications
Phase 3 ✅: AI categorization + review via local `claude`/`codex` CLI (pluggable provider)
