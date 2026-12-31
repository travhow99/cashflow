import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api, fmt } from "../api";
import LineChart, { compact } from "../LineChart";
import Combo from "../Combo";

interface Row { key: string; category_id: number | null; name: string; group: string | null; kind: "expense" | "income"; values: number[]; total_cents: number; avg_cents: number }
interface T { interval: string; first_index: number; last_full_index: number; periods: { start: string; end: string; label: string; partial: boolean }[]; spending_total: number[]; income_total: number[]; categories: Row[] }

const RANGES: [number, string][] = [[6, "6M"], [12, "1Y"], [24, "2Y"], [36, "3Y"]];

export default function Trends() {
  const [months, setMonths] = useState(12);
  const [interval, setInterval] = useState("month");
  const [kind, setKind] = useState<"expense" | "income">("expense");
  const [sel, setSel] = useState<string>("__all");
  const { data: t } = useQuery({ queryKey: ["trends", months, interval], placeholderData: keepPreviousData,
    queryFn: () => api.get<T>(`/api/trends?months=${months}&interval=${interval}`) });
  if (!t) return null;
  const rows = t.categories.filter((r) => r.kind === kind);
  const all = kind === "expense" ? t.spending_total : t.income_total;
  const picked = rows.find((r) => r.key === sel);
  const series = picked ? picked.values : all;
  const title = picked ? picked.name : kind === "expense" ? "All spending" : "All income";
  const n = t.periods.length;
  const lastFull = t.last_full_index, first = t.first_index;
  const full = series.slice(first, lastFull + 1);
  const avg = full.length ? full.reduce((a, b) => a + b, 0) / full.length : 0;
  const per = interval === "quarter" ? "quarter" : "month";

  return (
    <>
      <div className="row between"><h1>Trends</h1>
        <div className="row">
          <div className="seg"><button className={kind === "expense" ? "active" : ""} onClick={() => { setKind("expense"); setSel("__all"); }}>Spending</button>
            <button className={kind === "income" ? "active" : ""} onClick={() => { setKind("income"); setSel("__all"); }}>Income</button></div>
          <div className="seg"><button className={interval === "month" ? "active" : ""} onClick={() => setInterval("month")}>Monthly</button>
            <button className={interval === "quarter" ? "active" : ""} onClick={() => setInterval("quarter")}>Quarterly</button></div>
          <div className="seg">{RANGES.map(([m, l]) => <button key={m} className={months === m ? "active" : ""} onClick={() => setMonths(m)}>{l}</button>)}</div>
        </div></div>

      <div className="row between">
        <h2 style={{ margin: 0 }}>{title} per {per}</h2>
        <Combo value={sel} onChange={setSel} aria-label="Category to chart"
          options={[{ value: "__all", label: kind === "expense" ? "All spending" : "All income" }, ...rows.map((r) => ({ value: r.key, label: r.name }))]} />
      </div>
      <p className="muted small">Average {fmt(Math.round(avg))} per {per} over {full.length} full {per}{full.length === 1 ? "" : "s"} of history{t.periods[n - 1].partial ? `; ${t.periods[n - 1].label} so far: ${fmt(series[n - 1])}` : ""}.</p>
      <LineChart label={`${title} per ${per}`} points={t.periods.map((p, i) => ({ date: p.start, value: series[i] }))}
        tip={(i) => <><div><strong>{fmt(series[i])}</strong> {title}</div><div className="small">{t.periods[i].label}{t.periods[i].partial ? " (so far)" : ""}</div>
          {i > 0 && <div className="small muted">{series[i] >= series[i - 1] ? "▲" : "▼"} {fmt(Math.abs(series[i] - series[i - 1]))} vs previous</div>}</>} />

      <h2>By category</h2>
      <p className="muted small">Click a row to chart it. Shading is relative to each category's own highest {per}. “vs avg” compares the last full {per} with the category's average.</p>
      <div className="scrollx">
        <table className="trend">
          <thead><tr><th>Category</th>{t.periods.map((p) => <th key={p.start} className="num">{p.label.replace(" 20", " '")}{p.partial ? "*" : ""}</th>)}
            <th className="num">Avg</th><th className="num">vs avg</th></tr></thead>
          <tbody>
            <tr className={"total" + (sel === "__all" ? " sel" : "")} onClick={() => setSel("__all")}><td>Total</td>
              {all.map((v, i) => <td key={i} className="num">{compact(v)}</td>)}<td className="num">{compact(lastFull >= first ? Math.round(all.slice(first, lastFull + 1).reduce((a, b) => a + b, 0) / (lastFull + 1 - first)) : 0)}</td><td /></tr>
            {rows.map((r) => {
              const mx = Math.max(...r.values, 1), last = lastFull >= 0 ? r.values[lastFull] : 0;
              const d = r.avg_cents ? (last - r.avg_cents) / r.avg_cents : 0;
              const bad = kind === "expense" ? d > 0.15 : d < -0.15, good = kind === "expense" ? d < -0.15 : d > 0.15;
              return (
                <tr key={r.key} className={sel === r.key ? "sel" : ""} onClick={() => setSel(r.key)}>
                  <td>{r.name}{r.group && <span className="muted small"> · {r.group}</span>}</td>
                  {r.values.map((v, i) => <td key={i} className="num heat" style={{ ["--h" as string]: String(Math.max(0, v) / mx) }}>{v ? compact(v) : <span className="muted">–</span>}</td>)}
                  <td className="num">{compact(r.avg_cents)}</td>
                  <td className={"num small " + (bad ? "neg" : good ? "pos" : "muted")}>{r.avg_cents && lastFull >= 0 ? `${d > 0 ? "+" : ""}${Math.round(d * 100)}%` : ""}</td>
                </tr>); })}
          </tbody>
        </table>
      </div>
      <p className="muted small">* current {per}, still in progress. Transfers and card payments aren't counted; refunds reduce their category.</p>
    </>
  );
}
