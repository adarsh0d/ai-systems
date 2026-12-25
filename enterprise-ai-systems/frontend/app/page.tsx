"use client";

import { useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type Health = {
  status: string;
  database: { kind: string; status: string };
  cache: { mode: string };
  llm_gateway: { status: string };
};
type User = { id: string; email: string; role: string; tenant_id: string };
type CaseItem = {
  id: string;
  title: string;
  workflow: string;
  status: string;
  priority: string;
  tenant_id: string;
};

async function api<T>(path: string, token: string | null, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers ?? {}),
    },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body?.error?.message ?? `Request failed (${res.status})`);
  }
  return body as T;
}

export default function Dashboard() {
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [email, setEmail] = useState("operator@acme.example");
  const [password, setPassword] = useState("operator123");
  const [cases, setCases] = useState<CaseItem[]>([]);
  const [title, setTitle] = useState("");
  const [workflow, setWorkflow] = useState("invoice");
  const [error, setError] = useState("");

  useEffect(() => {
    api<Health>("/health", null)
      .then(setHealth)
      .catch((e) => setHealthError(`Backend unreachable at ${API}: ${e.message}`));
    const saved = window.localStorage.getItem("day1-token");
    if (saved) setToken(saved);
  }, []);

  const loadCases = useCallback(async (t: string) => {
    const data = await api<{ items: CaseItem[] }>("/cases", t);
    setCases(data.items);
  }, []);

  useEffect(() => {
    if (!token) return;
    api<{ email: string; role: string; tenant: { id: string } }>("/auth/me", token)
      .then((me) =>
        setUser({ id: "", email: me.email, role: me.role, tenant_id: me.tenant.id }),
      )
      .then(() => loadCases(token))
      .catch(() => {
        window.localStorage.removeItem("day1-token");
        setToken(null);
        setUser(null);
      });
  }, [token, loadCases]);

  async function login(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    try {
      const data = await api<{ access_token: string; user: User }>("/auth/login", null, {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      window.localStorage.setItem("day1-token", data.access_token);
      setUser(data.user);
      setToken(data.access_token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    }
  }

  async function createCase(e: React.FormEvent) {
    e.preventDefault();
    if (!token) return;
    setError("");
    try {
      await api("/cases", token, {
        method: "POST",
        body: JSON.stringify({ title, workflow }),
      });
      setTitle("");
      await loadCases(token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    }
  }

  function logout() {
    window.localStorage.removeItem("day1-token");
    setToken(null);
    setUser(null);
    setCases([]);
  }

  return (
    <main>
      <h1>Enterprise AI Operations Platform</h1>
      <p className="sub">Day 1 — multi-tenant foundation. No model is configured yet, by design.</p>

      <section className="card">
        <h2>Platform health</h2>
        {healthError && <p className="error">{healthError}</p>}
        {health && (
          <div className="row">
            <span className={`badge ${health.status === "ok" ? "ok" : "warn"}`}>
              API {health.status}
            </span>
            <span className="badge">database: {health.database.kind}</span>
            <span className="badge">cache: {health.cache.mode}</span>
            <span className="badge warn">LLM gateway: {health.llm_gateway.status}</span>
          </div>
        )}
      </section>

      {!user ? (
        <section className="card">
          <h2>Sign in (demo users)</h2>
          <form onSubmit={login}>
            <label htmlFor="email">Email</label>
            <input id="email" value={email} onChange={(e) => setEmail(e.target.value)} />
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <button type="submit">Sign in</button>
          </form>
          <p className="mono">
            admin@acme.example/admin123 · operator@acme.example/operator123 ·
            viewer@acme.example/viewer123 · admin@globex.example/admin123
          </p>
          {error && <p className="error">{error}</p>}
        </section>
      ) : (
        <>
          <section className="card">
            <div className="row">
              <strong>{user.email}</strong>
              <span className="badge">tenant: {user.tenant_id}</span>
              <span className="badge">role: {user.role}</span>
              <button className="secondary" onClick={logout}>
                Sign out
              </button>
            </div>
          </section>

          <section className="card">
            <h2>Create case</h2>
            <form onSubmit={createCase}>
              <label htmlFor="title">Title</label>
              <input
                id="title"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Invoice INV-1001 needs review"
                required
                minLength={3}
              />
              <label htmlFor="workflow">Workflow</label>
              <select id="workflow" value={workflow} onChange={(e) => setWorkflow(e.target.value)}>
                <option value="invoice">Invoice processing</option>
                <option value="reconciliation">Reconciliation</option>
                <option value="support_order">Support / order</option>
                <option value="loan_verification">Loan / document verification</option>
              </select>
              <button type="submit" disabled={user.role === "viewer"}>
                Create case
              </button>
              {user.role === "viewer" && <span className="badge warn">viewer is read-only</span>}
            </form>
            {error && <p className="error">{error}</p>}
          </section>

          <section className="card">
            <h2>Cases in your tenant ({cases.length})</h2>
            {cases.length === 0 ? (
              <p>No cases yet. Create one above — it will only ever be visible inside your tenant.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Title</th>
                    <th>Workflow</th>
                    <th>Status</th>
                    <th>Priority</th>
                  </tr>
                </thead>
                <tbody>
                  {cases.map((c) => (
                    <tr key={c.id}>
                      <td>{c.title}</td>
                      <td>{c.workflow}</td>
                      <td>{c.status}</td>
                      <td>{c.priority}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </>
      )}
    </main>
  );
}
