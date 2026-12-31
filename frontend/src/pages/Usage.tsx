import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, shortDate } from "../api";
import Chart from "../Chart";

interface P { calls: number; cost_usd: number; sources: Record<string, number> }
interface Log { people: { p1: string; p2: string }; days: { date: string; usage: Record<string, P> }[]; totals: Record<string, P> }
interface Live { windows: Record<string, { utilization: number | null; resets_at: number | null; stale?: boolean }>; share: Record<string, { mode: string; pct_of_share: number }>; guard_pct: number }
const WIN: Record<string, string> = { five_hour: "5-hour", seven_day: "Weekly" };
const usd = (v: number) => v.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: v < 1 ? 3 : 2 });
const srcText = (s: Record<string, number>) => Object.entries(s).map(([k, n]) => `${n} ${k}`).join(", ");

export default function Usage() {
  const [days, setDays] = useState(30);
  const { data: log } = useQuery({ queryKey: ["usage-log", days], queryFn: () => api.get<Log>(`/api/ai/usage-log?days=${days}`) });
  const { data: live } = useQuery({ queryKey: ["chat-usage"], queryFn: () => api.get<Live>("/api/chat/usage"), refetchInterval: 60_000 });
  if (!log) return null;
  const who = ["p1", "p2"] as const;
  const active = log.days.filter((d) => Object.keys(d.usage).length);
  const shown = log.days.slice(-14);
  return (
    <section style={{ maxWidth: 860 }}>
      <div className="row between"><h2>AI usage</h2>
        <label>Range <select value={days} onChange={(e) => setDays(+e.target.value)}>{[7, 30, 90, 365].map((d) => <option key={d} value={d}>{d === 365 ? "1 year" : `${d} days`}</option>)}</select></label></div>
      <p className="muted small">What each person's chat and AI requests used, counted from this app's own log. Cost is Claude's list-price estimate for each request, not a bill: the plan only reports one account-wide meter.
        Only requests made through Cashflow are counted, not your own Claude Code use. Question text is never stored here.</p>

      {live && Object.keys(live.windows).length > 0 && <div className="cards">
        {Object.entries(live.windows).filter(([, w]) => w.utilization != null && !w.stale).map(([k, w]) => (
          <div className="card" key={k}><div className="label">{WIN[k]} limit (whole account)</div>
            <div className="big">{Math.round(w.utilization! * 100)}%</div>
            {live.share?.[k] && <div className="small muted">your share {live.share[k].pct_of_share}% used{live.share[k].mode === "ceiling" ? " (estimated)" : ""}</div>}
            {w.resets_at && <div className="small muted">resets {new Date(w.resets_at * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}</div>}</div>))}
      </div>}

      <div className="cards">
        {who.map((k) => { const t = log.totals[k]; return (
          <div className="card" key={k}><div className="label">{log.people[k]} · last {days === 365 ? "year" : `${days} days`}</div>
            <div className="big">{t ? t.calls : 0} <span className="small muted">requests</span></div>
            <div className="small muted">{t ? `${usd(t.cost_usd)} est. · ${srcText(t.sources)}` : "none yet"}</div></div>); })}
      </div>

      {active.length > 0 && <>
        <h2>Requests per day{days > 14 ? " (last 14 days)" : ""}</h2>
        <div className="chart" style={{ padding: 12 }}>
          <Chart spec={{ type: "bar", format: "count", labels: shown.map((d) => shortDate(d.date)),
            series: who.map((k) => ({ name: log.people[k], values: shown.map((d) => d.usage[k]?.calls ?? 0) })) }} />
        </div>
        <h2>By day</h2>
        <table><thead><tr><th>Day</th>{who.map((k) => <th key={k} className="num">{log.people[k]}</th>)}<th>What for</th></tr></thead>
          <tbody>{[...active].reverse().map((d) => (
            <tr key={d.date}><td>{shortDate(d.date)}</td>
              {who.map((k) => <td key={k} className="num">{d.usage[k] ? <>{d.usage[k].calls}<div className="muted small">{usd(d.usage[k].cost_usd)}</div></> : "—"}</td>)}
              <td className="muted small">{who.filter((k) => d.usage[k]).map((k) => `${log.people[k]}: ${srcText(d.usage[k].sources)}`).join(" · ")}</td></tr>))}</tbody></table>
      </>}
      {!active.length && <p className="muted">Nothing used in this range yet. Requests show up here as soon as anyone asks the chatbot or runs an AI review.</p>}
    </section>
  );
}
