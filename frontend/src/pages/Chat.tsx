import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, shortDate } from "../api";
import Markdown from "../Markdown";

interface Msg { role: "user" | "assistant" | "error"; text: string }
interface Conv { id: number; title: string; updated_at: string }
interface Usage { windows: Record<string, { utilization: number | null; resets_at: number | null; stale?: boolean }>; guard_pct: number; owner_guard_pct: number;
  share: Record<string, { mode: "metered" | "ceiling"; pct_of_share: number }> }
const LABEL: Record<string, string> = { five_hour: "5-hour", seven_day: "weekly" };
const pctText = (v: number) => `${Math.round(v * 100)}%`;
const LAST = "cf-chat-last";  // just remembers which chat was open on this device; the chats themselves live on the Mac
const SUGGESTIONS = ["How much did we spend on groceries last month?", "What's our safe-to-spend until payday?", "Which subscriptions are we paying for?", "What are our biggest expenses this month?"];

export default function Chat() {
  const qc = useQueryClient();
  const [cid, setCid] = useState<number | null>(() => +(localStorage.getItem(LAST) || 0) || null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [showList, setShowList] = useState(false);
  const [ctx, setCtx] = useState<{ tokens: number; max: number; warn: boolean } | null>(null);
  const [full, setFull] = useState<string>("");   // set when a guardrail says this chat must start over
  const end = useRef<HTMLDivElement>(null);
  const { data: convs = [] } = useQuery({ queryKey: ["chats"], queryFn: () => api.get<Conv[]>("/api/chat/conversations") });

  const { data: usage } = useQuery({ queryKey: ["chat-usage"], queryFn: () => api.get<Usage>("/api/chat/usage"), refetchInterval: 60_000 });
  useEffect(() => { cid ? localStorage.setItem(LAST, String(cid)) : localStorage.removeItem(LAST); }, [cid]);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy]);
  async function open(id: number) {
    try { const c = await api.get<{ messages: Msg[]; context_tokens: number; context_max: number; warn: boolean }>(`/api/chat/conversations/${id}`);
      setMsgs(c.messages); setCid(id); setFull(""); setCtx({ tokens: c.context_tokens, max: c.context_max, warn: c.warn }); }
    catch { setCid(null); setMsgs([]); }  // deleted or from another device
    setShowList(false);
  }
  useEffect(() => { if (cid) open(cid); /* eslint-disable-next-line */ }, []);
  const remove = useMutation({
    mutationFn: (id: number) => api.del(`/api/chat/conversations/${id}`),
    onSuccess: (_, id) => { if (id === cid) { setCid(null); setMsgs([]); } qc.invalidateQueries({ queryKey: ["chats"] }); },
  });
  const rename = useMutation({
    mutationFn: (v: { id: number; title: string }) => api.patch(`/api/chat/conversations/${v.id}`, { title: v.title }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["chats"] }),
  });

  async function send(q: string) {
    q = q.trim();
    if (!q || busy) return;
    setText(""); setBusy(true);
    setMsgs((m) => [...m, { role: "user", text: q }]);
    try {
      const r = await api.post<{ answer: string; conversation_id: number; context_tokens: number; context_max: number; warn: boolean }>("/api/chat", { message: q, conversation_id: cid });
      setCid(r.conversation_id); setCtx({ tokens: r.context_tokens, max: r.context_max, warn: r.warn });
      setMsgs((m) => [...m, { role: "assistant", text: r.answer || "(no answer)" }]);
      qc.invalidateQueries({ queryKey: ["chats"] });
    } catch (e) {
      if ((e as { code?: string }).code === "context_full") { setFull((e as Error).message); setMsgs((m) => m.slice(0, -1)); setText(q); }
      else setMsgs((m) => [...m, { role: "error", text: (e as Error).message }]);
    } finally { setBusy(false); qc.invalidateQueries({ queryKey: ["chat-usage"] }); }
  }

  return (
    <section style={{ maxWidth: 760 }}>
      <div className="row between"><h2>Ask about your money</h2>
        <div className="row">
          <button className="ghost" onClick={() => setShowList((v) => !v)}>History{convs.length ? ` (${convs.length})` : ""}</button>
          <button className="ghost" disabled={busy || (!cid && !msgs.length)} onClick={() => { setCid(null); setMsgs([]); setShowList(false); setCtx(null); setFull(""); }}>New chat</button>
        </div></div>
      {showList && (
        <div className="card" style={{ padding: 6, marginBottom: 10 }}>
          {!convs.length && <p className="muted small" style={{ margin: 8 }}>No saved chats yet. Chats are saved automatically and are only visible on this device.</p>}
          {convs.map((c) => (
            <div key={c.id} className="row between" style={{ padding: "6px 8px", borderRadius: 6, background: c.id === cid ? "var(--bg)" : undefined }}>
              <button className="ghost" style={{ textAlign: "left", flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} onClick={() => open(c.id)}>
                {c.title}<span className="muted small"> · {shortDate(c.updated_at.slice(0, 10))}</span></button>
              <button className="ghost" title="Rename" aria-label="Rename chat" onClick={() => { const t = prompt("Rename chat", c.title); if (t?.trim()) rename.mutate({ id: c.id, title: t.trim() }); }}>✎</button>
              <button className="ghost" title="Delete" aria-label="Delete chat" onClick={() => confirm(`Delete "${c.title}"?`) && remove.mutate(c.id)}>✕</button>
            </div>))}
        </div>)}
      {usage && Object.keys(usage.windows).length > 0 && (
        <p className="small" style={{ margin: "0 0 6px" }}>
          <span className="muted">Claude limit: </span>
          {Object.entries(usage.windows).map(([k, w]) => w.utilization == null || w.stale ? null :
            <span key={k} className={w.utilization * 100 >= usage.guard_pct ? "error" : w.utilization * 100 >= usage.guard_pct - 15 ? "warnc" : "muted"} style={{ marginRight: 10 }}>
              {LABEL[k]} {pctText(w.utilization)}</span>)}
          {Object.keys(usage.share ?? {}).length > 0
            ? <span className="muted">· your share: {Object.entries(usage.share).map(([k, v]) => `${LABEL[k]} ${v.pct_of_share}% used`).join(", ")}{Object.values(usage.share).some((v) => v.mode === "ceiling") ? " (estimated)" : ""}</span>
            : <span className="muted">· chat pauses at {usage.guard_pct}%</span>}</p>)}
      <p className="muted small">Answers come from Claude running on the Mac, looking at your live data. It can only read, never change anything. Chats are saved on the Mac and only shown on this device.</p>
      {ctx?.warn && !full && <p className="warnc small">This chat is getting long ({Math.round(ctx.tokens / 1000)}k of {Math.round(ctx.max / 1000)}k). New chats answer faster and use less of your Claude limit.{" "}
        <button type="button" className="ghost" onClick={() => { setCid(null); setMsgs([]); setCtx(null); }}>Start a new chat</button></p>}
      {full && <p className="error small">{full}{" "}<button type="button" onClick={() => { setCid(null); setMsgs([]); setCtx(null); setFull(""); }}>Start a new chat</button></p>}
      {!msgs.length && <div className="row" style={{ flexWrap: "wrap" }}>{SUGGESTIONS.map((s) => <button key={s} className="ghost" onClick={() => send(s)}>{s}</button>)}</div>}
      <div style={{ display: "flex", flexDirection: "column", gap: 10, margin: "12px 0" }}>
        {msgs.map((m, i) => (
          <div key={i} className="card" style={{ alignSelf: m.role === "user" ? "flex-end" : "flex-start", maxWidth: "90%",
            ...(m.role === "user" ? { background: "var(--accent, #2563eb)", color: "#fff" } : {}) }}>
            {m.role === "assistant" ? <Markdown text={m.text} /> : <span className={m.role === "error" ? "error" : ""}>{m.text}</span>}
          </div>))}
        {busy && <div className="card muted" style={{ alignSelf: "flex-start" }}>Looking at your numbers… (can take up to a minute)</div>}
        <div ref={end} />
      </div>
      <form className="row" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input style={{ flex: 1 }} value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask a question…" aria-label="Your question" maxLength={2000} />
        <button disabled={busy || !text.trim() || !!full}>Send</button>
      </form>
    </section>
  );
}
