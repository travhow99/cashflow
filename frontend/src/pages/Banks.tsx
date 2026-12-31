import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ago, api, fmt, type Account, type Connection, type RemoteAccount, type SyncRun, type Txn } from "../api";

const runSummary = (r: SyncRun) => r.status === "error" ? r.message ?? "failed" :
  [r.added && `${r.added} new`, r.updated && `${r.updated} updated`, r.matched && `${r.matched} matched to yours`,
   r.removed && `${r.removed} dropped pending`, r.flagged && `${r.flagged} to review`].filter(Boolean).join(", ") || "no changes";

function Connect({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState("");
  const [days, setDays] = useState("365");
  const [err, setErr] = useState("");
  const go = useMutation({
    mutationFn: () => api.post("/api/simplefin", { setup_token: token.trim(), history_days: +days }),
    onSuccess: () => { setToken(""); setErr(""); onDone(); },
    onError: (e: Error) => setErr(e.message),
  });
  return (
    <form className="entry" onSubmit={(e) => { e.preventDefault(); go.mutate(); }}>
      <p className="small muted" style={{ marginTop: 0 }}>
        1. In <a href="https://beta-bridge.simplefin.org" target="_blank" rel="noreferrer">SimpleFIN Bridge</a>, connect your banks.
        2. Click <em>New connection</em> → copy the <strong>setup token</strong>. 3. Paste it here. The token works once; the app stores the resulting access encrypted.
      </p>
      <div className="row">
        <label className="grow">Setup token<input value={token} onChange={(e) => setToken(e.target.value)} placeholder="aHR0cHM6Ly9iZXRhLWJyaWRnZS5zaW1wbGVmaW4ub3JnL3Npb…" required /></label>
        <label title="How far back the first sync reaches (as far as your bank allows)">History<select value={days} onChange={(e) => setDays(e.target.value)}>
          <option value="90">90 days</option><option value="365">1 year</option><option value="730">2 years</option></select></label>
        <button type="submit" disabled={go.isPending}>{go.isPending ? "Connecting…" : "Connect"}</button>
      </div>
      {err && <p className="error">{err}</p>}
    </form>
  );
}

function RemoteRow({ ra, accounts, linkedIds }: { ra: RemoteAccount; accounts: Account[]; linkedIds: Set<number> }) {
  const qc = useQueryClient();
  const [err, setErr] = useState("");
  const link = useMutation({
    mutationFn: (body: object) => api.post(`/api/simplefin/accounts/${ra.id}`, body),
    onSuccess: () => { setErr(""); qc.invalidateQueries(); }, onError: (e: Error) => setErr(e.message),
  });
  const linked = accounts.find((a) => a.id === ra.account_id);
  const onPick = (v: string) => {
    if (v === "create") link.mutate({ action: "create" });
    else if (v === "ignore") link.mutate({ action: "ignore" });
    else if (v === "unlink") link.mutate({ action: "unlink" });
    else if (v) link.mutate({ action: "link", account_id: +v });
  };
  return (
    <tr className={ra.ignored ? "archived" : ""}>
      <td>{ra.name}<div className="muted small">{ra.org_name}</div></td>
      <td className="num">{ra.balance_cents != null ? fmt(ra.balance_cents) : "—"}</td>
      <td>
        <select value={ra.account_id ? String(ra.account_id) : ra.ignored ? "ignore" : ""} onChange={(e) => onPick(e.target.value)} disabled={link.isPending}>
          {!ra.account_id && !ra.ignored && <option value="">Choose…</option>}
          <option value="create">➕ Create new {ra.suggested_type} account</option>
          {accounts.filter((a) => a.id === ra.account_id || !linkedIds.has(a.id)).map((a) => <option key={a.id} value={a.id}>→ {a.name}</option>)}
          <option value="ignore">Don't import</option>
          {(ra.account_id || ra.ignored) && <option value="unlink">Unlink</option>}
        </select>
        {err && <div className="error small">{err}</div>}
      </td>
      <td className="muted small">{linked ? (ra.synced_through ? `synced through ${ra.synced_through}` : "will import on next sync") : ""}</td>
    </tr>
  );
}

function ConnectionCard({ c, accounts }: { c: Connection; accounts: Account[] }) {
  const qc = useQueryClient();
  const sync = useMutation({ mutationFn: () => api.post<SyncRun>(`/api/simplefin/${c.id}/sync`, {}), onSettled: () => qc.invalidateQueries() });
  const patch = useMutation({ mutationFn: (b: object) => api.patch(`/api/simplefin/${c.id}`, b), onSuccess: () => qc.invalidateQueries({ queryKey: ["simplefin"] }) });
  const del = useMutation({ mutationFn: () => api.del(`/api/simplefin/${c.id}`), onSuccess: () => qc.invalidateQueries() });
  const linkedIds = new Set(c.accounts.map((a) => a.account_id).filter((x): x is number => !!x));
  const unchosen = c.accounts.filter((a) => !a.account_id && !a.ignored).length;
  const last = c.runs[0];
  return (
    <section className="entry">
      <div className="row between">
        <div><strong>{c.label}</strong>{" "}
          <span className={"pill " + (c.last_status === "error" ? "bad" : c.last_status === "warn" ? "pending" : "ok")}>
            {c.last_status === "error" ? "error" : c.last_sync_at ? `synced ${ago(c.last_sync_at)}` : "not synced yet"}</span></div>
        <div className="row">
          <label className="check">Auto-sync<select value={c.sync_every_hours} onChange={(e) => patch.mutate({ sync_every_hours: +e.target.value })}>
            <option value={0}>Off</option><option value={1}>hourly</option><option value={4}>every 4 h</option><option value={12}>every 12 h</option><option value={24}>daily</option></select></label>
          <button onClick={() => sync.mutate()} disabled={sync.isPending || unchosen === c.accounts.length}>{sync.isPending ? "Syncing…" : "Sync now"}</button>
          <button className="ghost" onClick={() => confirm("Disconnect? Imported accounts and transactions stay; syncing stops and the stored access is deleted.") && del.mutate()}>Disconnect</button>
        </div>
      </div>
      {c.last_status === "error" && <div className="banner danger">⛔ {c.last_message}</div>}
      {c.last_status === "warn" && c.last_message && <div className="banner warn">⚠️ {c.last_message}</div>}
      {unchosen > 0 && <p className="small">Choose what each bank account feeds. {sync.isPending ? "" : "First sync can take a minute (it reads history in 45-day pieces)."}</p>}
      <table>
        <thead><tr><th>Bank account</th><th className="num">Bank balance</th><th>Imports into</th><th /></tr></thead>
        <tbody>{c.accounts.map((ra) => <RemoteRow key={ra.id} ra={ra} accounts={accounts} linkedIds={linkedIds} />)}</tbody>
      </table>
      {last && <details className="small" style={{ marginTop: 8 }}>
        <summary className="muted">Last sync {ago(last.finished_at ?? last.started_at)}: {runSummary(last)}</summary>
        {c.runs.map((r) => <div key={r.id} className="muted">{new Date(r.started_at).toLocaleString()} · {r.status} · {runSummary(r)}</div>)}
      </details>}
    </section>
  );
}

function Review({ accounts }: { accounts: Account[] }) {
  const qc = useQueryClient();
  const { data: items = [] } = useQuery({ queryKey: ["review"], queryFn: () => api.get<Txn[]>("/api/review") });
  const { data: all } = useQuery({ queryKey: ["review-others", items.map((i) => i.review_of_id).join()], enabled: items.length > 0,
    queryFn: () => Promise.all(items.map((i) => api.get<Txn>(`/api/transactions/${i.review_of_id}`).catch(() => null))) });
  const resolve = useMutation({ mutationFn: ([id, action]: [number, string]) => api.post(`/api/review/${id}`, { action }), onSuccess: () => qc.invalidateQueries() });
  if (!items.length) return null;
  const an = (id: number) => accounts.find((a) => a.id === id)?.name;
  return (
    <section>
      <h2>Possible duplicates ({items.length})</h2>
      <p className="muted small">The bank sent these, and you already have a similar entry. Same thing? Merge keeps the bank's copy with your category and notes.</p>
      <table><tbody>{items.map((t, i) => { const o = all?.[i]; return (
        <tr key={t.id}>
          <td><div>🏦 {t.date} · {t.payee}</div>{o && <div className="muted">✍️ {o.date} · {o.payee}</div>}</td>
          <td className="muted">{an(t.account_id)}</td>
          <td className={"num " + (t.amount_cents < 0 ? "neg" : "pos")}>{fmt(t.amount_cents)}</td>
          <td className="actions"><button onClick={() => resolve.mutate([t.id, "merge"])}>Same — merge</button>
            <button className="ghost" onClick={() => resolve.mutate([t.id, "keep"])}>Different — keep both</button></td>
        </tr>); })}</tbody></table>
    </section>
  );
}

export default function Banks() {
  const qc = useQueryClient();
  const { data: conns = [] } = useQuery({ queryKey: ["simplefin"], queryFn: () => api.get<Connection[]>("/api/simplefin") });
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/api/accounts") });
  const [adding, setAdding] = useState(false);
  return (
    <>
      <div className="row between"><h1>Linked banks</h1>
        {conns.length > 0 && !adding && <button className="ghost" onClick={() => setAdding(true)}>+ Add connection</button>}</div>
      {(conns.length === 0 || adding) && <Connect onDone={() => { setAdding(false); qc.invalidateQueries(); }} />}
      <Review accounts={accounts} />
      {conns.map((c) => <ConnectionCard key={c.id} c={c} accounts={accounts} />)}
      <p className="muted small">Balances come from your bank. Pending charges count against your balance until they post; ones the bank drops disappear automatically.</p>
    </>
  );
}
