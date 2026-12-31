import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, qs, shortDate, toCents, type BudgetReport, type BudgetRow } from "../api";

const PRESETS: [string, string][] = [["pay_period", "Pay period"], ["month", "Month"], ["quarter", "Quarter"], ["ytd", "Year to date"], ["custom", "Custom"]];

// rollover fields returned by /api/budget for expense rows (api.ts types predate them)
type Row = BudgetRow & { rollover?: boolean; carry_in_cents?: number; rollover_applied?: boolean; available_cents?: number | null };

function Carry({ r }: { r: Row }) {
  if (!r.rollover) return null;
  const c = r.carry_in_cents ?? 0;
  if (!r.rollover_applied) return <div className="small muted" title="Rollover only counts in month, quarter and year views">rollover not applied here</div>;
  if (!c) return null;
  return <div className={"small " + (c < 0 ? "neg" : "pos")}>{c > 0 ? `+${fmt(c)} from earlier months` : `−${fmt(-c)} overspent earlier`}</div>;
}

function Bar({ r, pace }: { r: Row; pace: number }) {
  const cap = r.rollover_applied && r.available_cents != null ? r.available_cents : r.planned_cents;
  if (!cap || cap <= 0) return null;
  const pct = r.actual_cents / cap;
  const over = pct > 1, ahead = !over && pace > 0 && pace < 1 && pct > pace + 0.1;
  return (
    <div className="bar" title={`${Math.round(pct * 100)}% used${pace < 1 ? `, ${Math.round(pace * 100)}% of the period gone` : ""}`}>
      <div className={"fill" + (over ? " over" : ahead ? " ahead" : "")} style={{ width: `${Math.min(100, Math.max(0, pct * 100))}%` }} />
      {pace > 0 && pace < 1 && <div className="pace" style={{ left: `${pace * 100}%` }} />}
    </div>
  );
}

function BudgetInput({ r, onSave }: { r: BudgetRow; onSave: (c: number | null) => void }) {
  const [v, setV] = useState(r.monthly_cents != null ? (r.monthly_cents / 100).toFixed(0) : "");
  const commit = () => {
    const c = v.trim() ? toCents(v) : null;
    if (c !== r.monthly_cents && !(c != null && isNaN(c))) onSave(c);
  };
  return <input className="money" value={v} placeholder="—" inputMode="decimal" onChange={(e) => setV(e.target.value)}
    onBlur={commit} onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />;
}

export default function Budget() {
  const qc = useQueryClient();
  const [preset, setPreset] = useState("pay_period");
  const [offset, setOffset] = useState(0);
  const [custom, setCustom] = useState({ start: "", end: "" });
  const params = preset === "custom" ? { preset, ...custom } : { preset, offset };
  const ready = preset !== "custom" || (custom.start && custom.end);
  const { data: r, error } = useQuery({ queryKey: ["budget", params], enabled: !!ready, placeholderData: keepPreviousData,
    queryFn: () => api.get<BudgetReport>(`/api/budget?${qs(params)}`) });
  const save = useMutation({ mutationFn: ([id, c]: [number, number | null]) => api.put(`/api/budgets/${id}`, { monthly_cents: c }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["budget"] }) });
  const roll = useMutation({ mutationFn: ([id, c, on]: [number, number, boolean]) => api.put(`/api/budgets/${id}`, { monthly_cents: c, rollover: on }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["budget"] }) });
  const fill = useMutation({ mutationFn: () => api.post("/api/budgets/fill", {}), onSuccess: () => qc.invalidateQueries({ queryKey: ["budget"] }) });

  const exp = (r?.rows.filter((x) => x.kind === "expense") ?? []) as Row[];
  const inc = r?.rows.filter((x) => x.kind === "income") ?? [];
  const groups = Array.from(new Set(exp.map((x) => x.group ?? "Other")));
  const scaled = r && Math.abs(r.month_factor - 1) > 0.01;
  const missing = exp.filter((x) => x.monthly_cents == null && x.avg_monthly_cents > 0).length;

  return (
    <>
      <div className="row between">
        <h1>Budget</h1>
        <div className="row">
          <div className="seg">{PRESETS.map(([k, l]) => <button key={k} className={preset === k ? "active" : ""} onClick={() => { setPreset(k); setOffset(0); }}>{l}</button>)}</div>
        </div>
      </div>
      <div className="row between">
        {preset === "custom"
          ? <div className="row"><input type="date" value={custom.start} onChange={(e) => setCustom({ ...custom, start: e.target.value })} />
              <span className="muted">to</span><input type="date" value={custom.end} onChange={(e) => setCustom({ ...custom, end: e.target.value })} /></div>
          : <div className="row nav"><button className="ghost" onClick={() => setOffset(offset - 1)} aria-label="Previous">‹</button>
              <strong>{r?.label}</strong>
              <button className="ghost" onClick={() => setOffset(offset + 1)} disabled={offset >= 0} aria-label="Next">›</button>
              {offset !== 0 && <button className="ghost" onClick={() => setOffset(0)}>Now</button>}</div>}
        {missing > 0 && <button className="ghost" onClick={() => fill.mutate()} title="Sets each unbudgeted spending category to its 3-month average, rounded up to $5">
          Fill {missing} empty budget{missing > 1 ? "s" : ""} from 3-month averages</button>}
      </div>
      {error && <p className="error">{String(error)}</p>}
      {r && <>
        <div className="cards">
          <div className="card"><div className="label">Spent</div><div className="big">{fmt(r.totals.spent_cents)}</div>
            <div className="small muted">{r.totals.planned_spend_cents ? `of ${fmt(r.totals.planned_spend_cents)} budgeted` : "no budgets set"}</div></div>
          <div className="card"><div className="label">Income</div><div className="big">{fmt(r.totals.income_cents)}</div>
            <div className="small muted">{r.totals.planned_income_cents ? `of ${fmt(r.totals.planned_income_cents)} expected` : " "}</div></div>
          <div className="card"><div className="label">Net</div><div className={"big " + (r.totals.net_cents < 0 ? "neg" : "")}>{fmt(r.totals.net_cents)}</div>
            <div className="small muted">{r.pace < 1 ? `${Math.round(r.pace * 100)}% of the period gone` : "period complete"}</div></div>
        </div>
        {scaled && <p className="muted small">Budgets are monthly; for {shortDate(r.start)} – {shortDate(r.end)} they're scaled ×{r.month_factor.toFixed(2)}.</p>}

        <table className="budget">
          <thead><tr><th>Spending</th><th className="num">Budget / mo</th><th className="num">{scaled ? "This period" : "Planned"}</th>
            <th className="num">Spent</th><th className="num">Left</th><th style={{ width: "22%" }} /><th className="num">3-mo avg</th></tr></thead>
          {groups.map((g) => <tbody key={g}>
            <tr className="grp"><td colSpan={7}>{g}</td></tr>
            {exp.filter((x) => (x.group ?? "Other") === g).map((x) => (
              <tr key={x.category_id}>
                <td>{x.name}</td>
                <td className="num"><BudgetInput key={`${x.category_id}-${x.monthly_cents}`} r={x} onSave={(c) => save.mutate([x.category_id, c])} />
                  {x.monthly_cents != null && <label className="small muted" style={{ display: "block", whiteSpace: "nowrap" }} title="Carry what's left (or overspent) into later months of the year">
                    <input type="checkbox" checked={!!x.rollover} onChange={(e) => roll.mutate([x.category_id, x.monthly_cents!, e.target.checked])} /> Roll over</label>}</td>
                <td className="num muted">{x.planned_cents != null ? fmt(x.planned_cents) : ""}<Carry r={x} /></td>
                <td className="num">{fmt(x.actual_cents)}</td>
                <td className={"num " + ((x.remaining_cents ?? 0) < 0 ? "neg" : "")}>{x.remaining_cents != null ? (x.remaining_cents < 0 ? `${fmt(-x.remaining_cents)} over` : fmt(x.remaining_cents)) : ""}</td>
                <td><Bar r={x} pace={r.pace} /></td>
                <td className="num muted small">{x.avg_monthly_cents ? <span className="click" title="Use as budget" onClick={() => save.mutate([x.category_id, Math.ceil(x.avg_monthly_cents / 500) * 500])}>{fmt(x.avg_monthly_cents)}</span> : ""}</td>
              </tr>))}
          </tbody>)}
          {r.uncategorized.out_cents > 0 && <tbody><tr><td><a href="#Transactions">Uncategorized</a></td><td /><td /><td className="num">{fmt(r.uncategorized.out_cents)}</td><td colSpan={3} className="muted small">categorize these to see where they belong</td></tr></tbody>}
        </table>

        {(inc.length > 0 || r.uncategorized.in_cents > 0) && <>
          <h2>Income</h2>
          <table className="budget">
            <thead><tr><th>Category</th><th className="num">Expected / mo</th><th className="num">{scaled ? "This period" : "Expected"}</th><th className="num">Received</th><th className="num">3-mo avg</th></tr></thead>
            <tbody>{inc.map((x) => <tr key={x.category_id}><td>{x.name}</td>
              <td className="num"><BudgetInput key={`${x.category_id}-${x.monthly_cents}`} r={x} onSave={(c) => save.mutate([x.category_id, c])} /></td>
              <td className="num muted">{x.planned_cents != null ? fmt(x.planned_cents) : ""}</td><td className="num pos">{fmt(x.actual_cents)}</td>
              <td className="num muted small">{x.avg_monthly_cents ? fmt(x.avg_monthly_cents) : ""}</td></tr>)}
              {r.uncategorized.in_cents > 0 && <tr><td><a href="#Transactions">Uncategorized</a></td><td /><td /><td className="num pos">{fmt(r.uncategorized.in_cents)}</td><td /></tr>}
            </tbody>
          </table>
        </>}
        <p className="muted small">Roll over uses each category's current budget for past months and starts fresh every January.</p>
        <p className="muted small">Transfers between your accounts and credit-card payments aren't counted. Refunds reduce spending in their category.</p>
      </>}
    </>
  );
}
