import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, shortDate, type Account, type ImportMapping, type ImportPreview } from "../api";

const DATE_FORMATS: [string, string][] = [["", "Auto"], ["%m/%d/%Y", "12/31/2026"], ["%m/%d/%y", "12/31/26"], ["%d/%m/%Y", "31/12/2026"],
  ["%Y-%m-%d", "2026-12-31"], ["%Y/%m/%d", "2026/12/31"], ["%m-%d-%Y", "12-31-2026"], ["%d.%m.%Y", "31.12.2026"], ["%Y%m%d", "20261231"]];
const OUTCOME_CLASS: Record<string, string> = { new: "pos", "already imported": "muted", "matches your entry": "", "possible duplicate": "warnc" };

export default function Import() {
  const qc = useQueryClient();
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/api/accounts") });
  const [file, setFile] = useState<{ name: string; content: string } | null>(null);
  const [accountId, setAccountId] = useState<string>("");
  const [mapping, setMapping] = useState<ImportMapping | null>(null);
  const [pv, setPv] = useState<ImportPreview | null>(null);
  const [err, setErr] = useState("");
  const [profileName, setProfileName] = useState("");
  const [setBalance, setSetBalance] = useState(true);
  const [result, setResult] = useState<string>("");
  const [showAll, setShowAll] = useState(false);
  const [drag, setDrag] = useState(false);
  const [profile, setProfile] = useState<{ id: number; name: string } | null>(null);
  const [choices, setChoices] = useState<Record<string, { account_id?: number | null; type?: string; skip?: boolean }>>({});
  const [useCats, setUseCats] = useState(true);
  const input = useRef<HTMLInputElement>(null);
  const TYPES = ["checking", "savings", "credit", "cash", "loan", "investment"];

  const load = async (f: File) => {
    setResult(""); setErr(""); setPv(null); setMapping(null); setProfileName(""); setProfile(null); setChoices({}); setUseCats(true);
    setFile({ name: f.name, content: await f.text() });
  };

  // re-run preview whenever file / account / mapping changes
  useEffect(() => {
    if (!file) return;
    let live = true;
    api.post<ImportPreview>("/api/import/preview", { content: file.content, filename: file.name,
      account_id: accountId ? +accountId : null, mapping, accounts: choices, use_categories: useCats })
      .then((p) => { if (!live) return; setPv(p); setErr("");
        if (!accountId && p.account_id) setAccountId(String(p.account_id));
        if (!mapping && p.mapping) setMapping(p.mapping);
        if (p.profile) { setProfile(p.profile); if (!profileName) setProfileName(p.profile.name); } })
      .catch((e: Error) => live && setErr(e.message));
    return () => { live = false; };
  }, [file, accountId, JSON.stringify(mapping), JSON.stringify(choices), useCats]);

  const commit = useMutation({
    mutationFn: () => api.post<Record<string, number>>("/api/import/commit", {
      content: file!.content, filename: file!.name, account_id: accountId ? +accountId : null, mapping, accounts: choices, use_categories: useCats,
      save_profile: pv?.format === "csv" ? (profileName || null) : null, set_balance: pv?.format === "ofx" && setBalance }),
    onSuccess: (r: any) => {
      qc.invalidateQueries();
      setResult([`${r.added} added`, r.accounts_created?.length && `accounts created: ${r.accounts_created.join(", ")}`,
        r.categories_created?.length && `${r.categories_created.length} new categories`, r.matched && `${r.matched} matched to your entries`, r.unchanged && `${r.unchanged} already there`,
        r.flagged && `${r.flagged} possible duplicates to review (Banks tab)`, r.skipped_errors && `${r.skipped_errors} rows skipped`].filter(Boolean).join(" · "));
      setFile(null); setPv(null); setMapping(null);
    },
    onError: (e: Error) => setErr(e.message),
  });

  const setM = (k: keyof ImportMapping, v: string | boolean | number) => mapping && setMapping({ ...mapping, [k]: v === "" ? null : v });
  const col = (k: keyof ImportMapping, label: string, optional = true) => (
    <label>{label}<select value={(mapping?.[k] as string) ?? ""} onChange={(e) => setM(k, e.target.value)}>
      <option value="">{optional ? "—" : "Choose…"}</option>{pv?.columns.map((c) => <option key={c}>{c}</option>)}</select></label>);
  const newCount = pv?.counts["new"] ?? 0;
  const importable = pv ? pv.rows.filter((r) => !r.error).length : 0;
  const shown = pv ? (showAll ? pv.rows : pv.rows.slice(0, 50)) : [];

  return (
    <>
      <h1>Import</h1>
      {result && <div className="banner info">✅ Imported: {result}. <a href="#Transactions">See transactions</a></div>}
      <div className={"drop" + (drag ? " over" : "")} onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files[0]; if (f) load(f); }}>
        <input ref={input} type="file" accept=".csv,.txt,.ofx,.qfx,.qbo" hidden onChange={(e) => e.target.files?.[0] && load(e.target.files[0])} />
        {file ? <><strong>{file.name}</strong> <span className="muted">· click to choose another</span></>
          : <><strong>Drop a CSV, OFX or QFX file</strong><div className="muted small">or click to choose · download it from your bank's website (“Export” / “Download transactions”)</div></>}
      </div>
      {err && <p className="error">{err}</p>}

      {pv && <>
        <div className="entry">
          {!pv.multi_account && <div className="row">
            <label>Import into<select value={accountId} onChange={(e) => setAccountId(e.target.value)}>
              <option value="">Choose account…</option>{accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
            <span className="muted small">{pv.format.toUpperCase()}{profile && <> · using saved setup “{profile.name}”</>}
              {pv.account_hint && <> · file account ending {pv.account_hint}</>}
              {pv.date_range && <> · {shortDate(pv.date_range[0])} – {shortDate(pv.date_range[1])}</>}</span>
          </div>}
          {pv.multi_account && <>
            <h2 style={{ marginTop: 0 }}>{pv.accounts.length} accounts in this file</h2>
            <table><thead><tr><th>In the file</th><th className="num">Rows</th><th>Dates</th><th>Import into</th><th>Type (new)</th></tr></thead>
              <tbody>{pv.accounts.map((a) => { const ch = choices[a.name] ?? {}; const set = (v: object) => setChoices({ ...choices, [a.name]: { ...ch, ...v } });
                const sel = a.skip ? "skip" : a.account_id ? String(a.account_id) : "new"; return (
                <tr key={a.name} className={a.skip ? "archived" : ""}>
                  <td><strong>{a.name}</strong></td><td className="num">{a.rows}</td>
                  <td className="small muted">{shortDate(a.date_range[0])} – {shortDate(a.date_range[1])}</td>
                  <td><select value={sel} onChange={(e) => { const v = e.target.value;
                      set(v === "skip" ? { skip: true, account_id: null } : v === "new" ? { skip: false, account_id: null } : { skip: false, account_id: +v }); }}>
                    <option value="new">+ Create “{a.name}”</option>
                    {accounts.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                    <option value="skip">Don't import</option></select></td>
                  <td>{sel === "new" ? <select value={a.type} onChange={(e) => set({ type: e.target.value })}>{TYPES.map((x) => <option key={x}>{x}</option>)}</select> : null}</td>
                </tr>); })}</tbody></table>
            <p className="muted small">New accounts start at a $0 opening balance. After importing, set each one's real current balance with “Update value” on the Net worth tab.</p>
          </>}
          {pv.categories.in_file > 0 && <div className="row">
            <label className="check"><input type="checkbox" checked={useCats} onChange={(e) => setUseCats(e.target.checked)} />
              Keep the file's categories ({pv.categories.in_file}{pv.categories.new.length ? `, ${pv.categories.new.length} new will be created` : ", all already exist"})</label>
            {pv.categories.transfers > 0 && useCats && <span className="muted small">{pv.categories.transfers} transfers / card payments will be marked as transfers (not spending)</span>}
          </div>}
          {useCats && pv.categories.new.length > 0 && <p className="muted small">New: {pv.categories.new.join(", ")}. You can rename or merge them later in Categories.</p>}
          {pv.format === "csv" && mapping && <>
            <div className="row">
              {col("date", "Date", false)}
              <label>Date format<select value={mapping.date_format ?? ""} onChange={(e) => setM("date_format", e.target.value)}>
                {DATE_FORMATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
              {col("payee", "Description / payee")}
              {!mapping.debit && !mapping.credit ? col("amount", "Amount") : null}
              {!mapping.amount ? <>{col("debit", "Money out column")}{col("credit", "Money in column")}</> : null}
              {col("memo", "Memo")}
              {col("account", "Account column")}
              {col("category", "Category column")}
              <label>Skip top lines<input className="narrow" type="number" min={0} value={mapping.skip_rows} onChange={(e) => setM("skip_rows", +e.target.value)} /></label>
              <label className="check"><input type="checkbox" checked={mapping.flip_sign} onChange={(e) => setM("flip_sign", e.target.checked)} />Flip +/−</label>
            </div>
            {mapping.amount && <p className="small muted">One amount column. <a href="#" onClick={(e) => { e.preventDefault(); setMapping({ ...mapping, amount: null }); }}>Use separate money in / out columns instead</a></p>}
            {!mapping.amount && <p className="small muted"><a href="#" onClick={(e) => { e.preventDefault(); setMapping({ ...mapping, debit: null, credit: null, amount: pv.columns[0] }); }}>Use a single amount column instead</a></p>}
            <details className="small"><summary className="muted">Raw file rows</summary>
              <table><thead><tr>{pv.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                <tbody>{pv.sample.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody></table></details>
          </>}
          {pv.flip_suggested && mapping && <div className="banner warn">⚠️ Most amounts are positive, which for a credit card usually means purchases are shown as positive.
            <button className="ghost" onClick={() => setM("flip_sign", true)}>Flip signs</button></div>}
        </div>

        <div className="row chips">
          {Object.entries(pv.counts).map(([k, n]) => <span key={k} className={"tag " + (k === "error" ? "neg" : OUTCOME_CLASS[k] ?? "")}>{n} {k === "unchecked" ? "rows (pick an account to check duplicates)" : k}</span>)}
        </div>
        <table className="txns">
          <thead><tr><th>Date</th><th>Description</th>{pv.multi_account && <th>Account</th>}{mapping?.category && <th>Category</th>}<th className="num">Amount</th><th>Status</th></tr></thead>
          <tbody>{shown.map((r) => (
            <tr key={r.line} className={r.outcome === "already imported" ? "archived" : ""}>
              <td>{r.date ?? <span className="muted">line {r.line}</span>}</td>
              <td>{r.payee}{r.memo && <div className="muted small">{r.memo}</div>}</td>
              {pv.multi_account && <td className="small">{r.account}</td>}
              {mapping?.category && <td className="small muted">{r.category}</td>}
              <td className={"num " + ((r.amount_cents ?? 0) < 0 ? "neg" : "pos")}>{r.amount_cents != null ? fmt(r.amount_cents) : ""}</td>
              <td>{r.error ? <span className="error small">{r.error}</span> : <span className={"small " + (OUTCOME_CLASS[r.outcome ?? ""] ?? "")}>{r.outcome ?? ""}</span>}</td>
            </tr>))}</tbody>
        </table>
        {pv.rows.length > 50 && !showAll && <button className="ghost" onClick={() => setShowAll(true)}>Show all {pv.rows.length} rows</button>}

        <div className="entry row" style={{ marginTop: 12 }}>
          {pv.format === "csv" && <label className="grow">Remember this column setup as<input value={profileName} onChange={(e) => setProfileName(e.target.value)} placeholder="e.g. Chase checking export" /></label>}
          {pv.format === "ofx" && pv.balance_cents != null && <label className="check"><input type="checkbox" checked={setBalance} onChange={(e) => setSetBalance(e.target.checked)} />
            Set account balance to {fmt(pv.balance_cents)}{pv.balance_date && <> (as of {shortDate(pv.balance_date)})</>}</label>}
          <button disabled={(!accountId && !pv.multi_account) || !importable || commit.isPending} onClick={() => commit.mutate()}>
            {commit.isPending ? "Importing…" : !accountId && !pv.multi_account ? "Choose an account" : newCount ? `Import ${newCount} new` : "Import"}</button>
        </div>
        <p className="muted small">Re-importing a file, or one that overlaps an earlier export, is safe: rows already here are skipped, and entries you typed in by hand are matched instead of duplicated.</p>
      </>}
    </>
  );
}
