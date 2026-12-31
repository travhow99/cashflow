import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, shortDate, toCents, today, type Account, type Bill, type BillSuggestion, type Bucket, type Category, type Frequency, type Income } from "../api";
import Combo, { acctOpts, catOpts } from "../Combo";

const FREQS: [Frequency, string][] = [["biweekly", "Every 2 weeks"], ["weekly", "Weekly"], ["semimonthly", "Twice a month"],
  ["monthly", "Monthly"], ["quarterly", "Quarterly"], ["yearly", "Yearly"], ["custom_days", "Every N days"], ["once", "One time"]];
const freqLabel = (f: string) => FREQS.find(([k]) => k === f)?.[1] ?? f;

type Kind = "income" | "bills";
const blank = (kind: Kind, acct: string) => ({
  name: "", owner: "", account_id: acct, amount: "", frequency: (kind === "income" ? "biweekly" : "monthly") as Frequency,
  anchor_date: today(), day1: "", day2: "", interval_days: "", adjust: "before", end_date: "", match_payee: "",
  mode: kind === "income" ? "fixed" : "fixed", category_id: "", active: true,
});

function ScheduleSection({ kind, accounts, cats }: { kind: Kind; accounts: Account[]; cats: Category[] }) {
  const qc = useQueryClient();
  const { data: items = [] } = useQuery({ queryKey: [kind], queryFn: () => api.get<(Income | Bill)[]>(`/api/${kind}`) });
  const firstAcct = accounts.find((a) => a.role === "spendable")?.id ?? accounts[0]?.id ?? "";
  const [f, setF] = useState(blank(kind, String(firstAcct)));
  const [editing, setEditing] = useState<number | null>(null);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState("");
  const set = (k: keyof ReturnType<typeof blank>) => (e: { target: { value: string; checked?: boolean; type?: string } }) =>
    setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const isIncome = kind === "income";
  const acctName = (id: number) => accounts.find((a) => a.id === id)?.name ?? "?";

  const close = () => { setOpen(false); setEditing(null); setErr(""); setF(blank(kind, String(firstAcct))); };
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {
        name: f.name, account_id: +(f.account_id || firstAcct), amount_cents: toCents(f.amount), frequency: f.frequency,
        anchor_date: f.anchor_date, day1: f.day1 ? +f.day1 : null, day2: f.day2 ? +f.day2 : null,
        interval_days: f.interval_days ? +f.interval_days : null, adjust: f.adjust, end_date: f.end_date || null,
        match_payee: f.match_payee || null, category_id: f.category_id ? +f.category_id : null, active: f.active,
      };
      if (isIncome) { body.owner = f.owner || null; body.estimate = f.mode; } else body.kind = f.mode;
      return editing ? api.put(`/api/${kind}/${editing}`, body) : api.post(`/api/${kind}`, body);
    },
    onSuccess: () => { qc.invalidateQueries(); close(); },
    onError: (e: Error) => setErr(e.message),
  });
  const del = useMutation({ mutationFn: (id: number) => api.del(`/api/${kind}/${id}`), onSuccess: () => qc.invalidateQueries() });
  const edit = (x: Income | Bill) => {
    setEditing(x.id); setOpen(true);
    setF({ name: x.name, owner: (x as Income).owner ?? "", account_id: String(x.account_id), amount: (x.amount_cents / 100).toFixed(2),
      frequency: x.frequency, anchor_date: x.anchor_date, day1: x.day1?.toString() ?? "", day2: x.day2?.toString() ?? "",
      interval_days: x.interval_days?.toString() ?? "", adjust: x.adjust, end_date: x.end_date ?? "", match_payee: x.match_payee ?? "",
      mode: isIncome ? (x as Income).estimate : (x as Bill).kind, category_id: x.category_id?.toString() ?? "", active: x.active });
  };
  const monthly = ["monthly", "quarterly", "yearly"].includes(f.frequency);

  return (
    <section>
      <div className="row between"><h2>{isIncome ? "Paychecks & income" : "Bills"}</h2>
        {!open && <button onClick={() => setOpen(true)}>+ Add {isIncome ? "income" : "bill"}</button>}</div>
      {open && <form className="entry" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        <div className="row">
          <label className="grow">Name<input value={f.name} onChange={set("name")} required autoFocus placeholder={isIncome ? "My paycheck" : "Electric"} /></label>
          {isIncome && <label>Whose<input value={f.owner} onChange={set("owner")} placeholder="Me / Wife" /></label>}
          <label>{isIncome ? "Deposits to" : "Paid from"}<Combo value={f.account_id} onChange={(v) => set("account_id")({ target: { value: v } })} options={acctOpts(accounts)} /></label>
          <label>{isIncome ? "Expected net $" : "Amount $"}<input value={f.amount} onChange={set("amount")} inputMode="decimal" required /></label>
          <label>{isIncome ? "Estimate" : "Type"}<select value={f.mode} onChange={set("mode")}>
            {isIncome ? <><option value="fixed">Fixed amount</option><option value="conservative">Lowest of last 3</option><option value="average">Average of last 3</option></>
              : <><option value="fixed">Fixed</option><option value="variable">Variable (3-mo avg)</option></>}</select></label>
        </div>
        <div className="row">
          <label>How often<select value={f.frequency} onChange={set("frequency")}>{FREQS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
          <label title="Any date this has happened or will happen; it sets the cycle">{f.frequency === "once" ? "Date" : "A known date"}<input type="date" value={f.anchor_date} onChange={set("anchor_date")} required /></label>
          {(monthly || f.frequency === "semimonthly") && <label>{f.frequency === "semimonthly" ? "1st day" : "Day of month"}<input className="narrow" type="number" min={1} max={31} value={f.day1} onChange={set("day1")} placeholder={f.frequency === "semimonthly" ? "1" : "auto"} /></label>}
          {f.frequency === "semimonthly" && <label>2nd day<input className="narrow" type="number" min={1} max={31} value={f.day2} onChange={set("day2")} placeholder="15" /></label>}
          {f.frequency === "custom_days" && <label>Every N days<input className="narrow" type="number" min={1} value={f.interval_days} onChange={set("interval_days")} required /></label>}
          <label>Weekend/holiday<select value={f.adjust} onChange={set("adjust")}><option value="before">Move earlier</option><option value="after">Move later</option><option value="none">Don't move</option></select></label>
          <label title="Case-insensitive text in the bank's payee. Used to learn amounts and skip ones already paid.">Match payee<input value={f.match_payee} onChange={set("match_payee")} placeholder="e.g. ACME PAYROLL" /></label>
          <label>Category<Combo value={f.category_id} onChange={(v) => set("category_id")({ target: { value: v } })}
            options={catOpts(cats, { kind: isIncome ? "income" : "expense", lead: [{ value: "", label: "—" }] })} /></label>
          <label>Ends<input type="date" value={f.end_date} onChange={set("end_date")} /></label>
          <label className="check"><input type="checkbox" checked={f.active} onChange={set("active")} />Active</label>
          <button type="submit">{editing ? "Save" : "Add"}</button>
          <button type="button" className="ghost" onClick={close}>Cancel</button>
        </div>
        {err && <p className="error">{err}</p>}
      </form>}
      {items.length > 0 ? <table>
        <thead><tr><th>Name</th><th>Account</th><th>Schedule</th><th>Next</th><th className="num">Amount</th><th /></tr></thead>
        <tbody>{items.map((x) => {
          const b = x as Bill, inc = x as Income;
          const est = (isIncome ? inc.estimate !== "fixed" : b.kind === "variable") ? (x as Bill).estimate_cents : x.amount_cents;
          return (
            <tr key={x.id} className={x.active ? "" : "archived"}>
              <td>{x.name}{isIncome && inc.owner && <span className="muted"> · {inc.owner}</span>}</td>
              <td>{acctName(x.account_id)}</td>
              <td>{freqLabel(x.frequency)}{x.match_payee && <span className="tag">matches “{x.match_payee}”</span>}</td>
              <td>{x.next_dates.slice(0, 2).map(shortDate).join(", ") || <span className="muted">—</span>}</td>
              <td className="num">{fmt(est)}{!isIncome && b.kind === "variable" && <div className="muted small">avg, fallback {fmt(x.amount_cents)}</div>}
                {isIncome && inc.estimate !== "fixed" && <div className="muted small">{inc.estimate === "conservative" ? "lowest of last 3" : "avg of last 3"}, fallback {fmt(x.amount_cents)}</div>}</td>
              <td className="actions"><button className="ghost" onClick={() => edit(x)}>Edit</button>
                <button className="ghost" onClick={() => confirm(`Delete "${x.name}"?`) && del.mutate(x.id)}>Delete</button></td>
            </tr>);
        })}</tbody>
      </table> : !open && <p className="muted">None yet.</p>}
    </section>
  );
}

function Buckets({ accounts }: { accounts: Account[] }) {
  const qc = useQueryClient();
  const { data: items = [] } = useQuery({ queryKey: ["buckets"], queryFn: () => api.get<Bucket[]>("/api/buckets") });
  const reserves = accounts.filter((a) => a.role !== "spendable" && a.type !== "credit");
  const [f, setF] = useState({ name: "", account_id: "", allocated: "", target: "" });
  const [err, setErr] = useState("");
  const body = (x = f) => ({ name: x.name, account_id: +(x.account_id || reserves[0]?.id), allocated_cents: toCents(x.allocated || "0"), target_cents: x.target ? toCents(x.target) : null });
  const add = useMutation({ mutationFn: () => api.post("/api/buckets", body()), onSuccess: () => { qc.invalidateQueries(); setF({ name: "", account_id: "", allocated: "", target: "" }); setErr(""); }, onError: (e: Error) => setErr(e.message) });
  const upd = useMutation({ mutationFn: (b: Bucket) => api.put(`/api/buckets/${b.id}`, b), onSuccess: () => qc.invalidateQueries() });
  const del = useMutation({ mutationFn: (id: number) => api.del(`/api/buckets/${id}`), onSuccess: () => qc.invalidateQueries() });
  const acct = (id: number) => accounts.find((a) => a.id === id);
  return (
    <section>
      <h2>Savings buckets</h2>
      <p className="muted">Money set aside inside a savings account (emergency fund, taxes…). Shortfall suggestions never touch it.</p>
      {reserves.length === 0 ? <p className="muted">Add a savings account first.</p> :
        <form className="row" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
          <label>Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} required placeholder="Emergency fund" /></label>
          <label>In account<select value={f.account_id} onChange={(e) => setF({ ...f, account_id: e.target.value })}>{reserves.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
          <label>Set aside $<input value={f.allocated} onChange={(e) => setF({ ...f, allocated: e.target.value })} inputMode="decimal" /></label>
          <label>Goal $<input value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} inputMode="decimal" placeholder="optional" /></label>
          <button type="submit">Add bucket</button>
        </form>}
      {err && <p className="error">{err}</p>}
      {items.length > 0 && <table>
        <thead><tr><th>Bucket</th><th>Account</th><th className="num">Set aside</th><th className="num">Goal</th><th /></tr></thead>
        <tbody>{items.map((b) => (
          <tr key={b.id}><td>{b.name}</td><td>{acct(b.account_id)?.name}</td>
            <td className="num"><input className="money" defaultValue={(b.allocated_cents / 100).toFixed(2)} inputMode="decimal"
              onBlur={(e) => { const c = toCents(e.target.value); if (!isNaN(c) && c !== b.allocated_cents) upd.mutate({ ...b, allocated_cents: c }); }} /></td>
            <td className="num">{b.target_cents != null ? <>{fmt(b.target_cents)} <span className="muted small">({Math.round(100 * b.allocated_cents / Math.max(1, b.target_cents))}%)</span></> : "—"}</td>
            <td className="actions"><button className="ghost" onClick={() => confirm(`Delete "${b.name}"?`) && del.mutate(b.id)}>Delete</button></td>
          </tr>))}</tbody>
      </table>}
      {reserves.map((a) => {
        const used = items.filter((b) => b.account_id === a.id).reduce((s, b) => s + b.allocated_cents, 0);
        return used ? <p key={a.id} className="muted small">{a.name}: {fmt(a.balance_cents)} − {fmt(used)} in buckets = <strong>{fmt(a.balance_cents - used)}</strong> free to cover shortfalls</p> : null;
      })}
    </section>
  );
}

function Suggestion({ s, acctName }: { s: BillSuggestion; acctName: string }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(s.name);
  const [amount, setAmount] = useState((s.amount_cents / 100).toFixed(2));
  const [err, setErr] = useState("");
  const accept = useMutation({
    mutationFn: () => {
      const cents = toCents(amount);
      if (!(cents > 0)) throw new Error("Enter an amount");
      const { key, frequency, day1, anchor_date, account_id, kind, match_payee, category_id } = s;
      return api.post("/api/bills/suggestions/accept", { key, name: name.trim() || s.name, frequency, day1, anchor_date,
        account_id, kind, match_payee, category_id, amount_cents: cents, adjust: "before" });
    },
    onSuccess: () => qc.invalidateQueries(), onError: (e: Error) => setErr(e.message),
  });
  const dismiss = useMutation({
    mutationFn: () => api.post("/api/bills/suggestions/dismiss", { key: s.key, account_id: s.account_id }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["bill-suggestions"] }), onError: (e: Error) => setErr(e.message),
  });
  return (
    <div className="entry">
      <div className="row between">
        <div>
          <input value={name} onChange={(e) => setName(e.target.value)} aria-label="Bill name" />{" "}
          <span className="muted small">{acctName} · {freqLabel(s.frequency)}{s.next_date && <> · next {shortDate(s.next_date)}</>}</span>
        </div>
        <div className="actions">
          $<input className="money num" value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" aria-label="Amount" />
          {s.kind === "variable" && <span className="muted small"> avg of last 3</span>}{" "}
          <button onClick={() => accept.mutate()} disabled={accept.isPending}>Add</button>
          <button className="ghost" onClick={() => dismiss.mutate()} disabled={dismiss.isPending}>Dismiss</button>
        </div>
      </div>
      <div className="muted small">
        Seen {s.occurrences}× · {Math.round(s.confidence * 100)}% confident · matches “{s.match_payee}” ·{" "}
        <button className="ghost small" onClick={() => setOpen(!open)}>{open ? "hide history" : "history"}</button>
      </div>
      {open && <table className="small"><tbody>{s.samples.map((x, i) => (
        <tr key={i}><td>{shortDate(x.date)}</td><td className="muted">{x.payee}</td><td className="num">{fmt(-x.amount_cents)}</td></tr>))}</tbody></table>}
      {err && <p className="error">{err}</p>}
    </div>
  );
}

function DetectedBills({ accounts }: { accounts: Account[] }) {
  const { data: items = [] } = useQuery({ queryKey: ["bill-suggestions"], queryFn: () => api.get<BillSuggestion[]>("/api/bills/suggestions") });
  if (!items.length) return null;
  const acctName = (id: number) => accounts.find((a) => a.id === id)?.name ?? "?";
  return (
    <section>
      <h2>Detected recurring bills</h2>
      <p className="muted">Regular payments found in your history that aren't set up as bills yet.</p>
      {items.map((s) => <Suggestion key={`${s.key}|${s.account_id}`} s={s} acctName={acctName(s.account_id)} />)}
    </section>
  );
}

export default function Plan() {
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/api/accounts") });
  const { data: cats = [] } = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/api/categories") });
  if (!accounts.length) return <><h1>Plan</h1><p>Add an account first (Accounts tab).</p></>;
  return (
    <>
      <h1>Plan</h1>
      <ScheduleSection kind="income" accounts={accounts} cats={cats} />
      <DetectedBills accounts={accounts} />
      <ScheduleSection kind="bills" accounts={accounts} cats={cats} />
      <Buckets accounts={accounts} />
      <p className="muted small">Credit cards: set the statement close day, due day and “Pay from” account on the Accounts tab; the statement balance is scheduled automatically.</p>
    </>
  );
}
