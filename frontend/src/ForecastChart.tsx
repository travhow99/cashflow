import { useRef, useState } from "react";
import { fmt, shortDate, type Forecast } from "./api";

const W = 800, H = 240, PAD = { l: 64, r: 16, t: 12, b: 28 };

/** Projected spendable total, day by day. Single series: no legend; title names it. */
export default function ForecastChart({ f }: { f: Forecast }) {
  const [hover, setHover] = useState<number | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  const days = f.days;
  if (days.length < 2) return null;
  const vals = days.map((d) => d.total_cents);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  // pull the buffer/zero lines into view only when the balance gets near them
  const near = (v: number) => lo - v <= Math.max(hi - lo, Math.abs(hi) * 0.15);
  const hold = f.buffer_cents + (f.reserved_cents ?? 0);   // buffers plus money set aside for goals
  const showBuffer = hold > 0 && near(hold);
  if (showBuffer) lo = Math.min(lo, hold);
  if (near(0)) lo = Math.min(lo, 0);
  const span = hi - lo || Math.abs(hi) || 100_00; lo -= span * 0.1; hi += span * 0.1;
  const x = (i: number) => PAD.l + (i / (days.length - 1)) * (W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (1 - (v - lo) / (hi - lo)) * (H - PAD.t - PAD.b);
  // step line: balance holds all day, changes at day boundaries
  const path = days.map((d, i) => (i === 0 ? `M${x(0)},${y(d.total_cents)}` : `H${x(i)}V${y(d.total_cents)}`)).join("");
  const ticks = niceTicks(lo, hi, 5);
  const paydaySet = new Set(f.paydays);
  const labelEvery = Math.ceil(days.length / 8);

  const onMove = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const i = Math.round(((px - PAD.l) / (W - PAD.l - PAD.r)) * (days.length - 1));
    setHover(Math.max(0, Math.min(days.length - 1, i)));
  };
  const hd = hover != null ? days[hover] : null;

  return (
    <div className="chart">
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Projected spendable balance by day"
        onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {ticks.map((t) => <g key={t}>
          <line x1={PAD.l} x2={W - PAD.r} y1={y(t)} y2={y(t)} className="grid" />
          <text x={PAD.l - 8} y={y(t)} className="axis" textAnchor="end" dominantBaseline="middle">{compact(t)}</text>
        </g>)}
        {lo < 0 && <line x1={PAD.l} x2={W - PAD.r} y1={y(0)} y2={y(0)} className="zero" />}
        {showBuffer && <>
          <line x1={PAD.l} x2={W - PAD.r} y1={y(hold)} y2={y(hold)} className="buffer" />
          <text x={W - PAD.r} y={y(hold) - 4} className="axis" textAnchor="end">{f.reserved_cents ? "buffer + goals" : "buffer"}</text></>}
        {days.map((d, i) => (i % labelEvery === 0 || paydaySet.has(d.date)) && (
          <text key={d.date} x={x(i)} y={H - 8} className={"axis" + (paydaySet.has(d.date) ? " payday" : "")}
            textAnchor={i === 0 ? "start" : i === days.length - 1 ? "end" : "middle"}>
            {paydaySet.has(d.date) ? "💵 " : ""}{new Date(d.date + "T00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" })}</text>))}
        <path d={path} className="line" />
        {days.map((d, i) => d.events.length > 0 && (
          <circle key={d.date} cx={x(i)} cy={y(d.total_cents)} r={4}
            className={d.total_cents < hold ? "dot bad" : d.events.some((e) => e.kind === "income") ? "dot in" : "dot"} />))}
        {hd && <line x1={x(hover!)} x2={x(hover!)} y1={PAD.t} y2={H - PAD.b} className="cross" />}
      </svg>
      {hd && <div className="tip" style={{ left: `${(x(hover!) / W) * 100}%` }}>
        <div className="small muted">{shortDate(hd.date)}</div>
        <div><strong>{fmt(hd.total_cents)}</strong> spendable</div>
        {hd.events.map((e, i) => <div key={i} className="small">{e.label} <span className={e.amount_cents < 0 ? "neg" : "pos"}>{fmt(e.amount_cents)}</span>{e.estimated && " (est.)"}</div>)}
      </div>}
    </div>
  );
}

function niceTicks(lo: number, hi: number, n: number) {
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((s) => s * mag).find((s) => s >= raw)!;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

const compact = (c: number) => {
  const d = c / 100, a = Math.abs(d);
  return (d < 0 ? "-" : "") + "$" + (a >= 1000 ? (a / 1000).toFixed(a >= 10000 ? 0 : 1) + "k" : a.toFixed(0));
};
