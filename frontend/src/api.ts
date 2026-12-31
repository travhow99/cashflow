export type AccountType = "checking" | "savings" | "credit" | "cash" | "loan" | "investment";
export type Role = "spendable" | "reserve" | "none";

export interface Account {
  id: number; name: string; type: AccountType; role: Role; institution: string | null;
  opening_balance_cents: number; opening_date: string | null; min_buffer_cents: number;
  statement_close_day: number | null; payment_due_day: number | null; pay_from_account_id: number | null; is_archived: boolean; owner: "p1" | "p2" | null;
  balance_cents: number; posted_balance_cents: number;
}
export interface Auth { local: boolean; passcode_set: boolean; authed: boolean; who: "p1" | "p2" | null; people: { p1: string; p2: string }; passcodes: { p1: boolean; p2: boolean } }
export interface Category { id: number; name: string; group: string | null; kind: "expense" | "income"; is_discretionary: boolean }
export interface Split { id?: number; category_id: number | null; amount_cents: number; memo?: string | null }
export interface Txn {
  id: number; account_id: number; date: string; amount_cents: number; payee: string; memo: string | null;
  type: "income" | "expense" | "transfer" | "refund"; status: "pending" | "posted" | "scheduled";
  transfer_group_id: string | null; source: string; review_of_id: number | null; splits: Split[]; tags: { id: number; name: string }[];
}

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const r = await fetch(url, {
    method, headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let msg = r.statusText, code = "";
    try {
      const j = await r.json();
      code = j.code ?? "";
      if (r.status === 401 && j.auth) window.dispatchEvent(new CustomEvent("cf-auth", { detail: j.auth }));
      msg = typeof j.detail === "string" ? j.detail : j.detail?.map((d: any) => d.msg).join("; ") ?? msg;
    } catch { /* not json */ }
    throw Object.assign(new Error(msg), { code });
  }
  return r.status === 204 ? (undefined as T) : r.json();
}

export const api = {
  get: <T,>(u: string) => req<T>("GET", u),
  post: <T,>(u: string, b: unknown) => req<T>("POST", u, b),
  put: <T,>(u: string, b: unknown) => req<T>("PUT", u, b),
  patch: <T,>(u: string, b: unknown) => req<T>("PATCH", u, b),
  del: (u: string) => req<void>("DELETE", u),
};

export const fmt = (cents: number) =>
  (cents / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });

/** "12.34" -> 1234. Returns NaN for junk. */
export const toCents = (s: string) => Math.round(parseFloat(s.replace(/[$,\s]/g, "")) * 100);

export const today = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD local

export const qs = (o: Record<string, unknown>) =>
  new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null && v !== false)
    .map(([k, v]) => [k, String(v)])).toString();

export type Frequency = "once" | "weekly" | "biweekly" | "semimonthly" | "monthly" | "quarterly" | "yearly" | "custom_days";
export interface Recurrence {
  frequency: Frequency; anchor_date: string; day1: number | null; day2: number | null; interval_days: number | null;
  adjust: "before" | "after" | "none"; end_date: string | null; match_payee: string | null; active: boolean;
}
export interface Income extends Recurrence { id: number; name: string; owner: string | null; account_id: number; amount_cents: number; estimate: "fixed" | "conservative" | "average"; category_id: number | null; next_dates: string[]; estimate_cents: number }
export interface Bill extends Recurrence { id: number; name: string; account_id: number; amount_cents: number; kind: "fixed" | "variable"; category_id: number | null; next_dates: string[]; estimate_cents: number }
export interface BillSuggestion {
  key: string; name: string; account_id: number; frequency: Frequency; day1: number | null; anchor_date: string;
  amount_cents: number; kind: "fixed" | "variable"; match_payee: string; category_id: number | null; occurrences: number;
  last_date: string; next_date: string | null; confidence: number; stale: boolean;
  samples: { date: string; amount_cents: number; payee: string }[];
}
export interface Bucket { id: number; name: string; account_id: number; allocated_cents: number; target_cents: number | null }

export interface FEvent { date: string; account_id: number; amount_cents: number; label: string; kind: string; estimated: boolean }
export interface FAlert { kind: string; severity: "danger" | "warn" | "info"; message: string; date: string | null; amount_cents: number | null; suggest_from_account_id: number | null }
export interface Forecast {
  today: string; paydays: string[]; horizon_end: string; spendable_now_cents: number; buffer_cents: number; reserved_cents?: number;
  after_bills_cents: number; safe_to_spend_cents: number; daily_allowance_cents: number;
  days: { date: string; total_cents: number; accounts: Record<string, number>; events: FEvent[] }[];
  periods: { start: string; end: string; income_cents: number; bills_cents: number; low_cents: number; events: FEvent[] }[];
  alerts: FAlert[];
}

export const shortDate = (iso: string) =>
  new Date(iso + "T00:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });

export interface Rule {
  id: number; priority: number; active: boolean; match_type: "contains" | "exact" | "regex"; pattern: string;
  account_id: number | null; direction: "any" | "in" | "out"; min_cents: number | null; max_cents: number | null;
  category_id: number | null; set_type: string | null; rename_payee: string | null; add_tag: string | null; hits: number;
}

/** "TRADER JOE'S #552 PORTLAND OR" -> "TRADER JOE'S": drop store numbers / trailing ids for a reusable rule. */
export const payeePattern = (payee: string) => {
  const words = payee.trim().split(/\s+/);
  const cut = words.findIndex((w, i) => i > 0 && /\d|#/.test(w));
  return (cut > 0 ? words.slice(0, cut) : words).join(" ");
};

export interface RemoteAccount {
  id: number; remote_id: string; name: string; org_name: string | null; currency: string | null;
  balance_cents: number | null; available_cents: number | null; balance_date: string | null;
  account_id: number | null; ignored: boolean; synced_through: string | null; suggested_type: AccountType;
}
export interface SyncRun { id: number; started_at: string; finished_at: string | null; status: string; added: number; updated: number; matched: number; removed: number; flagged: number; message: string | null }
export interface Connection {
  id: number; label: string; sync_every_hours: number; history_days: number; last_sync_at: string | null;
  last_status: string | null; last_message: string | null; accounts: RemoteAccount[]; runs: SyncRun[];
}
export const ago = (iso: string | null) => {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
};

export interface ImportMapping { date: string | null; date_format: string | null; amount: string | null; debit: string | null; credit: string | null; payee: string | null; memo: string | null; account: string | null; category: string | null; direction: string | null; flip_sign: boolean; skip_rows: number }
export interface ImportPreview {
  format: "csv" | "ofx"; columns: string[]; sample: string[][]; mapping: ImportMapping | null;
  profile: { id: number; name: string } | null; account_id: number | null; flip_suggested: boolean;
  date_range: [string, string] | null; balance_cents: number | null; balance_date: string | null; account_hint: string | null;
  counts: Record<string, number>; multi_account: boolean;
  accounts: { name: string; rows: number; skip: boolean; account_id: number | null; type: string; date_range: [string, string]; net_cents: number }[];
  categories: { in_file: number; new: string[]; transfers: number };
  rows: { line: number; date: string | null; amount_cents: number | null; payee: string; memo: string | null; account: string | null; category: string | null; error: string | null; outcome: string | null }[];
}

export interface BudgetRow { category_id: number; name: string; group: string | null; kind: "expense" | "income"; is_discretionary: boolean;
  monthly_cents: number | null; planned_cents: number | null; actual_cents: number; remaining_cents: number | null; avg_monthly_cents: number }
export interface BudgetReport { start: string; end: string; label: string; month_factor: number; pace: number; rows: BudgetRow[];
  uncategorized: { out_cents: number; in_cents: number };
  totals: { income_cents: number; spent_cents: number; net_cents: number; planned_spend_cents: number; planned_income_cents: number } }
export interface NetWorth { start: string; end: string; interval: string;
  points: { date: string; assets_cents: number; liabilities_cents: number; net_cents: number; accounts: Record<string, number> }[];
  accounts: { id: number; name: string; type: string; is_archived: boolean; liability: boolean }[] }
