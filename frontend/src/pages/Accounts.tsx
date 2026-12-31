import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Auth, fmt, toCents, type Account } from "../api";

const blank = { name: "", type: "checking", role: "spendable", institution: "", owner: "", opening: "0", buffer: "0", close: "", due: "", payFrom: "" };

export default function Accounts() {
  const qc = useQueryClient();
  const { data: auth } = useQuery({ queryKey: ["auth"], queryFn: () => api.get<Auth>("/api/auth/status") });
  const ppl = auth?.people ?? { p1: "Husband", p2: "Wife" };
  const mine = (a: Account) => !a.owner || a.owner === auth?.who;   // other person's accounts are view-only
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts", "all"], queryFn: () => api.get<Account[]>("/api/accounts?include_archived=true") });
  const [f, setF] = useState(blank);
  const [editing, setEditing] = useState<number | null>(null);
  const [err, setErr] = useState("");
  const set = (k: keyof typeof blank) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  const body = (archived = false) => ({
    name: f.name, type: f.type, role: f.role, institution: f.institution || null, owner: f.owner || null,
    opening_balance_cents: toCents(f.opening) || 0, min_buffer_cents: toCents(f.buffer) || 0,
    statement_close_day: f.close ? +f.close : null, payment_due_day: f.due ? +f.due : null, pay_from_account_id: f.payFrom ? +f.payFrom : null, is_archived: archived,
  });
  const done = () => { qc.invalidateQueries(); setF(blank); setEditing(null); setErr(""); };
  const save = useMutation({
    mutationFn: () => editing ? api.put(`/api/accounts/${editing}`, body()) : api.post("/api/accounts", body()),
    onSuccess: done, onError: (e: Error) => setErr(e.message),
  });
  const archive = useMutation({
    mutationFn: (a: Account) => api.put(`/api/accounts/${a.id}`, { ...a, is_archived: !a.is_archived }),
    onSuccess: () => qc.invalidateQueries(),
  });
  const edit = (a: Account) => {
    setEditing(a.id);
    setF({ name: a.name, type: a.type, role: a.role, institution: a.institution ?? "", owner: a.owner ?? "",
      opening: (a.opening_balance_cents / 100).toFixed(2), buffer: (a.min_buffer_cents / 100).toFixed(2),
      close: a.statement_close_day?.toString() ?? "", due: a.payment_due_day?.toString() ?? "", payFrom: a.pay_from_account_id?.toString() ?? "" });
  };

  return (
    <>
      <h1>Accounts</h1>
      <form className="row" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        <label>Name<input value={f.name} onChange={set("name")} required /></label>
        <label>Type<select value={f.type} onChange={(e) => setF({ ...f, type: e.target.value, role: e.target.value === "credit" || e.target.value === "loan" ? "none" : e.target.value === "savings" ? "reserve" : "spendable" })}>
          {["checking", "savings", "credit", "cash", "loan", "investment"].map((t) => <option key={t}>{t}</option>)}</select></label>
        <label title="spendable: counts toward safe-to-spend. reserve: can cover shortfalls.">Role<select value={f.role} onChange={set("role")}>
          {["spendable", "reserve", "none"].map((t) => <option key={t}>{t}</option>)}</select></label>
        <label>Institution<input value={f.institution} onChange={set("institution")} /></label>
        <label title="On someone else's account, the other person only sees date, amount, category and balance.">Belongs to<select value={f.owner} onChange={set("owner")}>
          <option value="">Shared (both see everything)</option>{(["p1", "p2"] as const).map((k) => <option key={k} value={k}>{ppl[k]} (private)</option>)}</select></label>
        <label title="Credit cards / loans: enter what you owe as a negative number">Opening balance<input value={f.opening} onChange={set("opening")} inputMode="decimal" /></label>
        <label>Min buffer<input value={f.buffer} onChange={set("buffer")} inputMode="decimal" /></label>
        {f.type === "credit" && <>
          <label>Statement closes (day)<input value={f.close} onChange={set("close")} type="number" min={1} max={31} /></label>
          <label>Payment due (day)<input value={f.due} onChange={set("due")} type="number" min={1} max={31} /></label>
          <label>Pay from<select value={f.payFrom} onChange={set("payFrom")}><option value="">—</option>
            {accounts.filter((a) => a.type !== "credit" && a.id !== editing).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
        </>}
        <button type="submit">{editing ? "Save" : "Add account"}</button>
        {editing && <button type="button" className="ghost" onClick={done}>Cancel</button>}
      </form>
      {err && <p className="error">{err}</p>}
      <table>
        <thead><tr><th>Name</th><th>Type</th><th>Role</th><th>Owner</th><th className="num">Buffer</th><th className="num">Balance</th><th /></tr></thead>
        <tbody>{accounts.map((a) => (
          <tr key={a.id} className={a.is_archived ? "archived" : ""}>
            <td>{a.name}{a.institution && <span className="muted"> · {a.institution}</span>}</td>
            <td>{a.type}{a.type === "credit" && a.payment_due_day ? <span className="muted"> · due {a.payment_due_day}</span> : null}</td>
            <td>{a.role}</td>
            <td className="muted">{a.owner ? ppl[a.owner] : "Shared"}</td>
            <td className="num">{fmt(a.min_buffer_cents)}</td>
            <td className={"num " + (a.balance_cents < 0 ? "neg" : "")}>{fmt(a.balance_cents)}</td>
            <td className="actions">
              <button className="ghost" disabled={!mine(a)} title={mine(a) ? "" : "Private to the other person"} onClick={() => edit(a)}>Edit</button>
              <button className="ghost" disabled={!mine(a)} onClick={() => archive.mutate(a)}>{a.is_archived ? "Unarchive" : "Archive"}</button>
            </td>
          </tr>))}</tbody>
      </table>
    </>
  );
}
