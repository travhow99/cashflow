import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, shortDate, type Category } from "../api";
import Markdown from "../Markdown";
import Combo, { catOpts } from "../Combo";

interface Sugg { id: number; transaction_id: number; date: string; payee: string; amount_cents: number; category_id: number; confidence: number; reason: string }
interface Settings { provider: string; model: string; redact: boolean; chat_model: string; chat_effort: string; guard_pct: number; partner_share: number; chat_context_max: number; chat_hourly_cap: number;
  available: { claude: { installed: boolean }; codex: { installed: boolean }; ollama: { installed: boolean; models: string[] } } }
interface Review { id: number; created_at: string; provider: string; narrative: string }

function SettingsCard() {
  const qc = useQueryClient();
  const { data: st } = useQuery({ queryKey: ["ai-settings"], queryFn: () => api.get<Settings>("/api/ai/settings") });
  const save = useMutation({ mutationFn: (b: Partial<Settings>) => api.put("/api/ai/settings", b), onSuccess: () => qc.invalidateQueries({ queryKey: ["ai-settings"] }) });
  const test = useMutation({ mutationFn: () => api.post<{ ok: boolean; provider: string }>("/api/ai/test", {}) });
  if (!st) return null;
  const av = st.available as Record<string, { installed: boolean }>;
  return (
    <details className="card" open={!av[st.provider]?.installed}>
      <summary><strong>AI settings</strong> <span className="muted small">· {st.provider}{st.model ? ` (${st.model})` : ""} · {st.redact ? "numbers masked" : "payees sent as-is"}</span></summary>
      <div className="row" style={{ marginTop: 10 }}>
        <label>Provider <select value={st.provider} onChange={(e) => save.mutate({ provider: e.target.value })}>
          {["claude", "codex", "ollama"].map((p) => <option key={p} value={p}>{p}{av[p]?.installed ? "" : " (not found)"}</option>)}</select></label>
        <label>Model <input defaultValue={st.model} key={st.model} placeholder={st.provider === "ollama" ? "llama3.1" : "default"}
          onBlur={(e) => e.target.value !== st.model && save.mutate({ model: e.target.value })} /></label>
        <label>Chat model <select value={st.chat_model} onChange={(e) => save.mutate({ chat_model: e.target.value })}>
          {["haiku", "sonnet", "opus"].map((x) => <option key={x} value={x}>{x}</option>)}</select></label>
        <label>Chat effort <select value={st.chat_effort} onChange={(e) => save.mutate({ chat_effort: e.target.value })}>
          {["low", "medium", "high"].map((x) => <option key={x} value={x}>{x}</option>)}</select></label>
        <label title="Chat and AI features refuse to run while your Claude 5-hour or weekly limit is at or above this. The limit is shared with your own Claude Code use.">Pause at usage<select value={st.guard_pct} onChange={(e) => save.mutate({ guard_pct: +e.target.value })}>
          {[[0, "Off"], [70, "70%"], [80, "80%"], [90, "90%"], [95, "95%"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label title="Caps how much of the 5-hour and weekly limit everyone except the Mac's owner can use: about this fraction of your pause level (1/3 of 90% = 30 points). Her usage is estimated from the cost of her own requests; until there is enough data to calibrate, she is paused when the account meter itself reaches her share.">Partner's share<select value={st.partner_share} onChange={(e) => save.mutate({ partner_share: +e.target.value })}>
          {[[100, "Same as me"], [50, "Up to 1/2"], [33, "Up to 1/3"], [25, "Up to 1/4"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label title="A chat this long must be restarted (answers get slower and use more of your limit).">Max chat length<select value={st.chat_context_max} onChange={(e) => save.mutate({ chat_context_max: +e.target.value })}>
          {[50000, 100000, 150000, 300000].map((v) => <option key={v} value={v}>{v / 1000}k tokens</option>)}</select></label>
        <label>Questions/hour<input type="number" min={1} max={500} style={{ width: 70 }} defaultValue={st.chat_hourly_cap} key={st.chat_hourly_cap}
          onBlur={(e) => +e.target.value !== st.chat_hourly_cap && +e.target.value >= 1 && save.mutate({ chat_hourly_cap: +e.target.value })} /></label>
        <label className="check"><input type="checkbox" checked={st.redact} onChange={(e) => save.mutate({ redact: e.target.checked })} /> Mask long numbers in payees</label>
        <button className="ghost" onClick={() => test.mutate()} disabled={test.isPending}>{test.isPending ? "Testing…" : "Test connection"}</button>
      </div>
      {test.isSuccess && <p className="pos small">✓ {test.data.provider} is working.</p>}
      {test.error && <p className="error small">{String(test.error.message)}</p>}
      <p className="muted small">Runs on this Mac through the {st.provider === "ollama" ? "local Ollama server" : `${st.provider} command-line tool, using the account it's signed in with`}.
        Sent: payee names, amounts, dates, your category names and monthly totals. Never sent: account names, account numbers or balances.</p>
    </details>
  );
}

function Categorize({ cats }: { cats: Category[] }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["ai-cat"], queryFn: () => api.get<{ uncategorized: number; queue: Sugg[] }>("/api/ai/categorize") });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["ai-cat"] }); qc.invalidateQueries({ queryKey: ["transactions"] }); qc.invalidateQueries({ queryKey: ["budget"] }); };
  const run = useMutation({ mutationFn: () => api.post<{ payees: number; suggested: number; unsure: number; remaining: number }>("/api/ai/categorize", {}), onSuccess: refresh });
  const resolve = useMutation({ mutationFn: (b: { ids: number[]; action: string; category_id?: number; make_rule?: boolean }) => api.post("/api/ai/suggestions/resolve", b), onSuccess: refresh });
  const [rule, setRule] = useState(true);
  const name = (id: number) => cats.find((c) => c.id === id)?.name ?? "?";
  // one row per payee+category, covering all its transactions
  const groups = new Map<string, Sugg[]>();
  for (const s of data?.queue ?? []) { const k = `${s.payee.toLowerCase().replace(/\d{4,}/g, "")}|${s.category_id}`; groups.set(k, [...(groups.get(k) ?? []), s]); }
  const rows = Array.from(groups.values());
  const sure = rows.filter((g) => g[0].confidence >= 0.8).flat().map((s) => s.id);
  return (
    <section>
      <div className="row between"><h2>Categorize with AI</h2>
        <div className="row">
          <span className="muted small">{data?.uncategorized ?? 0} uncategorized not yet suggested</span>
          <button onClick={() => run.mutate()} disabled={run.isPending || !data?.uncategorized}>{run.isPending ? "Asking AI… (up to a minute)" : "Suggest categories"}</button>
        </div></div>
      {run.error && <p className="error">{String(run.error.message)}</p>}
      {run.isSuccess && <p className="muted small">Looked at {run.data.payees} payees: {run.data.suggested} transactions suggested, {run.data.unsure} payees it wasn't sure about (left for you){run.data.remaining ? `, ${run.data.remaining} more payees — run again` : ""}.</p>}
      {rows.length > 0 && <>
        <div className="row between">
          <label className="check small"><input type="checkbox" checked={rule} onChange={(e) => setRule(e.target.checked)} /> Also create a rule when I accept, so this payee is categorized automatically next time</label>
          {sure.length > 0 && <button className="ghost" onClick={() => resolve.mutate({ ids: sure, action: "accept", make_rule: rule })}>Accept all {sure.length} high-confidence</button>}
        </div>
        <table><thead><tr><th>Payee</th><th className="num">Amount</th><th>Suggested</th><th>Why</th><th /></tr></thead>
          <tbody>{rows.map((g) => { const s = g[0], ids = g.map((x) => x.id); return (
            <tr key={s.id}>
              <td>{s.payee}<div className="muted small">{g.length > 1 ? `${g.length} transactions, latest ${shortDate(s.date)}` : shortDate(s.date)}</div></td>
              <td className={"num " + (s.amount_cents > 0 ? "pos" : "")}>{fmt(s.amount_cents)}</td>
              <td><strong>{name(s.category_id)}</strong> <span className={"small " + (s.confidence >= 0.8 ? "pos" : "muted")}>{Math.round(s.confidence * 100)}%</span></td>
              <td className="muted small">{s.reason}</td>
              <td className="actions">
                <button onClick={() => resolve.mutate({ ids, action: "accept", make_rule: rule })}>Accept</button>
                <Combo value="" aria-label="Pick a different category" placeholder="Change…" options={catOpts(cats)}
                  onChange={(v) => v && resolve.mutate({ ids, action: "correct", category_id: +v, make_rule: rule })} />
                <button className="ghost" title="Dismiss; leaves it uncategorized" onClick={() => resolve.mutate({ ids, action: "reject" })}>✕</button>
              </td></tr>); })}</tbody></table>
      </>}
      {!rows.length && !run.isPending && <p className="muted small">Nothing waiting for review. Rules run first on every import; AI is only for what they miss.</p>}
    </section>
  );
}

function Reviews() {
  const qc = useQueryClient();
  const { data: list } = useQuery({ queryKey: ["ai-reviews"], queryFn: () => api.get<Review[]>("/api/ai/reviews") });
  const run = useMutation({ mutationFn: () => api.post<Review>("/api/ai/reviews", {}), onSuccess: () => { setSel(0); qc.invalidateQueries({ queryKey: ["ai-reviews"] }); } });
  const del = useMutation({ mutationFn: (id: number) => api.del(`/api/ai/reviews/${id}`), onSuccess: () => { setSel(0); qc.invalidateQueries({ queryKey: ["ai-reviews"] }); } });
  const [sel, setSel] = useState(0);
  const r = list?.[sel];
  return (
    <section>
      <div className="row between"><h2>Financial review</h2>
        <div className="row">
          {list && list.length > 1 && <select value={sel} onChange={(e) => setSel(+e.target.value)}>
            {list.map((x, i) => <option key={x.id} value={i}>{new Date(x.created_at + "Z").toLocaleString()}</option>)}</select>}
          <button onClick={() => run.mutate()} disabled={run.isPending}>{run.isPending ? "Writing review… (up to a minute)" : "Run AI financial review"}</button>
        </div></div>
      {run.error && <p className="error">{String(run.error.message)}</p>}
      {r ? <div className="card review">
        <Markdown text={r.narrative} />
        <div className="row between muted small"><span>{new Date(r.created_at + "Z").toLocaleString()} · {r.provider} · numbers computed by Cashflow, words by AI</span>
          <button className="ghost" onClick={() => del.mutate(r.id)}>Delete</button></div>
      </div> : <p className="muted small">Looks at the last 6 months: spending trends by category, subscriptions and price increases, unusual charges, budget pace and your next 2 paydays. Cashflow computes every number; the AI only writes the explanation.</p>}
    </section>
  );
}

export default function AI() {
  const { data: cats } = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/api/categories") });
  return (<><h1>AI</h1><SettingsCard />{cats && <Categorize cats={cats} />}<Reviews /></>);
}
