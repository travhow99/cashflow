import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ago, api, fmt, shortDate, type Account, type Connection, type Forecast } from "../api";
import ForecastChart from "../ForecastChart";

const ICON = { danger: "⛔", warn: "⚠️", info: "ℹ️" } as const;

export default function Dashboard() {
  const { data: accounts = [] } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/api/accounts") });
  const { data: f, error } = useQuery({ queryKey: ["forecast"], queryFn: () => api.get<Forecast>("/api/forecast") });
  const [table, setTable] = useState(false);
  const { data: review = [] } = useQuery({ queryKey: ["review"], queryFn: () => api.get<unknown[]>("/api/review") });
  const { data: conns = [] } = useQuery({ queryKey: ["simplefin"], queryFn: () => api.get<Connection[]>("/api/simplefin") });
  if (error) return <p className="error">{String(error)}</p>;
  if (!f) return null;
  const next = f.paydays.find((p) => p > f.today);
  const daysLeft = next ? Math.max(1, Math.round((+new Date(next) - +new Date(f.today)) / 864e5)) : null;
  const acctName = (id: number) => accounts.find((a) => a.id === id)?.name ?? "?";

  return (
    <>
      <div className="row between"><h1>Today & runway</h1>
        {conns.length > 0 && <span className="muted small">bank data {ago(conns.map((c) => c.last_sync_at ?? "").sort().reverse()[0] || null)}</span>}</div>
      {conns.filter((c) => c.last_status === "error").map((c) => <a key={c.id} href="#Banks" className="banner danger" style={{ display: "block" }}>⛔ Bank sync failing: {c.last_message}</a>)}
      {review.length > 0 && <a href="#Banks" className="banner warn" style={{ display: "block" }}>⚠️ {review.length} possible duplicate{review.length > 1 ? "s" : ""} to review</a>}
      {f.alerts.filter((a) => a.kind !== "runway").concat(f.alerts.filter((a) => a.kind === "runway")).map((a, i) => (
        <div key={i} className={"banner " + a.severity}><span aria-hidden>{ICON[a.severity]}</span> {a.message}</div>))}

      <div className="cards">
        <Card label="After bills" value={f.after_bills_cents}
          sub={`left for food, gas & everything else until ${f.paydays.length > 1 ? "the payday after next" : "payday"}`} />
        <Card label="Safe to spend extra" value={f.safe_to_spend_cents}
          sub={`after your usual ${fmt(f.daily_allowance_cents)}/day of spending`} />
        {daysLeft && <Card label="Per day until payday" value={Math.max(0, f.periods[0]?.low_cents ?? 0) / daysLeft}
          sub={`${daysLeft} day${daysLeft > 1 ? "s" : ""} until ${shortDate(next!)}`} />}
        <Card label="Spendable now" value={f.spendable_now_cents} sub={[f.buffer_cents ? `buffer ${fmt(f.buffer_cents)}` : "", f.reserved_cents ? `${fmt(f.reserved_cents)} set aside for goals` : ""].filter(Boolean).join(" · ") || "posted + pending"} />
      </div>

      <div className="row between"><h2>Spendable balance through {shortDate(f.horizon_end)}</h2>
        <button className="ghost" onClick={() => setTable(!table)}>{table ? "Show chart" : "Show table"}</button></div>
      {table ? <table>
        <thead><tr><th>Date</th><th>Events</th><th className="num">Spendable</th></tr></thead>
        <tbody>{f.days.filter((d, i) => i === 0 || d.events.length).map((d) => (
          <tr key={d.date}><td>{shortDate(d.date)}</td>
            <td>{d.events.map((e) => `${e.label} ${fmt(e.amount_cents)}`).join(" · ") || <span className="muted">today</span>}</td>
            <td className={"num " + (d.total_cents < f.buffer_cents + (f.reserved_cents ?? 0) ? "neg" : "")}>{fmt(d.total_cents)}</td></tr>))}</tbody>
      </table> : <ForecastChart f={f} />}

      {f.periods.map((p, i) => (
        <section key={p.start}>
          <h2>{i === 0 ? "Now" : shortDate(p.start)} → {shortDate(p.end)}
            <span className="muted small"> · in {fmt(p.income_cents)} · out {fmt(p.bills_cents)} · low point {fmt(p.low_cents)}</span></h2>
          {p.events.length ? <table><tbody>{p.events.map((e, j) => (
            <tr key={j}><td style={{ width: 130 }}>{shortDate(e.date)}</td><td>{e.label}{e.estimated && <span className="tag">estimate</span>}</td>
              <td className="muted">{acctName(e.account_id)}</td>
              <td className={"num " + (e.amount_cents < 0 ? "neg" : "pos")}>{fmt(e.amount_cents)}</td></tr>))}</tbody></table>
            : <p className="muted">Nothing scheduled.</p>}
        </section>))}

      <h2>Accounts</h2>
      <table>
        <thead><tr><th>Account</th><th>Role</th><th className="num">Balance</th></tr></thead>
        <tbody>{accounts.map((a) => (
          <tr key={a.id}><td>{a.name}</td><td>{a.role}</td><td className={"num " + (a.balance_cents < 0 ? "neg" : "")}>{fmt(a.balance_cents)}</td></tr>))}</tbody>
      </table>
    </>
  );
}

function Card({ label, value, sub }: { label: string; value: number; sub: string }) {
  return <div className="card"><div className="label">{label}</div>
    <div className={"big " + (value < 0 ? "neg" : "")}>{fmt(Math.round(value))}</div><div className="small muted">{sub}</div></div>;
}
