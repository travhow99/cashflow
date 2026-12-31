const W = 640, PALETTE = ["var(--accent)", "#4f86c6", "#d19a3a", "#b36fb0", "#c9604f", "#7a8a96"];
export interface ChartSpec { type: "bar" | "line" | "donut"; title?: string; labels: string[]; series: { name: string; values: number[] }[]; format?: "money" | "count" }

const compact = (v: number, money: boolean) => {
  const a = Math.abs(v), s = a >= 1e6 ? `${+(a / 1e6).toFixed(1)}M` : a >= 1e4 ? `${Math.round(a / 1e3)}k` : a >= 1e3 ? `${+(a / 1e3).toFixed(1)}k` : String(Math.round(a));
  return (v < 0 ? "-" : "") + (money ? "$" : "") + s;
};
const full = (v: number, money: boolean) => money ? v.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: Math.abs(v) >= 100 ? 0 : 2 }) : v.toLocaleString();

function ticks(lo: number, hi: number, n = 4) {
  const step0 = (hi - lo) / n || 1, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0)!;
  const out: number[] = [];
  for (let t = Math.floor(lo / step) * step; t <= hi + step * 0.001; t += step) out.push(+t.toFixed(6));
  return out;
}

export function valid(c: any): c is ChartSpec {
  return c && ["bar", "line", "donut"].includes(c.type) && Array.isArray(c.labels) && c.labels.length > 0 && Array.isArray(c.series) && c.series.length > 0
    && c.series.every((s: any) => Array.isArray(s.values) && s.values.length === c.labels.length && s.values.every((v: any) => typeof v === "number" && isFinite(v)));
}

export default function Chart({ spec }: { spec: ChartSpec }) {
  const money = spec.format !== "count";
  const multi = spec.series.length > 1 || spec.type === "donut";
  const legend = multi && (
    <div className="legend">{(spec.type === "donut" ? spec.labels : spec.series.map((s) => s.name)).map((n, i) =>
      <span key={n + i}><i style={{ background: PALETTE[i % PALETTE.length] }} />{n}</span>)}</div>);
  let body;
  if (spec.type === "donut") {
    const vals = spec.series[0].values.map((v) => Math.max(0, v)), tot = vals.reduce((a, b) => a + b, 0) || 1;
    const R = 80, r = 50, cx = 100, cy = 100; let ang = -Math.PI / 2;
    body = (
      <svg viewBox="0 0 200 200" style={{ maxWidth: 240, margin: "0 auto" }} role="img" aria-label={spec.title}>
        {vals.map((v, i) => {
          const a2 = ang + (v / tot) * Math.PI * 2 - (vals.length === 1 ? 0.0001 : 0), large = a2 - ang > Math.PI ? 1 : 0;
          const P = (rad: number, a: number) => `${(cx + rad * Math.cos(a)).toFixed(2)},${(cy + rad * Math.sin(a)).toFixed(2)}`;
          const d = `M${P(R, ang)} A${R},${R} 0 ${large} 1 ${P(R, a2)} L${P(r, a2)} A${r},${r} 0 ${large} 0 ${P(r, ang)}Z`; ang = a2;
          return <path key={i} d={d} fill={PALETTE[i % PALETTE.length]} stroke="var(--card)" strokeWidth={1.5}><title>{`${spec.labels[i]}: ${full(v, money)} (${Math.round((v / tot) * 100)}%)`}</title></path>;
        })}
        <text x={cx} y={cy - 2} textAnchor="middle" className="axis" style={{ fontSize: 9 }}>Total</text>
        <text x={cx} y={cy + 12} textAnchor="middle" style={{ fontSize: 14, fontWeight: 600, fill: "var(--fg)" }}>{compact(tot, money)}</text>
      </svg>);
  } else {
    const H = 240, P = { l: 52, r: 10, t: 10, b: 30 }, all = spec.series.flatMap((s) => s.values);
    let lo = Math.min(0, ...all), hi = Math.max(0, ...all);
    if (spec.type === "line") { lo = Math.min(...all); hi = Math.max(...all); const sp = hi - lo || Math.abs(hi) || 1; if (lo > 0 && lo < sp * 0.6) lo = 0; else lo -= sp * 0.08; hi += sp * 0.08; }
    const tk = ticks(lo, hi), top = Math.max(hi, tk[tk.length - 1]), bot = Math.min(lo, tk[0]);
    const y = (v: number) => P.t + (1 - (v - bot) / (top - bot || 1)) * (H - P.t - P.b);
    const n = spec.labels.length, band = (W - P.l - P.r) / n, every = Math.ceil(n / 8);
    body = (
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={spec.title}>
        {tk.map((t) => <g key={t}><line x1={P.l} x2={W - P.r} y1={y(t)} y2={y(t)} className={t === 0 ? "zero" : "grid"} />
          <text x={P.l - 6} y={y(t)} className="axis" textAnchor="end" dominantBaseline="middle">{compact(t, money)}</text></g>)}
        {spec.labels.map((l, i) => i % every === 0 && <text key={i} x={P.l + band * (i + 0.5)} y={H - 10} className="axis" textAnchor="middle">{l}</text>)}
        {spec.type === "bar" ? spec.series.map((s, si) => {
          const bw = Math.min(48, (band * 0.7) / spec.series.length);
          return s.values.map((v, i) => {
            const x = P.l + band * (i + 0.5) - (bw * spec.series.length) / 2 + bw * si, y0 = y(0), y1 = y(v);
            return <rect key={si + "-" + i} x={x} y={Math.min(y0, y1)} width={bw - 1} height={Math.max(1, Math.abs(y0 - y1))} rx={2} fill={PALETTE[si % PALETTE.length]}>
              <title>{`${spec.labels[i]}${multi ? " · " + s.name : ""}: ${full(v, money)}`}</title></rect>;
          });
        }) : spec.series.map((s, si) => <g key={si}>
          <path d={s.values.map((v, i) => `${i ? "L" : "M"}${(P.l + band * (i + 0.5)).toFixed(1)},${y(v).toFixed(1)}`).join("")} fill="none" stroke={PALETTE[si % PALETTE.length]} strokeWidth={2.5} strokeLinejoin="round" />
          {s.values.map((v, i) => <circle key={i} cx={P.l + band * (i + 0.5)} cy={y(v)} r={n > 14 ? 2 : 3.5} fill="var(--card)" stroke={PALETTE[si % PALETTE.length]} strokeWidth={2}>
            <title>{`${spec.labels[i]}${multi ? " · " + s.name : ""}: ${full(v, money)}`}</title></circle>)}</g>)}
      </svg>);
  }
  return <figure className="mdchart">{spec.title && <figcaption>{spec.title}</figcaption>}{body}{legend}</figure>;
}
