import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Category } from "./api";

export interface Opt { value: string; label: string; group?: string | null; hint?: string }

interface Props {
  value: string;
  onChange: (v: string) => void;
  options: Opt[];
  placeholder?: string;
  className?: string;
  disabled?: boolean;
  "aria-label"?: string;
  title?: string;
}

/** Searchable dropdown: type to filter (matches label or group), arrows + Enter to pick, Esc to close. */
export default function Combo({ value, onChange, options, placeholder = "—", className, disabled, title, ...rest }: Props) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [hi, setHi] = useState(0);
  const [pos, setPos] = useState<{ left: number; top: number; width: number; up: boolean }>({ left: 0, top: 0, width: 0, up: false });
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const cur = options.find((o) => o.value === value);

  const shown = useMemo(() => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    return options.filter((o) => {
      const hay = `${o.group ?? ""} ${o.label}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  }, [q, options]);

  const place = () => {
    const r = btn.current!.getBoundingClientRect();
    const up = r.bottom + 320 > window.innerHeight && r.top > 320;
    setPos({ left: Math.min(r.left, window.innerWidth - Math.max(r.width, 240) - 8), top: up ? r.top - 4 : r.bottom + 4, width: Math.max(r.width, 240), up });
  };
  const show = () => {
    if (disabled) return;
    place();
    setQ("");
    setHi(Math.max(0, options.findIndex((o) => o.value === value)));
    setOpen(true);
  };
  const close = (refocus = true) => { setOpen(false); if (refocus) btn.current?.focus(); };
  const pick = (o: Opt) => { close(); if (o.value !== value) onChange(o.value); };

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!pop.current?.contains(e.target as Node) && !btn.current?.contains(e.target as Node)) close(false);
    };
    const onScroll = (e: Event) => { if (!pop.current?.contains(e.target as Node)) close(false); };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", place);
    return () => { document.removeEventListener("mousedown", onDown); window.removeEventListener("scroll", onScroll, true); window.removeEventListener("resize", place); };
  }, [open]);

  useLayoutEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-i="${hi}"]`)?.scrollIntoView({ block: "nearest" });
  }, [hi, open]);

  const key = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setHi((h) => Math.min(shown.length - 1, h + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setHi((h) => Math.max(0, h - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); if (shown[hi]) pick(shown[hi]); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "Tab") close(false);
  };

  let lastGroup: string | null | undefined;
  return (
    <>
      <button type="button" ref={btn} className={"combo" + (className ? " " + className : "") + (cur ? "" : " empty")} disabled={disabled}
        aria-haspopup="listbox" aria-expanded={open} aria-label={rest["aria-label"]} title={title ?? cur?.label}
        onClick={() => (open ? close() : show())}
        onKeyDown={(e) => { if (!open && (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ")) { e.preventDefault(); show(); }
          else if (!open && e.key.length === 1 && !e.metaKey && !e.ctrlKey) { show(); setQ(e.key); e.preventDefault(); } }}>
        <span>{cur ? cur.label : placeholder}</span><span className="caret">▾</span>
      </button>
      {open && createPortal(
        <div ref={pop} className="combo-pop" style={{ left: pos.left, width: pos.width, ...(pos.up ? { bottom: window.innerHeight - pos.top } : { top: pos.top }) }}>
          <input autoFocus value={q} placeholder="Search…" onChange={(e) => { setQ(e.target.value); setHi(0); }} onKeyDown={key} aria-label="Search options" />
          <ul ref={list} role="listbox">
            {shown.map((o, i) => {
              const head = o.group !== lastGroup && o.group ? <li key={"g" + o.group + i} className="combo-group">{o.group}</li> : null;
              lastGroup = o.group;
              return [head, <li key={o.value} data-i={i} role="option" aria-selected={o.value === value}
                className={(i === hi ? "hi " : "") + (o.value === value ? "sel" : "")}
                onMouseEnter={() => setHi(i)} onMouseDown={(e) => { e.preventDefault(); pick(o); }}>
                {o.label}{o.hint && <span className="muted small"> {o.hint}</span>}</li>];
            })}
            {!shown.length && <li className="combo-none">No matches</li>}
          </ul>
        </div>, document.body)}
    </>
  );
}

/** Category options sorted by group then name; `lead` options (e.g. Uncategorized) go first. */
export function catOpts(cats: Category[], opts: { kind?: string; keep?: number | null; lead?: Opt[] } = {}): Opt[] {
  const list = cats.filter((c) => !opts.kind || c.kind === opts.kind || c.id === opts.keep)
    .slice().sort((a, b) => (a.group ?? "~").localeCompare(b.group ?? "~") || a.name.localeCompare(b.name))
    .map((c) => ({ value: String(c.id), label: c.name, group: c.group ?? "Other" }));
  return [...(opts.lead ?? []), ...list];
}

export const acctOpts = (accounts: { id: number; name: string }[], lead: Opt[] = []): Opt[] =>
  [...lead, ...accounts.map((a) => ({ value: String(a.id), label: a.name }))];
