"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import LoanDocumentChecker from "./loan-checker";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const TOKEN_KEY = "loan-ops-token";
const LEGACY_TOKEN_KEY = "day1-token";

type Role = "admin" | "operator" | "viewer";
type CaseStatus = "open" | "in_progress" | "resolved" | "closed";
type Priority = "low" | "medium" | "high" | "critical";

type Health = {
  status: string;
  database: { kind: string; status: string };
  cache: { mode: string };
};

type Account = {
  id: string;
  email: string;
  role: Role;
  permissions: string[];
  tenant: { id: string; name: string };
  tenant_case_count: number;
};

type CaseItem = {
  id: string;
  tenant_id: string;
  title: string;
  workflow: string;
  status: CaseStatus;
  priority: Priority;
  description: string;
  created_by: string;
  created_at: string;
  updated_at: string;
};

type AuditItem = {
  id: string;
  actor_id: string;
  action: string;
  resource_type: string;
  resource_id: string;
  detail: string;
  created_at: string;
};

const DEMO_USERS: { label: string; email: string; password: string }[] = [
  { label: "Acme admin", email: "admin@acme.example", password: "admin123" },
  { label: "Acme operator", email: "operator@acme.example", password: "operator123" },
  { label: "Acme viewer", email: "viewer@acme.example", password: "viewer123" },
  { label: "Globex admin", email: "admin@globex.example", password: "admin123" },
  { label: "Globex operator", email: "operator@globex.example", password: "operator123" },
];

/**
 * Sample loan cases, created through the real API on first sign-in by a
 * write-capable role when the tenant has no loan cases yet. They are then
 * ordinary tenant-scoped cases: listed, updated, and deleted like any other.
 */
const SAMPLE_CASES: {
  title: string;
  borrower: string;
  amount: number;
  priority: Priority;
  status: CaseStatus;
}[] = [
  {
    title: "Home loan — income and identity verification",
    borrower: "Maya Patel",
    amount: 425000,
    priority: "high",
    status: "open",
  },
  {
    title: "Small business loan — document verification",
    borrower: "Jordan Lee",
    amount: 180000,
    priority: "medium",
    status: "in_progress",
  },
  {
    title: "Auto loan — employment verification",
    borrower: "Priya Nair",
    amount: 32500,
    priority: "low",
    status: "resolved",
  },
];

const STATUSES: CaseStatus[] = ["open", "in_progress", "resolved", "closed"];
const PRIORITIES: Priority[] = ["low", "medium", "high", "critical"];

/**
 * The case record has no borrower/amount columns yet, so loan details ride
 * in the description in a fixed format and are parsed back for display.
 * When the loan schema lands, only these two helpers change.
 */
function encodeLoanDetails(borrower: string, amount: number): string {
  return `Borrower: ${borrower} | Amount: ${amount}`;
}

function parseLoanDetails(description: string): { borrower: string; amount: number | null } {
  const match = description.match(/^Borrower: (.+?) \| Amount: ([\d.]+)$/);
  if (!match) return { borrower: "—", amount: null };
  return { borrower: match[1], amount: Number(match[2]) };
}

function formatMoney(amount: number | null): string {
  if (amount === null || Number.isNaN(amount)) return "—";
  return amount.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  });
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function humanize(value: string): string {
  return value.replace(/_/g, " ");
}

class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function api<T>(path: string, token: string | null, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, body?.error?.message ?? `Request failed (${res.status})`);
  }
  return body as T;
}

export default function LoanOperationsDashboard() {
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState("");

  const [token, setToken] = useState<string | null>(null);
  const [account, setAccount] = useState<Account | null>(null);
  const [cases, setCases] = useState<CaseItem[]>([]);
  const [audit, setAudit] = useState<AuditItem[] | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [busy, setBusy] = useState(false);
  const [rowBusy, setRowBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [email, setEmail] = useState(DEMO_USERS[1].email);
  const [password, setPassword] = useState(DEMO_USERS[1].password);

  const [title, setTitle] = useState("");
  const [borrower, setBorrower] = useState("");
  const [amount, setAmount] = useState("");
  const [priority, setPriority] = useState<Priority>("medium");
  const [statusFilter, setStatusFilter] = useState<"all" | CaseStatus>("all");

  const loadedTokenRef = useRef<string | null>(null);

  const role = account?.role;
  const canWrite = role === "admin" || role === "operator";
  const isAdmin = role === "admin";

  const clearSession = useCallback(() => {
    window.localStorage.removeItem(TOKEN_KEY);
    window.localStorage.removeItem(LEGACY_TOKEN_KEY);
    loadedTokenRef.current = null;
    setToken(null);
    setAccount(null);
    setCases([]);
    setAudit(null);
  }, []);

  const loadAudit = useCallback(async (t: string) => {
    const data = await api<{ items: AuditItem[] }>("/audit?limit=50", t);
    setAudit(data.items);
  }, []);

  const loadDashboard = useCallback(
    async (t: string) => {
      const [acct, caseData] = await Promise.all([
        api<Account>("/account", t),
        api<{ items: CaseItem[] }>("/cases?workflow=loan_verification&limit=100", t),
      ]);
      setAccount(acct);
      setCases(caseData.items);

      // Seed sample loan cases once per tenant (browser-side guard), only
      // through the API and only when a write-capable role finds none.
      const seedKey = `loan-ops-seeded:${acct.tenant.id}`;
      if (caseData.items.length > 0) {
        window.localStorage.setItem(seedKey, "1");
      } else if (
        (acct.role === "admin" || acct.role === "operator") &&
        !window.localStorage.getItem(seedKey)
      ) {
        window.localStorage.setItem(seedKey, "1");
        for (const sample of SAMPLE_CASES) {
          const created = await api<CaseItem>("/cases", t, {
            method: "POST",
            body: JSON.stringify({
              title: sample.title,
              workflow: "loan_verification",
              priority: sample.priority,
              description: encodeLoanDetails(sample.borrower, sample.amount),
            }),
          });
          if (sample.status !== "open") {
            await api(`/cases/${created.id}`, t, {
              method: "PATCH",
              body: JSON.stringify({ status: sample.status }),
            });
          }
        }
        const [freshAccount, freshCases] = await Promise.all([
          api<Account>("/account", t),
          api<{ items: CaseItem[] }>("/cases?workflow=loan_verification&limit=100", t),
        ]);
        setAccount(freshAccount);
        setCases(freshCases.items);
        setNotice("Sample loan cases loaded for this tenant.");
      }

      if (acct.role === "admin") {
        await loadAudit(t).catch(() => setAudit(null));
      }
    },
    [loadAudit],
  );

  const refresh = useCallback(
    async (t: string) => {
      const [acct, caseData] = await Promise.all([
        api<Account>("/account", t),
        api<{ items: CaseItem[] }>("/cases?workflow=loan_verification&limit=100", t),
      ]);
      setAccount(acct);
      setCases(caseData.items);
      if (acct.role === "admin") await loadAudit(t).catch(() => undefined);
    },
    [loadAudit],
  );

  useEffect(() => {
    api<Health>("/health", null)
      .then(setHealth)
      .catch((e) =>
        setHealthError(
          `Backend unreachable at ${API}: ${e instanceof Error ? e.message : "unknown error"}`,
        ),
      );
    const saved =
      window.localStorage.getItem(TOKEN_KEY) ?? window.localStorage.getItem(LEGACY_TOKEN_KEY);
    if (saved) {
      setToken(saved);
    } else {
      setCheckingSession(false);
    }
  }, []);

  useEffect(() => {
    if (!token || loadedTokenRef.current === token) return;
    loadedTokenRef.current = token;
    setCheckingSession(true);
    loadDashboard(token)
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          clearSession();
          setNotice("Session is no longer valid. Please sign in again.");
        } else {
          setError(err instanceof Error ? err.message : "Failed to load dashboard");
        }
      })
      .finally(() => setCheckingSession(false));
  }, [token, loadDashboard, clearSession]);

  async function login(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const data = await api<{ access_token: string }>("/auth/login", null, {
        method: "POST",
        body: JSON.stringify({ email: email.trim(), password }),
      });
      window.localStorage.setItem(TOKEN_KEY, data.access_token);
      loadedTokenRef.current = null;
      setToken(data.access_token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    if (!token) return;
    setBusy(true);
    setError("");
    let message = "Signed out. Session revoked on the server.";
    try {
      // Revoke server-side first; the same token is rejected afterwards
      // even though its signature and expiry are still valid.
      await api("/auth/logout", token, { method: "POST" });
    } catch (err) {
      message = `Signed out locally. Server revocation failed: ${
        err instanceof Error ? err.message : "unknown error"
      }`;
    } finally {
      clearSession();
      setNotice(message);
      setBusy(false);
    }
  }

  async function createCase(e: React.FormEvent) {
    e.preventDefault();
    if (!token || !canWrite) return;
    const amountValue = Number(amount);
    if (!title.trim() || !borrower.trim() || !(amountValue > 0)) {
      setError("Title, borrower, and an amount greater than 0 are required.");
      return;
    }
    setError("");
    setNotice("");
    setBusy(true);
    try {
      await api("/cases", token, {
        method: "POST",
        body: JSON.stringify({
          title: title.trim(),
          workflow: "loan_verification",
          priority,
          description: encodeLoanDetails(borrower.trim(), amountValue),
        }),
      });
      setTitle("");
      setBorrower("");
      setAmount("");
      setPriority("medium");
      await refresh(token);
      setNotice("Loan case created.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function updateStatus(caseId: string, status: CaseStatus) {
    if (!token || !canWrite) return;
    setError("");
    setRowBusy(caseId);
    try {
      await api(`/cases/${caseId}`, token, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      await refresh(token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Status update failed");
    } finally {
      setRowBusy(null);
    }
  }

  async function deleteCase(item: CaseItem) {
    if (!token || !isAdmin) return;
    if (!window.confirm(`Delete loan case "${item.title}"? This cannot be undone.`)) return;
    setError("");
    setRowBusy(item.id);
    try {
      await api(`/cases/${item.id}`, token, { method: "DELETE" });
      await refresh(token);
      setNotice("Loan case deleted.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setRowBusy(null);
    }
  }

  const visibleCases = useMemo(
    () => (statusFilter === "all" ? cases : cases.filter((c) => c.status === statusFilter)),
    [cases, statusFilter],
  );

  const stats = useMemo(() => {
    const pipeline = cases.reduce(
      (sum, c) => sum + (parseLoanDetails(c.description).amount ?? 0),
      0,
    );
    return {
      total: cases.length,
      open: cases.filter((c) => c.status === "open").length,
      inProgress: cases.filter((c) => c.status === "in_progress").length,
      done: cases.filter((c) => c.status === "resolved" || c.status === "closed").length,
      pipeline,
    };
  }, [cases]);

  const healthBadge = healthError ? (
    <span className="badge badge-danger">API unreachable</span>
  ) : health ? (
    <span className={`badge ${health.status === "ok" ? "badge-ok" : "badge-warn"}`}>
      API {health.status} · {health.database.kind} · cache {health.cache.mode}
    </span>
  ) : (
    <span className="badge">Checking API…</span>
  );

  if (!account) {
    return (
      <main className="login-shell">
        <section className="login-hero">
          <p className="eyebrow">Enterprise AI Operations Platform</p>
          <h1>Loan Operations</h1>
          <p className="sub">
            Lender workspace for loan verification cases. Your tenant, role, and account come from
            the verified session — never from anything typed into the browser.
          </p>
          <div className="row">{healthBadge}</div>
          {healthError && <p className="error">{healthError}</p>}
          <ul className="hero-points">
            <li>Viewer: read-only access to tenant loan cases</li>
            <li>Operator: create cases and update status</li>
            <li>Admin: delete cases and view the audit log</li>
          </ul>
        </section>

        <section className="card login-card">
          <h2>Lender sign in</h2>
          <p className="muted">Demo users for local development. Pick one to fill the form.</p>
          <div className="demo-users">
            {DEMO_USERS.map((u) => (
              <button
                key={u.email}
                type="button"
                className="chip"
                onClick={() => {
                  setEmail(u.email);
                  setPassword(u.password);
                }}
              >
                {u.label}
              </button>
            ))}
          </div>
          <form onSubmit={login}>
            <label htmlFor="email">Email</label>
            <input
              id="email"
              type="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
            <button type="submit" className="primary block" disabled={busy || checkingSession}>
              {checkingSession ? "Checking session…" : busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
          <p className="mono muted">
            admin@acme.example / admin123 · operator@acme.example / operator123 ·
            viewer@acme.example / viewer123
          </p>
          {notice && <p className="notice">{notice}</p>}
          {error && <p className="error">{error}</p>}
        </section>
      </main>
    );
  }

  return (
    <main>
      <header className="topbar">
        <div>
          <p className="eyebrow">Enterprise AI Operations Platform</p>
          <h1>Loan Operations</h1>
          <p className="sub">
            {account.tenant.name} · loan verification queue
          </p>
        </div>
        <div className="header-account">
          <div className="row">
            <span className="badge badge-tenant">Tenant: {account.tenant.id}</span>
            <span className={`badge badge-role-${account.role}`}>Role: {account.role}</span>
            {healthBadge}
          </div>
          <div className="row">
            <span className="muted">
              {account.email} · {account.id}
            </span>
            <button type="button" className="secondary" onClick={logout} disabled={busy}>
              {busy ? "Signing out…" : "Log out"}
            </button>
          </div>
        </div>
      </header>

      {notice && <p className="notice">{notice}</p>}
      {error && <p className="error">{error}</p>}
      {healthError && <p className="error">{healthError}</p>}

      <section className="stats" aria-label="Loan case summary">
        <div className="stat">
          <span className="stat-value">{stats.total}</span>
          <span className="stat-label">Loan cases</span>
        </div>
        <div className="stat">
          <span className="stat-value">{stats.open}</span>
          <span className="stat-label">Open</span>
        </div>
        <div className="stat">
          <span className="stat-value">{stats.inProgress}</span>
          <span className="stat-label">In progress</span>
        </div>
        <div className="stat">
          <span className="stat-value">{stats.done}</span>
          <span className="stat-label">Resolved / closed</span>
        </div>
        <div className="stat">
          <span className="stat-value">{formatMoney(stats.pipeline)}</span>
          <span className="stat-label">Pipeline amount</span>
        </div>
      </section>

      {token && (
        <LoanDocumentChecker token={token} canWrite={account.role !== "viewer"} />
      )}

      <div className="grid">
        <section className="card">
          <h2>Account</h2>
          <p className="muted">
            From <span className="mono">GET /account</span>, derived from the verified session.
            There is no customer ID to edit.
          </p>
          <dl className="account-list">
            <div>
              <dt>Account ID</dt>
              <dd className="mono">{account.id}</dd>
            </div>
            <div>
              <dt>Email</dt>
              <dd>{account.email}</dd>
            </div>
            <div>
              <dt>Role</dt>
              <dd>
                <span className={`badge badge-role-${account.role}`}>{account.role}</span>
              </dd>
            </div>
            <div>
              <dt>Permissions</dt>
              <dd className="row">
                {account.permissions.map((p) => (
                  <span key={p} className="badge">
                    {p}
                  </span>
                ))}
              </dd>
            </div>
            <div>
              <dt>Tenant</dt>
              <dd>
                {account.tenant.name} <span className="mono muted">({account.tenant.id})</span>
              </dd>
            </div>
            <div>
              <dt>Cases in tenant</dt>
              <dd>{account.tenant_case_count} across all workflows</dd>
            </div>
          </dl>
          {role === "viewer" && (
            <p className="notice">Viewer access is read-only. Create, update, and delete are disabled.</p>
          )}
          {role === "operator" && (
            <p className="muted">Operator access: create loan cases and update status. Delete and audit are admin-only.</p>
          )}
          {isAdmin && (
            <p className="muted">Admin access: full case control, including delete and the audit log below.</p>
          )}
        </section>

        <section className="card">
          <div className="card-head">
            <h2>New loan case</h2>
            <span className="badge">workflow: loan_verification</span>
          </div>
          <form onSubmit={createCase}>
            <label htmlFor="title">Title</label>
            <input
              id="title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Home loan — income verification"
              required
              minLength={3}
              disabled={!canWrite || busy}
            />
            <div className="form-row">
              <div>
                <label htmlFor="borrower">Borrower</label>
                <input
                  id="borrower"
                  value={borrower}
                  onChange={(e) => setBorrower(e.target.value)}
                  placeholder="Borrower name"
                  required
                  disabled={!canWrite || busy}
                />
              </div>
              <div>
                <label htmlFor="amount">Amount (USD)</label>
                <input
                  id="amount"
                  type="number"
                  min="1"
                  step="any"
                  inputMode="decimal"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  placeholder="250000"
                  required
                  disabled={!canWrite || busy}
                />
              </div>
              <div>
                <label htmlFor="priority">Priority</label>
                <select
                  id="priority"
                  value={priority}
                  onChange={(e) => setPriority(e.target.value as Priority)}
                  disabled={!canWrite || busy}
                >
                  {PRIORITIES.map((p) => (
                    <option key={p} value={p}>
                      {humanize(p)}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <button type="submit" className="primary" disabled={!canWrite || busy}>
              {busy ? "Working…" : "Create loan case"}
            </button>
            {!canWrite && <span className="badge badge-warn">viewer is read-only</span>}
          </form>
        </section>
      </div>

      <section className="card">
        <div className="card-head">
          <h2>
            Loan cases in {account.tenant.name} ({visibleCases.length}
            {statusFilter !== "all" ? ` of ${cases.length}` : ""})
          </h2>
          <div className="row">
            <label className="inline-label" htmlFor="status-filter">
              Status
            </label>
            <select
              id="status-filter"
              className="compact"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as "all" | CaseStatus)}
            >
              <option value="all">All</option>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {humanize(s)}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="secondary"
              disabled={busy || !token}
              onClick={() => {
                if (!token) return;
                setBusy(true);
                refresh(token)
                  .catch((err) =>
                    setError(err instanceof Error ? err.message : "Refresh failed"),
                  )
                  .finally(() => setBusy(false));
              }}
            >
              Refresh
            </button>
          </div>
        </div>

        {visibleCases.length === 0 ? (
          <p className="muted">
            {cases.length === 0
              ? canWrite
                ? "No loan cases yet. Create the first one above — it will only ever be visible inside your tenant."
                : "No loan cases yet in this tenant. An operator or admin can create the first one."
              : "No loan cases with this status."}
          </p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Borrower</th>
                  <th>Amount</th>
                  <th>Status</th>
                  <th>Priority</th>
                  <th>Created</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {visibleCases.map((item) => {
                  const loan = parseLoanDetails(item.description);
                  const rowDisabled = rowBusy === item.id || busy;
                  return (
                    <tr key={item.id}>
                      <td>
                        <strong>{item.title}</strong>
                        <div className="mono muted small">{item.id}</div>
                      </td>
                      <td>{loan.borrower}</td>
                      <td>{formatMoney(loan.amount)}</td>
                      <td>
                        <span className={`badge badge-status-${item.status}`}>
                          {humanize(item.status)}
                        </span>
                      </td>
                      <td>
                        <span className={`badge badge-priority-${item.priority}`}>
                          {item.priority}
                        </span>
                      </td>
                      <td className="muted">{formatDate(item.created_at)}</td>
                      <td>
                        {canWrite ? (
                          <div className="row">
                            <select
                              className="compact"
                              aria-label={`Update status for ${item.title}`}
                              value={item.status}
                              disabled={rowDisabled}
                              onChange={(e) =>
                                updateStatus(item.id, e.target.value as CaseStatus)
                              }
                            >
                              {STATUSES.map((s) => (
                                <option key={s} value={s}>
                                  {humanize(s)}
                                </option>
                              ))}
                            </select>
                            {isAdmin && (
                              <button
                                type="button"
                                className="danger"
                                disabled={rowDisabled}
                                onClick={() => deleteCase(item)}
                              >
                                Delete
                              </button>
                            )}
                          </div>
                        ) : (
                          <span className="muted">Read-only</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {isAdmin && (
        <section className="card">
          <div className="card-head">
            <h2>Audit log</h2>
            <button
              type="button"
              className="secondary"
              disabled={busy || !token}
              onClick={() => {
                if (!token) return;
                setBusy(true);
                loadAudit(token)
                  .catch((err) =>
                    setError(err instanceof Error ? err.message : "Audit load failed"),
                  )
                  .finally(() => setBusy(false));
              }}
            >
              Refresh audit
            </button>
          </div>
          <p className="muted">
            Tenant-scoped record of logins, logouts, case writes, and denied attempts. Admin-only.
          </p>
          {!audit || audit.length === 0 ? (
            <p className="muted">No audit entries yet.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Action</th>
                    <th>Actor</th>
                    <th>Resource</th>
                    <th>Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {audit.map((entry) => (
                    <tr key={entry.id}>
                      <td className="muted">{formatDate(entry.created_at)}</td>
                      <td>
                        <span className="badge">{entry.action}</span>
                      </td>
                      <td className="mono small">{entry.actor_id}</td>
                      <td className="mono small">
                        {entry.resource_type}
                        {entry.resource_id ? ` · ${entry.resource_id}` : ""}
                      </td>
                      <td>{entry.detail || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </main>
  );
}
