import { useState } from "react";
import { api } from "../api";

export default function Login({ mode, onDone }: { mode: "login" | "setup"; onDone: () => void }) {
  const [code, setCode] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  if (mode === "setup") return <div className="add login">
    <h1>Cashflow</h1>
    <p>Phone access isn't turned on yet.</p>
    <p className="muted">On the Mac running Cashflow, open <strong>Settings</strong> and set a passcode for each person. Then reload this page.</p>
    <button className="go" onClick={() => location.reload()}>Reload</button>
  </div>;
  return (
    <form className="add login" onSubmit={async (e) => {
      e.preventDefault(); setBusy(true); setErr("");
      try { await api.post("/api/auth/login", { passcode: code }); onDone(); } catch (x) { setErr(String((x as Error).message)); setCode(""); }
      setBusy(false);
    }}>
      <h1>Cashflow</h1>
      <p className="muted">Enter your passcode. This device will stay signed in as you.</p>
      <input className="big-in pin" type="password" inputMode="numeric" autoComplete="current-password" autoFocus
        value={code} onChange={(e) => setCode(e.target.value)} aria-label="Passcode" placeholder="Passcode" />
      <button className="go" disabled={!code || busy}>{busy ? "Checking…" : "Unlock"}</button>
      {err && <p className="error center">{err}</p>}
    </form>
  );
}
