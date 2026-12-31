import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, toCents, type Account, type Category, type Txn } from "../api";
import Combo, { acctOpts, catOpts } from "../Combo";

interface SplitRow { category_id: string; amount: string }
interface Payee { payee: string; account_id: number; amount_cents: number; category_id: number | null; count: number }
const today = () => new Date().toLocaleDateString("en-CA");
const store = { get: (k: string) => localStorage.getItem("cf." + k) ?? "", set: (k: string, v: string) => localStorage.setItem("cf." + k, v) };

/** Phone-first quick entry. Remembers who's using this phone and the last account. */
export default function Add() {
  const qc = useQueryClient();
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/api/accounts") });
  const { data: cats = [] } = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/api/categories") });
  const { data: payees = [] } = useQuery({ queryKey: ["payees"], queryFn: () => api.get<Payee[]>("/api/payees/recent") });
  const open = accounts.filter((a) => !a.is_archived);

  const [who, setWho] = useState(store.get("who"));
  const [out, setOut] = useState(true);
  const [amount, setAmount] = useState("");
  const [payee, setPayee] = useState("");
  const [cat, setCat] = useState<number | null>(null);
  const [acct, setAcct] = useState<number>(+store.get("account") || 0);
  const [date, setDate] = useState(today());
  const [memo, setMemo] = useState("");
  const [splits, setSplits] = useState<SplitRow[] | null>(null);
  const [saved, setSaved] = useState<Txn[]>([]);
  const account = open.find((a) => a.id === acct)?.id ?? open[0]?.id;

  const topCats = useMemo(() => {
    const n = new Map<number, number>();
    for (const p of payees) if (p.category_id) n.set(p.category_id, (n.get(p.category_id) ?? 0) + p.count);
    return cats.filter((c) => c.kind === (out ? "expense" : "income")).sort((a, b) => (n.get(b.id) ?? 0) - (n.get(a.id) ?? 0)).slice(0, 8);
  }, [payees, cats, out]);

  const pick = (name: string) => {
    setPayee(name);
    const p = payees.find((x) => x.payee.toLowerCase() === name.trim().toLowerCase());
    if (p) { if (p.category_id) setCat(p.category_id); if (open.some((a) => a.id === p.account_id)) setAcct(p.account_id); setOut(p.amount_cents < 0); }
  };
  const cents = toCents(amount);
  const sign = out ? -1 : 1;
  const splitCents = splits?.map((s) => toCents(s.amount));
  const splitLeft = splitCents ? (isNaN(cents) ? 0 : cents) - splitCents.reduce((a, c) => a + (isNaN(c) ? 0 : c), 0) : 0;
  const splitsOk = !splitCents || (splitCents.length >= 2 && splitCents.every((c) => !isNaN(c) && c > 0) && splitLeft === 0);
  const valid = !!account && !isNaN(cents) && cents > 0 && payee.trim() !== "" && splitsOk;
  const catOptions = catOpts(cats, { kind: out ? "expense" : "income", lead: [{ value: "", label: "Uncategorized" }] });
  const upd = (i: number, patch: Partial<SplitRow>) => setSplits(splits && splits.map((x, j) => j === i ? { ...x, ...patch } : x));
  const toggleSplit = () => setSplits(splits ? null : [{ category_id: cat ? String(cat) : "", amount: isNaN(cents) ? "" : (cents / 100).toFixed(2) }, { category_id: "", amount: "" }]);
  const save = useMutation({
    mutationFn: () => api.post<Txn>("/api/transactions", { account_id: account, date, amount_cents: sign * cents,
      payee: payee.trim(), memo: memo || null, tags: who ? [who.toLowerCase()] : [],
      ...(splits ? { splits: splits.map((s) => ({ category_id: s.category_id ? +s.category_id : null, amount_cents: sign * toCents(s.amount) })) } : { category_id: cat }) }),
    onSuccess: (t) => {
      store.set("account", String(account)); setSaved([t, ...saved].slice(0, 5));
      setAmount(""); setPayee(""); setCat(null); setSplits(null); setMemo(""); setDate(today());
      qc.invalidateQueries();
    },
  });

  if (!who) return <div className="add">
    <h1>Who's using this phone?</h1>
    <p className="muted">Entries you add get tagged with this name.</p>
    <form onSubmit={(e) => { e.preventDefault(); const v = (e.currentTarget.elements.namedItem("n") as HTMLInputElement).value.trim(); if (v) { store.set("who", v); setWho(v); } }}>
      <input name="n" className="big-in" placeholder="Your first name" autoFocus /><button className="go">Continue</button></form>
  </div>;

  return (
    <form className="add" onSubmit={(e) => { e.preventDefault(); if (valid) save.mutate(); }}>
      <div className="seg wide">
        <button type="button" className={out ? "active" : ""} onClick={() => setOut(true)}>Spent</button>
        <button type="button" className={!out ? "active" : ""} onClick={() => setOut(false)}>Received</button>
      </div>
      <div className="amount"><span>$</span><input inputMode="decimal" placeholder="0.00" value={amount} autoFocus
        onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} aria-label="Amount" /></div>
      <input className="big-in" list="payees" placeholder={out ? "Where? (store, person…)" : "From?"} value={payee}
        onChange={(e) => pick(e.target.value)} autoCapitalize="words" aria-label="Payee" />
      <datalist id="payees">{payees.map((p) => <option key={p.payee} value={p.payee} />)}</datalist>
      {splits ? <div className="splits">
        {splits.map((s, i) => (
          <div className="split-row" key={i}>
            <Combo value={s.category_id} onChange={(v) => upd(i, { category_id: v })} options={catOptions} aria-label={`Split ${i + 1} category`} />
            <input className="big-in" inputMode="decimal" placeholder="0.00" value={s.amount} aria-label={`Split ${i + 1} amount`}
              onChange={(e) => upd(i, { amount: e.target.value.replace(/[^\d.]/g, "") })} />
            {splits.length > 2 && <button type="button" className="chip" aria-label="Remove split" onClick={() => setSplits(splits.filter((_, j) => j !== i))}>✕</button>}
          </div>))}
        <div className="split-row between">
          <button type="button" className="chip" onClick={() => setSplits([...splits, { category_id: "", amount: splitLeft > 0 ? (splitLeft / 100).toFixed(2) : "" }])}>+ Add split</button>
          <span className={splitLeft === 0 ? "muted" : "error"}>{splitLeft === 0 ? "Balanced" : `${splitLeft < 0 ? "Over by " + fmt(-splitLeft) : fmt(splitLeft) + " unassigned"}`}</span>
        </div>
        <button type="button" className="chip" onClick={toggleSplit}>Remove split</button>
      </div> : <div className="chips">
        {topCats.map((c) => <button type="button" key={c.id} className={cat === c.id ? "chip on" : "chip"} onClick={() => setCat(cat === c.id ? null : c.id)}>{c.name}</button>)}
        <Combo className={"chip" + (cat && !topCats.some((c) => c.id === cat) ? " on" : "")} value={cat && !topCats.some((c) => c.id === cat) ? String(cat) : ""}
          onChange={(v) => setCat(v ? +v : null)} aria-label="Other category" placeholder="More…" options={catOpts(cats)} />
        <button type="button" className="chip" onClick={toggleSplit}>Split…</button>
      </div>}
      <div className="two">
        <label>Account<Combo value={String(account ?? "")} onChange={(v) => setAcct(+v)} options={acctOpts(open)} /></label>
        <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
      </div>
      <input className="big-in" placeholder="Note (optional)" value={memo} onChange={(e) => setMemo(e.target.value)} />
      <button className="go" disabled={!valid || save.isPending}>{save.isPending ? "Saving…" : valid ? `Add ${out ? "−" : "+"}$${(cents / 100).toFixed(2)}` : "Add"}</button>
      {save.error && <p className="error">{String(save.error.message)}</p>}
      {!open.length && <p className="error">Add an account first (Accounts tab on the computer).</p>}
      {saved.length > 0 && <div className="saved">
        <div className="muted small">Just added</div>
        {saved.map((t) => <div key={t.id} className="row between"><span>✓ {t.payee}</span><span className={t.amount_cents > 0 ? "pos" : ""}>{fmt(t.amount_cents)}</span></div>)}
      </div>}
      <p className="muted small center">Adding as {who} · <a href="#Add" onClick={() => { store.set("who", ""); setWho(""); }}>change</a> · <a href="#Dashboard">Full app</a></p>
      <p className="muted small center">When the same purchase later comes in from a bank import, it's matched to this entry instead of duplicated.</p>
    </form>
  );
}
