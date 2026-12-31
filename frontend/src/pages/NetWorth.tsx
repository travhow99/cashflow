import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmt, toCents, type NetWorth as NW } from "../api";
import LineChart from "../LineChart";

const RANGES: [number, string][] = [[90, "3M"], [180, "6M"], [365, "1Y"], [730, "2Y"], [1825, "5Y"]];

function UpdateBalance({ id, current }: { id: number; current: number }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [v, setV] = useState((current / 100).toFixed(2));
  const save = useMutation({ mutationFn: () => api.post(`/api/accounts/${id}/balance`, { balance_cents: toCents(v) }),
    onSuccess: () => { setOpen(false); qc.invalidateQueries(); } });
  if (!open) return <button className="ghost" onClick={() => setOpen(true)} title="For accounts whose value changes without transactions (investments, home, loans)">Update value</button>;
  return <span className="row" style={{ display: "inline-flex", margin: 0 }}>
    <input className="money" value={v} onChange={(e) => setV(e.target.value)} autoFocus onKeyDown={(e) => e.key === "Enter" && save.mutate()} />
    <button onClick={() => save.mutate()}>Save</button><button className="ghost" onClick={() => setOpen(false)}>✕</button></span>;
}

export default function NetWorth() {
  const [days, setDays] = useState(365);
  const { data: nw } = useQuery({ queryKey: ["networth", days], placeholderData: keepPreviousData,
    queryFn: () => api.get<NW>(`/api/networth?days=${days}`) });
  if (!nw) return null;
  const pts = nw.points, first = pts[0], last = pts[pts.length - 1];
  const change = last.net_cents - first.net_cents;
  const startIdx = pts.findIndex((p) => Object.values(p.accounts).some((v) => v !== 0));
  const shown = startIdx > 0 ? pts.slice(Math.max(0, startIdx - 1)) : pts;  // skip the empty lead-in before any data
  const base = shown[0];
  const rows = nw.accounts.map((a) => ({ ...a, now: last.accounts[a.id] ?? 0, then: base.accounts[a.id] ?? 0 }))
    .filter((a) => a.now !== 0 || a.then !== 0 || !a.is_archived);
  const section = (liab: boolean) => rows.filter((a) => a.liability === liab);

  return (
    <>
      <div className="row between"><h1>Net worth</h1>
        <div className="seg">{RANGES.map(([d, l]) => <button key={d} className={days === d ? "active" : ""} onClick={() => setDays(d)}>{l}</button>)}</div></div>
      <div className="cards">
        <div className="card"><div className="label">Net worth</div><div className={"big " + (last.net_cents < 0 ? "neg" : "")}>{fmt(last.net_cents)}</div>
          <div className={"small " + (change < 0 ? "neg" : "pos")}>{change >= 0 ? "▲" : "▼"} {fmt(Math.abs(last.net_cents - base.net_cents))} since {new Date(base.date + "T00:00").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}</div></div>
        <div className="card"><div className="label">Assets</div><div className="big">{fmt(last.assets_cents)}</div></div>
        <div className="card"><div className="label">Liabilities</div><div className="big">{fmt(last.liabilities_cents)}</div><div className="small muted">cards & loans owed</div></div>
      </div>
      <h2>Net worth over time</h2>
      <LineChart label="Net worth over time" points={shown.map((p) => ({ date: p.date, value: p.net_cents }))}
        tip={(i) => <><div><strong>{fmt(shown[i].net_cents)}</strong> net worth</div>
          <div className="small">Assets {fmt(shown[i].assets_cents)}</div><div className="small">Liabilities {fmt(shown[i].liabilities_cents)}</div></>} />
      {[false, true].map((liab) => section(liab).length > 0 && (
        <section key={String(liab)}><h2>{liab ? "Liabilities" : "Assets"}</h2>
          <table><thead><tr><th>Account</th><th className="num">Then</th><th className="num">Now</th><th className="num">Change</th><th /></tr></thead>
            <tbody>{section(liab).map((a) => { const sign = liab ? -1 : 1, d = sign * (a.now - a.then); return (
              <tr key={a.id} className={a.is_archived ? "archived" : ""}><td>{a.name} <span className="muted small">{a.type}</span></td>
                <td className="num muted">{fmt(sign * a.then)}</td><td className="num">{fmt(sign * a.now)}</td>
                <td className={"num " + (d === 0 ? "muted" : (liab ? d > 0 : d < 0) ? "neg" : "pos")}>{d > 0 ? "+" : ""}{fmt(d)}</td>
                <td className="actions">{!a.is_archived && <UpdateBalance id={a.id} current={a.now} />}</td></tr>); })}</tbody></table>
        </section>))}
      <p className="muted small">History comes from your transactions plus a daily balance snapshot, so investment or home values you update here keep their dates. Liabilities show what you owe.</p>
    </>
  );
}
