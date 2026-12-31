import { useEffect, useState } from "react";
import Accounts from "./pages/Accounts";
import Transactions from "./pages/Transactions";
import Categories from "./pages/Categories";
import Dashboard from "./pages/Dashboard";
import Plan from "./pages/Plan";
import Rules from "./pages/Rules";
import Banks from "./pages/Banks";
import Import from "./pages/Import";
import Budget from "./pages/Budget";
import NetWorth from "./pages/NetWorth";
import AI from "./pages/AI";
import Chat from "./pages/Chat";
import Usage from "./pages/Usage";
import Goals from "./pages/Goals";
import Trends from "./pages/Trends";
import Add from "./pages/Add";
import Settings from "./pages/Settings";
import Login from "./pages/Login";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Auth } from "./api";

const TABS = { "+ Add": Add, Dashboard, Chat, Plan, Goals, Budget, Trends, "Net worth": NetWorth, Transactions, Import, Banks, Rules, AI, Usage, Accounts, Categories, Settings } as const;
type Tab = keyof typeof TABS;

export default function App() {
  const fromHash = (): Tab => { let h = decodeURIComponent(location.hash.slice(1)); if (h === "Add") h = "+ Add"; return (h in TABS ? h : "Dashboard") as Tab; };
  const [tab, setTab] = useState<Tab>(fromHash);
  useEffect(() => {
    const on = () => setTab(fromHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const qc = useQueryClient();
  const { data: auth } = useQuery({ queryKey: ["auth"], queryFn: () => api.get<Auth>("/api/auth/status") });
  const [need, setNeed] = useState<"" | "login" | "setup">("");
  useEffect(() => {
    const on = (e: Event) => setNeed((e as CustomEvent).detail);
    window.addEventListener("cf-auth", on);
    return () => window.removeEventListener("cf-auth", on);
  }, []);
  const mode = need || (auth && !auth.authed ? (auth.passcode_set ? "login" : "setup") : "");
  if (!auth) return null;
  if (mode) return <main><Login mode={mode} onDone={() => { setNeed(""); qc.resetQueries(); }} /></main>;
  const Page = TABS[tab];
  return (
    <div className="app">
      <nav className={tab === "+ Add" ? "slim" : ""}>
        <strong className="brand" title={auth?.who ? `Signed in as ${auth.people[auth.who]}` : ""}>Cashflow{auth?.who && !auth.local ? <span className="muted small"> · {auth.people[auth.who]}</span> : null}</strong>
        {(Object.keys(TABS) as Tab[]).map((t) => (
          <button key={t} className={t === tab ? "active" : ""} onClick={() => { location.hash = t === "+ Add" ? "Add" : t; }}>{t}</button>
        ))}
      </nav>
      <main><Page /></main>
    </div>
  );
}
