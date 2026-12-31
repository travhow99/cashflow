import { useRef, useState, type ReactNode } from "react";
import { shortDate } from "./api";

const W = 800, H = 260, PAD = { l: 64, r: 16, t: 14, b: 28 };

/** Single-series line with crosshair tooltip. The title outside names the series; no legend. */
export default function LineChart({ points, tip, label }: {
  points: { date: string; value: number }[]; tip: (i: number) => ReactNode; label: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  if (points.length < 2) return <p className="muted">Not enough history yet.</p>;
  const vals = points.map((p) => p.value);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (lo > 0 && lo < (hi - lo) * 0.6) lo = 0;          // show the zero baseline when it's close
  const span = hi - lo || Math.abs(hi) || 100_00; lo -= span * 0.08; hi += span * 0.08;
  const x = (i: number) => PAD.l + (i / (points.length - 1)) * (W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (1 - (v - lo) / (hi - lo)) * (H - PAD.t - PAD.b);
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join("");
  const ticks = niceTicks(lo, hi, 5);
  const every = Math.ceil(points.length / 7);
  const long = (+new Date(points[points.length - 1].date) - +new Date(points[0].date)) / 864e5 > 120;
  const onMove = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    setHover(Math.max(0, Math.min(points.length - 1, Math.round(((px - PAD.l) / (W - PAD.l - PAD.r)) * (points.length - 1)))));
  };
  return (
    <div className="chart">
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {ticks.map((t) => <g key={t}>
          <line x1={PAD.l} x2={W - PAD.r} y1={y(t)} y2={y(t)} className={t === 0 ? "zero" : "grid"} />
          <text x={PAD.l - 8} y={y(t)} className="axis" textAnchor="end" dominantBaseline="middle">{compact(t)}</text></g>)}
        {points.map((p, i) => ((i % every === 0 && points.length - 1 - i > every / 2) || i === points.length - 1) && (
          <text key={p.date} x={x(i)} y={H - 8} className="axis" textAnchor={i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"}>
            {axisDate(p.date, long)}</text>))}
        <path d={path} className="line" />
        <circle cx={x(points.length - 1)} cy={y(vals[vals.length - 1])} r={4} className="dot in" />
        {hover != null && <>
          <line x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={H - PAD.b} className="cross" />
          <circle cx={x(hover)} cy={y(points[hover].value)} r={4} className="dot" /></>}
      </svg>
      {hover != null && <div className="tip" style={{ left: `${Math.min(85, Math.max(15, (x(hover) / W) * 100))}%` }}>
        <div className="small muted">{shortDate(points[hover].date)}</div>{tip(hover)}</div>}
    </div>
  );
}

const axisDate = (iso: string, long: boolean) => {
  const d = new Date(iso + "T00:00");
  return long ? `${d.toLocaleDateString("en-US", { month: "short" })} '${String(d.getFullYear()).slice(2)}`
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
};

function niceTicks(lo: number, hi: number, n: number) {
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw || 1));
  const step = [1, 2, 5, 10].map((s) => s * mag).find((s) => s >= raw)!;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

export const compact = (c: number) => {
  const d = c / 100, a = Math.abs(d);
  return (d < 0 ? "-" : "") + "$" + (a >= 1e6 ? (a / 1e6).toFixed(1) + "M" : a >= 1000 ? (a / 1000).toFixed(a >= 10000 ? 0 : 1) + "k" : a.toFixed(0));
};
