import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, toCents, type Account, type Category, type Rule, type Txn } from "../api";
import Combo, { acctOpts, catOpts } from "../Combo";

const blank = { pattern: "", match_type: "contains", direction: "any", account_id: "", min: "", max: "",
  category_id: "", set_type: "", rename_payee: "", add_tag: "", priority: "100", active: true };
type Form = typeof blank;
type SplitRow = { category_id: string; percent: string };
type SplitRule = Rule & { splits?: { category_id: number; percent: number }[] | null };
const blankSplits: SplitRow[] = [{ category_id: "", percent: "70" }, { category_id: "", percent: "30" }];

const toBody = (f: Form, split: SplitRow[] | null = null) => ({
  splits: split ? split.map((x) => ({ category_id: +x.category_id, percent: +x.percent })) : null,
  pattern: f.pattern, match_type: f.match_type, direction: f.direction, account_id: f.account_id ? +f.account_id : null,
  min_cents: f.min ? toCents(f.min) : null, max_cents: f.max ? toCents(f.max) : null,
  category_id: f.category_id ? +f.category_id : null, set_type: f.set_type || null,
  rename_payee: f.rename_payee || null, add_tag: f.add_tag || null, priority: +f.priority || 100, active: f.active,
});

export default function Rules() {
  const qc = useQueryClient();
  const { data: rules = [] } = useQuery({ queryKey: ["rules"], queryFn: () => api.get<Rule[]>("/api/rules") });
  const { data: cats = [] } = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/api/categories") });
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/api/accounts") });
  const [f, setF] = useState<Form>(blank);
  const [editing, setEditing] = useState<number | null>(null);
  const [splitMode, setSplitMode] = useState(false);
  const [rows, setRows] = useState<SplitRow[]>(blankSplits);
  const total = rows.reduce((a, x) => a + (parseInt(x.percent) || 0), 0);
  const splitOk = !splitMode || (rows.length >= 2 && total === 100 && rows.every((x) => x.category_id && +x.percent > 0));
  const body = () => toBody(f, splitMode ? rows : null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [preview, setPreview] = useState<{ matching: number; would_change: number; sample: Txn[] } | null>(null);
  const set = (k: keyof Form) => (e: { target: { value: string; checked?: boolean; type?: string } }) =>
    setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const catName = (id: number | null) => cats.find((c) => c.id === id)?.name;
  const hasAction = !!(f.category_id || splitMode || f.set_type || f.rename_payee || f.add_tag);

  // live preview, debounced
  useEffect(() => {
    if (!f.pattern.trim() || !hasAction) { setPreview(null); return; }
    const h = setTimeout(() => api.post<typeof preview>("/api/rules/preview", body()).then((p) => { setPreview(p); setErr(""); })
      .catch((e: Error) => { setPreview(null); setErr(e.message); }), 300);
    return () => clearTimeout(h);
  }, [JSON.stringify(f), splitMode, JSON.stringify(rows)]);

  const reset = () => { setSplitMode(false); setRows(blankSplits); setF(blank); setEditing(null); setErr(""); setPreview(null); };
  const save = useMutation({
    mutationFn: (apply: boolean) => editing ? api.put(`/api/rules/${editing}`, body()).then(() => apply && api.post("/api/rules/apply", {}))
      : api.post(`/api/rules${apply ? "?apply=true" : ""}`, body()),
    onSuccess: () => { qc.invalidateQueries(); reset(); },
    onError: (e: Error) => setErr(e.message),
  });
  const applyAll = useMutation({
    mutationFn: () => api.post<{ changed: number }>("/api/rules/apply", {}),
    onSuccess: (r) => { qc.invalidateQueries(); setMsg(`Categorized ${r.changed} transaction${r.changed === 1 ? "" : "s"}.`); },
  });
  const toggle = useMutation({ mutationFn: (r: Rule) => api.put(`/api/rules/${r.id}`, { ...r, active: !r.active }), onSuccess: () => qc.invalidateQueries({ queryKey: ["rules"] }) });
  const del = useMutation({ mutationFn: (id: number) => api.del(`/api/rules/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: ["rules"] }) });
  const edit = (r: SplitRule) => {
    setEditing(r.id);
    setSplitMode(!!r.splits);
    setRows(r.splits ? r.splits.map((x) => ({ category_id: String(x.category_id), percent: String(x.percent) })) : blankSplits);
    setF({ pattern: r.pattern, match_type: r.match_type, direction: r.direction, account_id: r.account_id?.toString() ?? "",
      min: r.min_cents != null ? (r.min_cents / 100).toFixed(2) : "", max: r.max_cents != null ? (r.max_cents / 100).toFixed(2) : "",
      category_id: r.category_id?.toString() ?? "", set_type: r.set_type ?? "", rename_payee: r.rename_payee ?? "",
      add_tag: r.add_tag ?? "", priority: String(r.priority), active: r.active });
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
  const describe = (r: Rule) => [
    r.match_type === "regex" ? `payee matches /${r.pattern}/` : r.match_type === "exact" ? `payee is “${r.pattern}”` : `payee contains “${r.pattern}”`,
    r.direction !== "any" && (r.direction === "in" ? "money in" : "money out"),
    r.account_id && `in ${accounts.find((a) => a.id === r.account_id)?.name}`,
    r.min_cents != null && `≥ ${fmt(r.min_cents)}`, r.max_cents != null && `≤ ${fmt(r.max_cents)}`,
  ].filter(Boolean).join(", ");
  const actions = (r: SplitRule) => [
    r.splits ? `→ ${r.splits.map((x) => `${catName(x.category_id)} ${x.percent}%`).join(" / ")}` : r.category_id && `→ ${catName(r.category_id)}`, r.set_type && `type: ${r.set_type}`,
    r.rename_payee && `rename “${r.rename_payee}”`, r.add_tag && `tag ${r.add_tag}`,
  ].filter(Boolean).join(" · ");

  return (
    <>
      <div className="row between"><h1>Rules</h1>
        <div className="row">{msg && <span className="muted">{msg}</span>}
          <button className="ghost" onClick={() => applyAll.mutate()}>Run rules on uncategorized</button></div></div>
      <p className="muted">Rules fill in the category for new and imported transactions. They never change a category you picked. First matching rule (lowest priority number) wins.</p>
      <form className="entry" onSubmit={(e) => { e.preventDefault(); save.mutate(false); }}>
        <div className="row">
          <label>When payee<select value={f.match_type} onChange={set("match_type")}><option value="contains">contains</option><option value="exact">is exactly</option><option value="regex">matches regex</option></select></label>
          <label className="grow">Text<input value={f.pattern} onChange={set("pattern")} required autoFocus placeholder="TRADER JOE" /></label>
          <label>Direction<select value={f.direction} onChange={set("direction")}><option value="any">Any</option><option value="out">Money out</option><option value="in">Money in</option></select></label>
          <label>Account<Combo value={f.account_id} onChange={(v) => set("account_id")({ target: { value: v } })} options={acctOpts(accounts, [{ value: "", label: "Any" }])} /></label>
          <label>Min $<input className="narrow" value={f.min} onChange={set("min")} inputMode="decimal" /></label>
          <label>Max $<input className="narrow" value={f.max} onChange={set("max")} inputMode="decimal" /></label>
        </div>
        <div className="row">
          {!splitMode && <label>Set category<Combo value={f.category_id} onChange={(v) => set("category_id")({ target: { value: v } })} options={catOpts(cats, { lead: [{ value: "", label: "—" }] })} /></label>}
          <label className="row" title="Auto-split matching transactions across categories by percent"><input type="checkbox" checked={splitMode} onChange={(e) => setSplitMode(e.target.checked)} />Split by percent</label>
          <label title="Use Transfer for credit card payments and moves between your accounts">Set type<select value={f.set_type} onChange={set("set_type")}><option value="">—</option>
            {["expense", "income", "transfer", "refund"].map((t) => <option key={t}>{t}</option>)}</select></label>
          <label>Rename payee to<input value={f.rename_payee} onChange={set("rename_payee")} /></label>
          <label>Add tag<input value={f.add_tag} onChange={set("add_tag")} /></label>
          <label>Priority<input className="narrow" type="number" value={f.priority} onChange={set("priority")} /></label>
          <button type="submit" disabled={!hasAction || !splitOk}>{editing ? "Save" : "Add rule"}</button>
          {preview && preview.would_change > 0 && <button type="button" disabled={!hasAction} onClick={() => save.mutate(true)}>
            {editing ? "Save" : "Add"} & apply to {preview.would_change}</button>}
          {editing && <button type="button" className="ghost" onClick={reset}>Cancel</button>}
        </div>
        {splitMode && <div>
          {rows.map((x, i) => <div className="row" key={i}>
            <label>Category<Combo value={x.category_id} onChange={(v) => setRows(rows.map((y, j) => j === i ? { ...y, category_id: v } : y))} options={catOpts(cats, { lead: [{ value: "", label: "—" }] })} /></label>
            <label>%<input className="narrow" inputMode="numeric" value={x.percent} onChange={(e) => setRows(rows.map((y, j) => j === i ? { ...y, percent: e.target.value.replace(/\D/g, "") } : y))} /></label>
            {rows.length > 2 && <button type="button" className="ghost" onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove</button>}
          </div>)}
          <div className="row">{rows.length < 5 && <button type="button" className="ghost" onClick={() => setRows([...rows, { category_id: "", percent: "0" }])}>Add row</button>}
            <span className={total === 100 ? "muted small" : "error small"}>Total {total}% {total === 100 ? "" : "(must equal 100)"}</span></div>
        </div>}
        {err && <p className="error">{err}</p>}
        {!hasAction && f.pattern && <p className="muted small">Pick at least one action (category, type, rename or tag).</p>}
        {preview && <div className="preview">
          <div className="small muted">Matches {preview.matching} existing transaction{preview.matching === 1 ? "" : "s"}; would categorize {preview.would_change} uncategorized.</div>
          {preview.sample.slice(0, 6).map((t) => <div key={t.id} className="small">{t.date} · {t.payee} · <span className={t.amount_cents < 0 ? "neg" : "pos"}>{fmt(t.amount_cents)}</span>
            {t.splits[0]?.category_id ? <span className="muted"> · now {catName(t.splits[0].category_id)}</span> : <span className="tag">uncategorized</span>}</div>)}
        </div>}
      </form>
      {rules.length ? <table>
        <thead><tr><th className="num">#</th><th>If</th><th>Then</th><th className="num">Used</th><th>On</th><th /></tr></thead>
        <tbody>{rules.map((r) => (
          <tr key={r.id} className={r.active ? "" : "archived"}>
            <td className="num muted">{r.priority}</td><td>{describe(r)}</td><td>{actions(r)}</td><td className="num">{r.hits}</td>
            <td><input type="checkbox" checked={r.active} onChange={() => toggle.mutate(r)} /></td>
            <td className="actions"><button className="ghost" onClick={() => edit(r)}>Edit</button>
              <button className="ghost" onClick={() => confirm("Delete this rule?") && del.mutate(r.id)}>Delete</button></td>
          </tr>))}</tbody>
      </table> : <p className="muted">No rules yet. Tip: tick “Always” when categorizing a transaction to create one.</p>}
    </>
  );
}
