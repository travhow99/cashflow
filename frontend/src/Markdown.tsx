import type { ReactNode } from "react";
import Chart, { valid } from "./Chart";

/** Tiny, safe Markdown: headings, bullet/numbered lists, **bold**, paragraphs. No HTML passthrough. */
function inline(t: string): ReactNode[] {
  return t.split(/(\*\*[^*]+\*\*|`[^`]+`|(?<![*\w])\*[^*\s][^*]*\*(?!\w))/g).map((p, i) =>
    p.startsWith("**") && p.endsWith("**") ? <strong key={i}>{p.slice(2, -2)}</strong>
      : p.startsWith("`") && p.length > 2 ? <code key={i}>{p.slice(1, -1)}</code>
      : p.startsWith("*") && p.endsWith("*") && p.length > 2 ? <em key={i}>{p.slice(1, -1)}</em> : p);
}

export default function Markdown({ text }: { text: string }) {
  const out: ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  const flush = () => {
    if (!list) return;
    const items = list.items.map((x, i) => <li key={i}>{inline(x)}</li>);
    out.push(list.ordered ? <ol key={out.length}>{items}</ol> : <ul key={out.length}>{items}</ul>);
    list = null;
  };
  const lines = text.split("\n");
  const cells = (l: string) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    const fence = line.match(/^```(\w*)/);
    if (fence) {  // fenced block: ```chart renders a chart, anything else shows as plain text
      flush();
      const body: string[] = [];
      while (++i < lines.length && !lines[i].trim().startsWith("```")) body.push(lines[i]);
      if (fence[1] === "chart") {
        try { const spec = JSON.parse(body.join("\n")); if (valid(spec)) out.push(<Chart key={out.length} spec={spec} />); } catch { /* bad chart: skip it */ }
      } else out.push(<pre key={out.length}>{body.join("\n")}</pre>);
      continue;
    }
    if (line.startsWith("|") && /^\|?\s*:?-{2,}/.test((lines[i + 1] ?? "").trim())) {  // table: header, separator, rows
      flush();
      const head = cells(line), align = cells(lines[i + 1]).map((c) => (c.endsWith(":") ? "right" : "left") as "left" | "right"), rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].trim().startsWith("|")) rows.push(cells(lines[i++]));
      i--;
      out.push(<div className="mdtable" key={out.length}><table><thead><tr>{head.map((h, j) => <th key={j} style={{ textAlign: align[j] }}>{inline(h)}</th>)}</tr></thead>
        <tbody>{rows.map((r, k) => <tr key={k}>{head.map((_, j) => <td key={j} style={{ textAlign: align[j] }}>{inline(r[j] ?? "")}</td>)}</tr>)}</tbody></table></div>);
      continue;
    }
    const h = line.match(/^(#{1,4})\s+(.*)/), ul = line.match(/^[-*]\s+(.*)/), ol = line.match(/^\d+[.)]\s+(.*)/);
    if (ul || ol) {
      const ordered = !!ol;
      if (list && list.ordered !== ordered) flush();
      list = list ?? { ordered, items: [] };
      list.items.push((ul ?? ol)![1]);
      continue;
    }
    flush();
    if (!line) continue;
    if (h) out.push(h[1].length <= 2 ? <h3 key={out.length}>{inline(h[2])}</h3> : <h4 key={out.length}>{inline(h[2])}</h4>);
    else out.push(<p key={out.length}>{inline(line)}</p>);
  }
  flush();
  return <div className="md">{out}</div>;
}
