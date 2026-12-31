import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Auth } from "../api";

function Passcode({ who, name, st }: { who: "p1" | "p2"; name: string; st: Auth }) {
  const qc = useQueryClient();
  const [code, setCode] = useState(""), [again, setAgain] = useState("");
  const isSet = st.passcodes[who];
  const save = useMutation({ mutationFn: (p: string | null) => api.put("/api/auth/passcode", { passcode: p, who }),
    onSuccess: () => { setCode(""); setAgain(""); qc.invalidateQueries({ queryKey: ["auth"] }); } });
  const mismatch = again !== "" && code !== again;
  const canChange = st.local || st.who === who;
  return (
    <div style={{ marginBottom: 18 }}>
      <h3 style={{ margin: "0 0 4px" }}>{name}'s passcode</h3>
      <p className={isSet ? "pos small" : "warn small"} style={{ margin: "0 0 6px" }}>{isSet ? `✓ Set. Entering it signs a device in as ${name}.` : `Not set. ${name} can't sign in from a phone yet.`}</p>
      {canChange ? <>
        <form className="row" onSubmit={(e) => { e.preventDefault(); if (code.length >= 4 && !mismatch) save.mutate(code); }}>
          <input type="password" placeholder={isSet ? "New passcode" : "Passcode (4+ characters)"} value={code} onChange={(e) => setCode(e.target.value)} autoComplete="new-password" />
          <input type="password" placeholder="Again" value={again} onChange={(e) => setAgain(e.target.value)} autoComplete="new-password" />
          <button disabled={code.length < 4 || code !== again || save.isPending}>{isSet ? "Change" : "Set passcode"}</button>
        </form>
        {mismatch && <p className="error small">Passcodes don't match.</p>}
        {save.error && <p className="error small">{String(save.error.message)}</p>}
        {save.isSuccess && <p className="pos small">Saved.{isSet ? ` ${name}'s other devices will need the new passcode.` : ""}</p>}
        {isSet && st.local && <button className="ghost" onClick={() => confirm(`Remove ${name}'s passcode? Their phones will be blocked.`) && save.mutate(null)}>Remove</button>}
      </> : <p className="muted small">Only {name} (or the Mac) can change this.</p>}
    </div>
  );
}

export default function Settings() {
  const qc = useQueryClient();
  const { data: st } = useQuery({ queryKey: ["auth"], queryFn: () => api.get<Auth>("/api/auth/status") });
  const [names, setNames] = useState<{ p1: string; p2: string } | null>(null);
  const saveNames = useMutation({ mutationFn: (b: { p1: string; p2: string }) => api.put("/api/auth/people", b),
    onSuccess: () => { setNames(null); qc.invalidateQueries(); } });
  if (!st) return null;
  const n = names ?? st.people;
  return (
    <>
      <h1>Settings</h1>
      <section className="card" style={{ maxWidth: 560 }}>
        <h2 style={{ marginTop: 0 }}>People & phone access</h2>
        <p className="muted small">Each person has their own passcode, and the passcode decides who is signed in. The Mac itself is always the first person and never needs one.
          On the other person's accounts (set under <strong>Accounts → Belongs to</strong>) you only see date, amount, category and balance — never payee, memo or the account's own name. The chatbot follows the same rule.</p>
        {st.local ? <div className="row" style={{ marginBottom: 14 }}>
          <label>First person (this Mac)<input value={n.p1} onChange={(e) => setNames({ ...n, p1: e.target.value })} maxLength={30} /></label>
          <label>Second person<input value={n.p2} onChange={(e) => setNames({ ...n, p2: e.target.value })} maxLength={30} /></label>
          <button disabled={!names || !n.p1.trim() || !n.p2.trim() || saveNames.isPending} onClick={() => saveNames.mutate(n)}>Save names</button>
        </div> : <p className="small">Signed in as <strong>{st.who ? st.people[st.who] : "?"}</strong>.</p>}
        <Passcode who="p1" name={st.people.p1} st={st} />
        <Passcode who="p2" name={st.people.p2} st={st} />
        <p className="muted small">Each phone stays signed in for a year; changing someone's passcode signs out only that person's devices. 5 wrong tries locks a device out for 5 minutes.
          Use 6+ digits, since anyone on your Wi-Fi could keep guessing. Two people can't share the same passcode. Plain HTTP is fine at home; don't expose port 8000 to the internet.
          Anyone using the Mac's own browser is treated as the first person.</p>
      </section>
    </>
  );
}
