"""Financial review: the app computes every number; the AI only explains them.

stats() is deterministic and tested. review() sends that pack (no account names, no balances
beyond the forecast headline) to the AI and stores the result.
"""
import datetime as dt
import json
import statistics
from collections import defaultdict
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ai, budget, models as m, privacy
from .detect import normalize_payee

LIVE = (m.Transaction.superseded_by_id.is_(None), m.Transaction.status.in_(("posted", "pending")),
        m.Transaction.type != "transfer")


def _months_back(today: dt.date, n: int) -> List[tuple]:
    """The n full calendar months before this one, oldest first, as (start, end, 'YYYY-MM')."""
    out, cur = [], today.replace(day=1)
    for _ in range(n):
        end = cur - dt.timedelta(days=1)
        cur = end.replace(day=1)
        out.append((cur, end, f"{cur:%Y-%m}"))
    return out[::-1]


def stats(s: Session, today: Optional[dt.date] = None, viewer: str = "p1") -> dict:
    """Category totals include everyone's spending; payee-level items (subscriptions, unusual charges)
    leave out accounts that belong to the other person."""
    today = today or dt.date.today()
    hid = privacy.hidden(s, viewer)
    months = _months_back(today, 6)
    recent, prior = months[3:], months[:3]
    cats = {c.id: c for c in s.scalars(select(m.Category))}

    # category spending per month
    per_cat: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    rows = s.execute(select(m.Transaction.date, m.Transaction.payee, m.Transaction.amount_cents, m.Split.category_id,
                            m.Split.amount_cents, m.Transaction.account_id).join(m.Split)
                     .where(*LIVE, m.Transaction.date >= months[0][0], m.Transaction.date <= today)).all()
    income = defaultdict(int)
    spend = defaultdict(int)
    payee_hist: Dict[str, List[tuple]] = defaultdict(list)
    for d, payee, tamt, cid, amt, acct_id in rows:
        mk = f"{d:%Y-%m}"
        c = cats.get(cid)
        if amt > 0 and (c is None or c.kind == "income"):
            income[mk] += amt
            continue
        name = c.name if c else "Uncategorized"
        per_cat[name][mk] += -amt
        spend[mk] += -amt
        if tamt < 0 and acct_id not in hid:
            payee_hist[normalize_payee(payee) or payee.lower()].append((d, -tamt, payee))

    def avg(series: Dict[str, int], ms) -> int:
        return round(sum(series.get(k, 0) for _, _, k in ms) / len(ms))

    trends = []
    for name, ser in per_cat.items():
        a, b = avg(ser, recent), avg(ser, prior)
        if max(a, b) < 50_00:
            continue
        trends.append({"category": name, "recent_avg_cents": a, "prior_avg_cents": b, "change_cents": a - b,
                       "change_pct": round((a - b) / b * 100) if b else None})
    trends.sort(key=lambda x: -abs(x["change_cents"]))

    # subscriptions: same payee, roughly same amount, in each of the last 3 months
    subs, hikes, new_subs = [], [], []
    cutoff_new = today - dt.timedelta(days=100)
    for key, hist in payee_hist.items():
        by_month = defaultdict(list)
        for d, a, _ in hist:
            by_month[f"{d:%Y-%m}"].append(a)
        ks = [k for _, _, k in recent]
        if not all(k in by_month and len(by_month[k]) == 1 for k in ks):
            continue
        amts = [by_month[k][0] for k in ks]
        if max(amts) > min(amts) * 1.25 or max(amts) > 500_00:
            continue  # variable / too large: a bill, not a subscription
        first = min(d for d, _, _ in hist)
        item = {"payee": ai.redact(hist[-1][2]), "monthly_cents": amts[-1], "since": str(first)}
        subs.append(item)
        if amts[-1] > amts[0] * 1.03 and amts[-1] - amts[0] >= 50:
            hikes.append({**item, "was_cents": amts[0]})
        if first >= cutoff_new:
            new_subs.append(item)
    subs.sort(key=lambda x: -x["monthly_cents"])

    # unusual: charges well above that payee's usual amount (needs 3+ earlier charges), last 45 days
    unusual = []
    since = today - dt.timedelta(days=45)
    for key, hist in payee_hist.items():
        for d, a, payee in hist:
            if d < since:
                continue
            earlier = [x for dd, x, _ in hist if dd < d]
            if len(earlier) >= 3 and a >= 2.5 * statistics.median(earlier) and a - statistics.median(earlier) >= 40_00:
                unusual.append({"date": str(d), "payee": ai.redact(payee), "amount_cents": a,
                                "usual_cents": round(statistics.median(earlier))})
    # large one-offs in the last 45 days
    big = sorted(((d, a, p) for hist in payee_hist.values() for d, a, p in hist if d >= since and len(hist) == 1),
                 key=lambda x: -x[1])[:5]

    mstart, mend, _ = budget.resolve_range(s, "month", today)
    rep = budget.report(s, mstart, mend, today)
    avail = lambda r: r.get("available_cents") if r.get("available_cents") is not None else r["planned_cents"]  # planned + rollover
    over = [{"category": r["name"], "budget_cents": avail(r), "spent_cents": r["actual_cents"]}
            for r in rep["rows"] if r["kind"] == "expense" and r["planned_cents"] and r["actual_cents"] > 0
            and r["actual_cents"] > avail(r) * rep["pace"] * 1.1]

    forecast = None
    try:
        from . import service
        f = service.build_forecast(s, today, viewer=viewer)
        forecast = {"paydays": [str(d) for d in f.paydays], "after_bills_cents": f.after_bills_cents,
                    "safe_to_spend_cents": f.safe_to_spend_cents, "daily_allowance_cents": f.daily_allowance_cents,
                    "periods": [{"until": str(p.end), "income_cents": p.income_cents, "bills_cents": p.bills_cents,
                                 "lowest_point_cents": p.low_cents} for p in f.periods],
                    "alerts": [a.message for a in f.alerts][:5]}
    except Exception:
        pass

    return {
        "as_of": str(today),
        "months": [k for _, _, k in months],
        "income_by_month_cents": {k: income.get(k, 0) for _, _, k in months},
        "spending_by_month_cents": {k: spend.get(k, 0) for _, _, k in months},
        "category_trends": trends[:12],
        "subscriptions": subs[:25],
        "subscriptions_total_monthly_cents": sum(x["monthly_cents"] for x in subs),
        "price_increases": hikes,
        "new_subscriptions": new_subs,
        "unusual_charges": sorted(unusual, key=lambda x: -x["amount_cents"])[:10],
        "large_one_offs": [{"date": str(d), "payee": ai.redact(p), "amount_cents": a} for d, a, p in big],
        "budget_this_month": {"pace": rep["pace"], "ahead_of_pace": over},
        "forecast": forecast,
    }


PROMPT = """You are a sharp, friendly personal-finance reviewer for one household. Below is a JSON summary the
budgeting app computed from their transactions (amounts in cents; months are full calendar months).
Write a short review in Markdown, using ONLY these numbers (never invent figures; show dollars, not cents):

## Headline
2-3 sentences: how the last 3 months went (income vs spending) and the one thing that matters most.
## What changed
Biggest category increases/decreases (recent 3-month avg vs the 3 months before).
## Subscriptions
Total per month, price increases, new ones worth a look. Suggest which to review, not what to cancel.
## Worth a look
Unusual charges and large one-offs, if any.
## Next 2 paydays
From the forecast, if present.
## 3 suggestions
Specific, practical, tied to the numbers. Skip any section with nothing to say. Under 350 words.
No investment advice.

DATA:
"""


def review(s: Session, today: Optional[dt.date] = None, viewer: str = "p1") -> m.AiReport:
    st = stats(s, today, viewer)
    text = ai.complete(s, PROMPT + json.dumps(st, default=str), viewer=viewer, source="review")
    rep = m.AiReport(viewer=viewer, provider=ai.provider_label(s), stats_json=json.dumps(st, default=str), narrative=str(text).strip())
    s.add(rep)
    s.commit()
    return rep
