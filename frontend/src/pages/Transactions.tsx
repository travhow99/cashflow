import { useRef, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, payeePattern, qs, toCents, today, type Account, type Category, type Txn } from "../api";
import Combo, { acctOpts, catOpts } from "../Combo";

const UNC = [{ value: "", label: "Uncategorized" }];

type Mode = "out" | "in" | "transfer";
interface SplitRow { category_id: string; amount: string }
const PAGE = 100;

const emptyForm = (account = "") => ({
  mode: "out" as Mode, date: today(), account_id: account, to_account_id: "", payee: "", amount: "",
  category_id: "", status: "posted", memo: "", tags: "", refund: false, always: false,
});

export default function Transactions() {
  const qc = useQueryClient();
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/api/accounts") });
  const { data: cats = [] } = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/api/categories") });
  const acctName = (id: number) => accounts.find((a) => a.id === id)?.name ?? "?";
  const catName = (id: number | null) => (id ? cats.find((c) => c.id === id)?.name ?? "?" : "Uncategorized");

  // ---- filters
  const [flt, setFlt] = useState({ q: "", account_id: "", category_id: "", start: "", end: "", type: "", status: "", uncategorized: false, min: "", max: "" });
  const [page, setPage] = useState(0);
  const params = {
    q: flt.q, account_id: flt.account_id, category_id: flt.category_id, start: flt.start, end: flt.end,
    type: flt.type, status: flt.status, uncategorized: flt.uncategorized,
    min_amount: flt.min ? toCents(flt.min) : "", max_amount: flt.max ? toCents(flt.max) : "",
  };
  const { data } = useQuery({
    queryKey: ["txns", params, page], placeholderData: keepPreviousData,
    queryFn: () => api.get<{ items: Txn[]; total: number }>(`/api/transactions?${qs({ ...params, limit: PAGE, offset: page * PAGE })}`),
  });
  const setF = (k: keyof typeof flt) => (e: { target: { value: string; checked?: boolean; type?: string } }) => {
    setPage(0); setFlt({ ...flt, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  };

  // ---- entry form
  const [f, setForm] = useState(emptyForm());
  const [splits, setSplits] = useState<SplitRow[] | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  const [err, setErr] = useState("");
  const payeeRef = useRef<HTMLInputElement>(null);
  const account = f.account_id || (accounts[0] ? String(accounts[0].id) : "");
  const sign = f.mode === "in" ? 1 : -1;

  const reset = () => {
    const wasEditing = editing;
    setForm({ ...emptyForm(account), date: f.date }); setSplits(null); setEditing(null); setErr("");
    if (!wasEditing) payeeRef.current?.focus();
  };
  const closeAdd = () => { setAdding(false); reset(); };
  const save = useMutation({
    mutationFn: async () => {
      const cents = toCents(f.amount);
      if (!cents || cents <= 0) throw new Error("Enter a positive amount");
      if (f.mode === "transfer") {
        if (!f.to_account_id) throw new Error("Pick the destination account");
        return api.post("/api/transfers", { from_account_id: +account, to_account_id: +f.to_account_id, amount_cents: cents, date: f.date, memo: f.memo || null, status: f.status });
      }
      const body: Record<string, unknown> = {
        account_id: +account, date: f.date, amount_cents: sign * cents, payee: f.payee, memo: f.memo || null,
        status: f.status, type: f.refund ? "refund" : null, tags: f.tags.split(",").map((t) => t.trim()).filter(Boolean),
      };
      if (splits) {
        const rows = splits.map((s) => ({ category_id: s.category_id ? +s.category_id : null, amount_cents: sign * toCents(s.amount) }));
        if (rows.some((r) => isNaN(r.amount_cents))) throw new Error("Every split needs an amount");
        if (rows.reduce((a, r) => a + r.amount_cents, 0) !== sign * cents) throw new Error("Splits must add up to the total");
        body.splits = rows;
      } else body.category_id = f.category_id ? +f.category_id : null;
      const saved = await (editing ? api.put(`/api/transactions/${editing}`, body) : api.post("/api/transactions", body));
      if (f.always && f.category_id && !splits && payeePattern(f.payee)) {
        await api.post("/api/rules?apply=true", { pattern: payeePattern(f.payee), category_id: +f.category_id,
          direction: sign > 0 ? "in" : "out" });
      }
      return saved;
    },
    onSuccess: () => { qc.invalidateQueries(); reset(); },
    onError: (e: Error) => setErr(e.message),
  });
  // ---- inline category change (single-split rows)
  const setCat = useMutation({
    mutationFn: ({ t, category_id }: { t: Txn; category_id: number | null }) => api.put(`/api/transactions/${t.id}`, {
      account_id: t.account_id, date: t.date, amount_cents: t.amount_cents, payee: t.payee, memo: t.memo,
      status: t.status, type: t.type === "refund" ? "refund" : null, tags: t.tags.map((x) => x.name), category_id,
    }),
    onMutate: ({ t, category_id }) => {
      qc.setQueriesData<{ items: Txn[]; total: number }>({ queryKey: ["txns"] }, (old) => old && {
        ...old, items: old.items.map((x) => x.id === t.id ? { ...x, splits: x.splits.map((sp) => ({ ...sp, category_id })) } : x),
      });
    },
    onSettled: () => qc.invalidateQueries(),
    onError: (e: Error) => alert(e.message),
  });
  const del = useMutation({ mutationFn: (t: Txn) => api.del(`/api/transactions/${t.id}`), onSuccess: () => qc.invalidateQueries() });

  const edit = (t: Txn) => {
    if (t.type === "transfer") return;
    const abs = (c: number) => (Math.abs(c) / 100).toFixed(2);
    setAdding(false); setErr("");
    setEditing(t.id);
    setForm({ mode: t.amount_cents > 0 ? "in" : "out", date: t.date, account_id: String(t.account_id), to_account_id: "",
      payee: t.payee, amount: abs(t.amount_cents), category_id: t.splits.length === 1 ? String(t.splits[0].category_id ?? "") : "",
      status: t.status, memo: t.memo ?? "", tags: t.tags.map((x) => x.name).join(", "), refund: t.type === "refund", always: false });
    setSplits(t.splits.length > 1 ? t.splits.map((s) => ({ category_id: String(s.category_id ?? ""), amount: abs(s.amount_cents) })) : null);
  };
  const set = (k: keyof ReturnType<typeof emptyForm>) => (e: { target: { value: string; checked?: boolean; type?: string } }) =>
    setForm({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const splitLeft = splits ? toCents(f.amount || "0") - splits.reduce((a, s) => a + (toCents(s.amount) || 0), 0) : 0;

  const entryForm = (
      <form className="entry" onKeyDown={(e) => { if (e.key === "Escape") (editing ? reset() : closeAdd()); }} onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        <div className="seg">
          {(["out", "in", "transfer"] as Mode[]).map((m) => (
            <button type="button" key={m} disabled={!!editing && m === "transfer"} className={f.mode === m ? "active" : ""}
              onClick={() => { setForm({ ...f, mode: m }); if (m === "transfer") setSplits(null); }}>
              {m === "out" ? "− Money out" : m === "in" ? "+ Money in" : "⇄ Transfer"}</button>))}
        </div>
        <div className="row">
          <label>Date<input type="date" value={f.date} onChange={set("date")} required /></label>
          <label>{f.mode === "transfer" ? "From" : "Account"}<Combo value={account} onChange={(v) => set("account_id")({ target: { value: v } })} options={acctOpts(accounts)} /></label>
          {f.mode === "transfer"
            ? <label>To<Combo value={f.to_account_id} onChange={(v) => set("to_account_id")({ target: { value: v } })} placeholder="Choose…"
                options={acctOpts(accounts.filter((a) => String(a.id) !== account))} /></label>
            : <label className="grow">Payee<input ref={payeeRef} value={f.payee} onChange={set("payee")} autoFocus={!editing} /></label>}
          <label>Amount<input value={f.amount} onChange={set("amount")} inputMode="decimal" placeholder="0.00" required /></label>
          {f.mode !== "transfer" && !splits && <label>Category<Combo value={f.category_id} onChange={(v) => set("category_id")({ target: { value: v } })}
            options={catOpts(cats, { kind: f.mode === "in" && !f.refund ? "income" : "expense", lead: UNC })} /></label>}
          <label>Status<select value={f.status} onChange={set("status")}><option>posted</option><option>pending</option><option>scheduled</option></select></label>
        </div>
        <div className="row">
          <label className="grow">Memo<input value={f.memo} onChange={set("memo")} /></label>
          {f.mode !== "transfer" && <label>Tags<input value={f.tags} onChange={set("tags")} placeholder="comma, separated" /></label>}
          {f.mode === "in" && <label className="check"><input type="checkbox" checked={f.refund} onChange={set("refund")} />Refund</label>}
          {f.mode !== "transfer" && !splits && f.category_id && payeePattern(f.payee) && <label className="check" title="Creates a rule and applies it to other uncategorized transactions">
            <input type="checkbox" checked={f.always} onChange={set("always")} />Always for “{payeePattern(f.payee)}”</label>}
          {f.mode !== "transfer" && <button type="button" className="ghost" onClick={() => setSplits(splits ? null : [{ category_id: f.category_id, amount: f.amount }, { category_id: "", amount: "" }])}>
            {splits ? "Remove split" : "Split"}</button>}
          <button type="submit">{editing ? "Save" : "Add"}</button>
          <button type="button" className="ghost" onClick={editing ? reset : closeAdd}>{editing ? "Cancel" : "Close"}</button>
        </div>
        {splits && <div className="splits">
          {splits.map((s, i) => (
            <div className="row" key={i}>
              <Combo value={s.category_id} onChange={(v) => setSplits(splits.map((x, j) => j === i ? { ...x, category_id: v } : x))}
                options={catOpts(cats, { lead: UNC })} />
              <input value={s.amount} inputMode="decimal" placeholder="0.00" onChange={(e) => setSplits(splits.map((x, j) => j === i ? { ...x, amount: e.target.value } : x))} />
              {splits.length > 2 && <button type="button" className="ghost" onClick={() => setSplits(splits.filter((_, j) => j !== i))}>✕</button>}
            </div>))}
          <div className="row"><button type="button" className="ghost" onClick={() => setSplits([...splits, { category_id: "", amount: splitLeft > 0 ? (splitLeft / 100).toFixed(2) : "" }])}>+ Add split</button>
            <span className={splitLeft === 0 ? "muted" : "error"}>{splitLeft === 0 ? "Balanced" : `${fmt(splitLeft)} unassigned`}</span></div>
        </div>}
        {err && <p className="error">{err}</p>}
      </form>
  );

  if (!accounts.length) return <><h1>Transactions</h1><p>Add an account first (Accounts tab).</p></>;

  return (
    <>
      <div className="row between">
        <h1>Transactions</h1>
        {!adding && <button className="fab" title="Add transaction" onClick={() => { if (editing) reset(); setAdding(true); }}>+</button>}
      </div>
      {adding && !editing && entryForm}

      <div className="row filters">
        <input placeholder="Search payee / memo" value={flt.q} onChange={setF("q")} />
        <Combo value={flt.account_id} onChange={(v) => setF("account_id")({ target: { value: v } })} options={acctOpts(accounts, [{ value: "", label: "All accounts" }])} />
        <Combo value={flt.category_id} onChange={(v) => setF("category_id")({ target: { value: v } })} options={catOpts(cats, { lead: [{ value: "", label: "All categories" }] })} />
        <select value={flt.type} onChange={setF("type")}><option value="">All types</option>{["income", "expense", "transfer", "refund"].map((t) => <option key={t}>{t}</option>)}</select>
        <select value={flt.status} onChange={setF("status")}><option value="">Any status</option>{["posted", "pending", "scheduled"].map((t) => <option key={t}>{t}</option>)}</select>
        <input type="date" value={flt.start} onChange={setF("start")} title="From" />
        <input type="date" value={flt.end} onChange={setF("end")} title="To" />
        <input className="narrow" placeholder="Min $" value={flt.min} onChange={setF("min")} />
        <input className="narrow" placeholder="Max $" value={flt.max} onChange={setF("max")} />
        <label className="check"><input type="checkbox" checked={flt.uncategorized} onChange={setF("uncategorized")} />Uncategorized</label>
        <a href={`/api/export/transactions?${qs(params)}`}>Export CSV</a>
        <a href={`/api/export/transactions?${qs({ ...params, format: "json" })}`}>JSON</a>
      </div>

      <table className="txns">
        <thead><tr><th>Date</th><th>Account</th><th>Payee</th><th>Category</th><th>Status</th><th className="num">Amount</th><th /></tr></thead>
        <tbody>{data?.items.map((t) => editing === t.id ? (
          <tr key={t.id} className="editrow"><td colSpan={7}>{entryForm}</td></tr>
        ) : (
          <tr key={t.id} className={t.status} onDoubleClick={(e) => { if (!(e.target as HTMLElement).closest("select")) edit(t); }}>
            <td>{t.date}</td><td>{acctName(t.account_id)}</td>
            <td>{t.payee}{t.memo && <div className="muted small">{t.memo}</div>}{t.tags.map((x) => <span key={x.id} className="tag">{x.name}</span>)}</td>
            <td>{t.type === "transfer" ? <span className="muted">Transfer</span>
              : t.splits.length === 1
                ? <Combo className={"inline-cat" + (t.splits[0].category_id ? "" : " uncat")} value={String(t.splits[0].category_id ?? "")}
                    onChange={(v) => setCat.mutate({ t, category_id: v ? +v : null })} aria-label="Category"
                    options={catOpts(cats, { kind: t.amount_cents > 0 && t.type !== "refund" ? "income" : "expense", keep: t.splits[0].category_id, lead: UNC })} />
                : t.splits.map((s) => <div key={s.id} className="click" onClick={() => edit(t)} title="Edit splits">{catName(s.category_id)}<span className="muted"> {fmt(s.amount_cents)}</span></div>)}
              {t.type === "refund" && <span className="tag">refund</span>}</td>
            <td>{t.status !== "posted" && <span className={"pill " + t.status}>{t.status}</span>}{t.source === "simplefin" && <span className="muted small" title="From your bank"> 🏦</span>}</td>
            <td className={"num " + (t.amount_cents < 0 ? "neg" : "pos")}>{fmt(t.amount_cents)}</td>
            <td className="actions">
              {t.type !== "transfer" && <button className="ghost" onClick={() => edit(t)}>Edit</button>}
              <button className="ghost" onClick={() => confirm(t.type === "transfer" ? "Delete both sides of this transfer?" : "Delete this transaction?") && del.mutate(t)}>Delete</button>
            </td>
          </tr>))}</tbody>
      </table>
      {data && <div className="row pager">
        <span className="muted">{data.total} transactions</span>
        <button className="ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>‹ Prev</button>
        <button className="ghost" disabled={(page + 1) * PAGE >= data.total} onClick={() => setPage(page + 1)}>Next ›</button>
      </div>}
    </>
  );
}
