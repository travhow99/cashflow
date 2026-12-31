import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, shortDate, toCents, type Account, type Auth } from "../api";

interface Goal {
  id: number; name: string; private: boolean; mine: boolean; shared: boolean; owner?: string; account_id: number | null; monthly_cents: number; contribute_day: number | null;
  target_cents: number | null; due_date: string | null; balance_cents: number | null; behind_cents: number | null; progress_pct?: number; funded?: boolean;
  months_left?: number; needed_monthly_cents?: number; on_track?: boolean; months_to_go?: number;
}
interface List { goals: Goal[]; total_balance_cents: number; reserved_in_spendable_cents: number; monthly_total_cents: number }
interface Entry { date: string; amount_cents: number; kind: string; note: string | null }
const blank = { name: "", account_id: "", monthly: "", day: "1", target: "", due: "", start: "", shared: "yes" };
const KIND: Record<string, string> = { monthly: "Monthly set-aside", deposit: "Added", withdrawal: "Used", short: "Didn't fit" };

function Bar({ pct, ok }: { pct: number; ok: boolean }) {
  return <div style={{ background: "var(--line)", borderRadius: 4, height: 8, overflow: "hidden" }}><div style={{ width: `${pct}%`, height: "100%", background: ok ? "var(--accent)" : "var(--warn)" }} /></div>;
}

function History({ id }: { id: number }) {
  const { data = [] } = useQuery({ queryKey: ["goal-entries", id], queryFn: () => api.get<Entry[]>(`/api/goals/${id}/entries`) });
  if (!data.length) return <p className="muted small">No activity yet.</p>;
  return <table style={{ marginTop: 6 }}><tbody>{data.map((e, i) => (
    <tr key={i}><td className="small">{shortDate(e.date)}</td><td className="small">{KIND[e.kind] ?? e.kind}{e.note && <span className="muted"> · {e.note}</span>}</td>
      <td className={"num small " + (e.amount_cents < 0 ? "neg" : e.amount_cents > 0 ? "pos" : "muted")}>{e.kind === "short" ? "—" : fmt(e.amount_cents)}</td></tr>))}</tbody></table>;
}

function Card({ g, accounts, onChanged, edit }: { g: Goal; accounts: Account[]; onChanged: () => void; edit: (g: Goal) => void }) {
  const [open, setOpen] = useState(false);
  const [amt, setAmt] = useState("");
  const [err, setErr] = useState("");
  const move = useMutation({ mutationFn: (kind: "deposit" | "withdraw") => api.post(`/api/goals/${g.id}/${kind}`, { amount_cents: toCents(amt) }),
    onSuccess: () => { setAmt(""); setErr(""); onChanged(); }, onError: (e: Error) => setErr(e.message) });
  const del = useMutation({ mutationFn: () => api.del(`/api/goals/${g.id}`), onSuccess: onChanged });
  if (g.private) return (
    <div className="card" style={{ minWidth: 260 }}><strong>🔒 Private goal</strong>
      <div className="small muted">{g.monthly_cents ? `${fmt(g.monthly_cents)} a month is set aside for it` : "Money is set aside for it"}, so it isn't counted as free to spend.</div></div>);
  const acct = accounts.find((a) => a.id === g.account_id);
  const pct = g.progress_pct ?? 0;
  return (
    <div className="card" style={{ minWidth: 280 }}>
      <div className="row between"><strong>{g.name}{!g.shared && <span className="muted small" title="Only you see the name and balance"> 🔒</span>}</strong>
        <span className="small muted">{acct?.name}</span></div>
      <div className="big">{fmt(g.balance_cents ?? 0)}{g.target_cents ? <span className="small muted"> of {fmt(g.target_cents)}</span> : null}</div>
      {g.target_cents ? <Bar pct={pct} ok={g.on_track !== false} /> : null}
      <div className="small muted" style={{ marginTop: 4 }}>
        {g.funded ? "✓ Fully funded" : <>
          {g.monthly_cents ? `${fmt(g.monthly_cents)}/mo on day ${g.contribute_day}` : "No monthly amount"}
          {g.months_left != null && ` · due ${shortDate(g.due_date!)}`}
          {g.months_to_go != null && ` · about ${g.months_to_go} months to go`}</>}
      </div>
      {g.on_track === false && <div className="warnc small">Needs {fmt(g.needed_monthly_cents!)}/mo to be ready by {shortDate(g.due_date!)} ({g.months_left} months).</div>}
      {g.on_track === true && <div className="pos small">On track for {shortDate(g.due_date!)}.</div>}
      {!!g.behind_cents && <div className="error small">Behind by {fmt(g.behind_cents)}: some months didn't fit in safe-to-spend. Adding money here makes it up.</div>}
      <div className="row" style={{ marginTop: 8, flexWrap: "wrap" }}>
        <input className="money" value={amt} onChange={(e) => setAmt(e.target.value)} inputMode="decimal" placeholder="$" aria-label="Amount" />
        <button disabled={!amt || move.isPending} onClick={() => move.mutate("deposit")}>Add</button>
        <button className="ghost" disabled={!amt || move.isPending} onClick={() => move.mutate("withdraw")} title="Use money from this goal (it becomes spendable again)">Use</button>
        <button className="ghost" onClick={() => setOpen(!open)}>{open ? "Hide" : "History"}</button>
        <button className="ghost" onClick={() => edit(g)}>Edit</button>
        <button className="ghost" onClick={() => confirm(`Delete "${g.name}"? Its ${fmt(g.balance_cents ?? 0)} counts as free to spend again.`) && del.mutate()}>Delete</button>
      </div>
      {err && <p className="error small">{err}</p>}
      {open && <History id={g.id} />}
    </div>
  );
}

export default function Goals() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["goals"], queryFn: () => api.get<List>("/api/goals") });
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/api/accounts") });
  const { data: auth } = useQuery({ queryKey: ["auth"], queryFn: () => api.get<Auth>("/api/auth/status") });
  const [f, setF] = useState(blank);
  const [editing, setEditing] = useState<number | null>(null);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState("");
  const usable = accounts.filter((a) => a.type !== "credit" && a.type !== "loan" && (!a.owner || a.owner === auth?.who));
  const set = (k: keyof typeof blank) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["goals"] }); qc.invalidateQueries({ queryKey: ["forecast"] }); qc.invalidateQueries({ queryKey: ["goal-entries"] }); };
  const body = () => ({ name: f.name, account_id: +(f.account_id || usable[0]?.id), monthly_cents: toCents(f.monthly || "0"), contribute_day: +f.day || 1,
    target_cents: f.target ? toCents(f.target) : null, due_date: f.due || null, shared: f.shared === "yes", initial_balance_cents: toCents(f.start || "0") || 0 });
  const save = useMutation({ mutationFn: () => editing ? api.put(`/api/goals/${editing}`, body()) : api.post("/api/goals", body()),
    onSuccess: () => { refresh(); setF(blank); setEditing(null); setOpen(false); setErr(""); }, onError: (e: Error) => setErr(e.message) });
  const edit = (g: Goal) => { setEditing(g.id); setOpen(true);
    setF({ name: g.name, account_id: String(g.account_id ?? ""), monthly: (g.monthly_cents / 100).toFixed(2), day: String(g.contribute_day ?? 1),
      target: g.target_cents ? (g.target_cents / 100).toFixed(2) : "", due: g.due_date ?? "", start: "", shared: g.shared ? "yes" : "no" }); };
  if (!data) return null;
  return (
    <>
      <div className="row between"><h1>Goals & sinking funds</h1>
        {!open && <button onClick={() => { setOpen(true); setEditing(null); setF(blank); }}>+ New goal</button>}</div>
      <p className="muted small">Money you set aside each month for things like an emergency fund, a 529 or a yearly bill. It stays in its account, but Cashflow counts it as spoken for:
        it is <strong>never included in safe-to-spend</strong>, and never offered to cover a shortfall. If a month's amount doesn't fit in safe-to-spend, only what fits is set aside and the goal shows how far behind it is.</p>
      {data.reserved_in_spendable_cents > 0 && <p className="small">{fmt(data.reserved_in_spendable_cents)} set aside in checking-type accounts is held back from safe-to-spend. {fmt(data.monthly_total_cents)} a month goes into goals.</p>}

      {open && (
        <form className="card" style={{ maxWidth: 640 }} onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <div className="row" style={{ flexWrap: "wrap" }}>
            <label className="grow">Name<input value={f.name} onChange={set("name")} required autoFocus placeholder="Emergency fund, 529, Car insurance…" /></label>
            <label>Held in<select value={f.account_id || String(usable[0]?.id ?? "")} onChange={set("account_id")}>{usable.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
            <label>Each month $<input value={f.monthly} onChange={set("monthly")} inputMode="decimal" placeholder="200" /></label>
            <label title="Day of the month it is set aside (1-28)">On day<input value={f.day} onChange={set("day")} inputMode="numeric" style={{ width: 56 }} /></label>
            <label>Goal amount $<input value={f.target} onChange={set("target")} inputMode="decimal" placeholder="optional" /></label>
            <label title="For a yearly bill: when it's due. Cashflow works out the monthly amount needed.">Needed by<input type="date" value={f.due} onChange={set("due")} /></label>
            {!editing && <label>Already set aside $<input value={f.start} onChange={set("start")} inputMode="decimal" placeholder="0" /></label>}
            <label>Who sees it<select value={f.shared} onChange={set("shared")}>
              <option value="yes">Shared: both of us see everything</option><option value="no">Private: the other person sees only "Private goal" and the monthly amount</option></select></label>
          </div>
          <p className="muted small">Pick the account where the money really sits. In a checking account it lowers safe-to-spend; in a savings account it just stays out of shortfall suggestions.</p>
          {err && <p className="error small">{err}</p>}
          <div className="row"><button disabled={save.isPending}>{editing ? "Save" : "Create goal"}</button><button type="button" className="ghost" onClick={() => { setOpen(false); setEditing(null); setErr(""); }}>Cancel</button></div>
        </form>)}

      <div className="cards" style={{ marginTop: 12 }}>
        {data.goals.map((g) => <Card key={g.id} g={g} accounts={accounts} onChanged={refresh} edit={edit} />)}
        {!data.goals.length && !open && <p className="muted">No goals yet. Try an emergency fund, or a "Car insurance" fund with the amount and due date and let Cashflow work out the monthly amount.</p>}
      </div>
    </>
  );
}
