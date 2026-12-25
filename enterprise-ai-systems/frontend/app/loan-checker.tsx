"use client";

import { useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type Flag = { code: string; severity: string; message: string };
type Doc = {
  doc_type: string; filename: string; status: string; extractor: string;
  extracted: { full_name?: string; monthly_income?: number;
               bank_monthly_credit?: number; confidence?: number } | null;
};
type Application = {
  id: string; applicant_name: string; declared_monthly_income: number;
  loan_amount: number; status: string; documents: Doc[];
  missing_documents: string[];
};
type Review = { review_id: string; applicant_name: string; flags: Flag[] };

const SAMPLES: Record<string, string> = {
  payslip:
    "Employee: Priya S. Verma\nEmployer: Northwind Health\nMonthly Gross: $6,500\nPay Date: 2026-12-01",
  id: "Full Name: Priya Sharma\nDate: 2026-01-15",
  bank_statement:
    "Account Holder: Priya Sharma\nAccount Number: 123456789\nTotal Credits: $6,450\nStatement Date: 2026-12-05",
};
const DOC_LABELS: Record<string, string> = {
  payslip: "Payslip", id: "Government ID", bank_statement: "Bank statement",
};

async function call<T>(path: string, token: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body?.error?.message ?? `Request failed (${res.status})`);
  return body as T;
}

export default function LoanDocumentChecker({ token, canWrite }: {
  token: string; canWrite: boolean;
}) {
  const [applications, setApplications] = useState<Application[]>([]);
  const [queue, setQueue] = useState<Review[]>([]);
  const [selected, setSelected] = useState<string>("");
  const [flags, setFlags] = useState<Flag[]>([]);
  const [name, setName] = useState("Priya Sharma");
  const [income, setIncome] = useState("9000");
  const [amount, setAmount] = useState("320000");
  const [texts, setTexts] = useState<Record<string, string>>(SAMPLES);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    const [apps, reviews] = await Promise.all([
      call<{ items: Application[] }>("/loan/applications", token),
      call<{ items: Review[] }>("/loan/review-queue", token),
    ]);
    setApplications(apps.items);
    setQueue(reviews.items);
    if (!selected && apps.items[0]) setSelected(apps.items[0].id);
  }, [token, selected]);

  useEffect(() => { refresh().catch((e) => setError(String(e.message ?? e))); },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [token]);

  const current = applications.find((a) => a.id === selected);

  async function createApplication() {
    try {
      const app = await call<Application>("/loan/applications", token, {
        method: "POST",
        body: JSON.stringify({ applicant_name: name,
          declared_monthly_income: Number(income), loan_amount: Number(amount) }),
      });
      setSelected(app.id); setFlags([]);
      setMessage(`Application created for ${app.applicant_name}. Upload documents next.`);
      await refresh();
    } catch (e) { setError(String((e as Error).message)); }
  }

  async function ingest(docType: string) {
    if (!selected) return;
    try {
      const r = await call<{ status: string }>(
        `/loan/applications/${selected}/documents`, token, {
          method: "POST",
          body: JSON.stringify({ doc_type: docType, filename: `${docType}.txt`,
            content_text: texts[docType] }),
        });
      setMessage(r.status === "duplicate_ignored"
        ? `${DOC_LABELS[docType]} already ingested — duplicate ignored.`
        : `${DOC_LABELS[docType]} ingested (stored + deduped, no model called yet).`);
      await refresh();
    } catch (e) { setError(String((e as Error).message)); }
  }

  async function runCheck() {
    if (!selected) return;
    try {
      const r = await call<{ flags: Flag[]; status: string }>(
        `/loan/applications/${selected}/check`, token, { method: "POST" });
      setFlags(r.flags);
      setMessage(r.flags.length
        ? `Check complete: ${r.flags.length} flag(s). Routed to human review.`
        : "Check complete: no flags. Ready for a human decision.");
      await refresh();
    } catch (e) { setError(String((e as Error).message)); }
  }

  async function decide(reviewId: string, decision: string) {
    try {
      await call(`/loan/reviews/${reviewId}/decision`, token, {
        method: "POST", body: JSON.stringify({ decision }),
      });
      setMessage(`Human decision recorded: ${decision.replace(/_/g, " ")}.`);
      await refresh();
    } catch (e) { setError(String((e as Error).message)); }
  }

  return (
    <section className="card" aria-label="Loan Document Checker">
      <h2>Loan Document Checker AI</h2>
      <p className="muted">
        Upload payslip, ID and bank statement. Ingestion stores and dedupes first;
        extraction reads the ingested text; deterministic code cross-checks name and
        income; flags go to a human. The model never approves a loan.
      </p>
      {message && <p className="notice">{message}</p>}
      {error && <p className="error">{error}</p>}

      <div className="row">
        <input aria-label="Applicant name" value={name}
          onChange={(e) => setName(e.target.value)} />
        <input aria-label="Declared monthly income" value={income} inputMode="numeric"
          onChange={(e) => setIncome(e.target.value)} />
        <input aria-label="Loan amount" value={amount} inputMode="numeric"
          onChange={(e) => setAmount(e.target.value)} />
        <button type="button" className="primary" disabled={!canWrite}
          onClick={createApplication}>New application</button>
      </div>

      {applications.length > 0 && (
        <div className="row">
          <label htmlFor="loan-app">Application</label>
          <select id="loan-app" value={selected}
            onChange={(e) => { setSelected(e.target.value); setFlags([]); }}>
            {applications.map((a) => (
              <option key={a.id} value={a.id}>
                {a.applicant_name} — ${a.loan_amount.toLocaleString()} — {a.status.replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </div>
      )}

      {current && (
        <>
          <p>
            Checklist: {Object.keys(DOC_LABELS).map((t) => {
              const doc = current.documents.find((d) => d.doc_type === t);
              return `${doc ? "✓" : "✗"} ${DOC_LABELS[t]}${doc ? ` (${doc.status})` : " missing"}`;
            }).join("  ·  ")}
          </p>
          {Object.keys(DOC_LABELS).map((t) => (
            <div key={t}>
              <label htmlFor={`doc-${t}`}>{DOC_LABELS[t]} text</label>
              <textarea id={`doc-${t}`} rows={4} value={texts[t]}
                onChange={(e) => setTexts({ ...texts, [t]: e.target.value })} />
              <button type="button" className="secondary" disabled={!canWrite}
                onClick={() => ingest(t)}>Ingest {DOC_LABELS[t]}</button>
            </div>
          ))}
          <button type="button" className="primary" disabled={!canWrite}
            onClick={runCheck}>Run AI check</button>

          {current.documents.some((d) => d.extracted) && (
            <ul>
              {current.documents.filter((d) => d.extracted).map((d) => (
                <li key={d.doc_type}>
                  {DOC_LABELS[d.doc_type]}: {d.extracted?.full_name ?? "—"}
                  {d.extracted?.monthly_income
                    ? ` · income $${d.extracted.monthly_income.toLocaleString()}` : ""}
                  {d.extracted?.bank_monthly_credit
                    ? ` · bank credits $${d.extracted.bank_monthly_credit.toLocaleString()}` : ""}
                  {` · via ${d.extractor}`}
                </li>
              ))}
            </ul>
          )}
          {flags.length > 0 && (
            <ul>
              {flags.map((f, i) => (
                <li key={i} className="error">
                  {f.severity.toUpperCase()} — {f.message} ({f.code})
                </li>
              ))}
            </ul>
          )}
        </>
      )}

      <h3>Human review queue ({queue.length})</h3>
      {queue.length === 0 && <p className="muted">Nothing waiting.</p>}
      {queue.map((r) => (
        <div key={r.review_id} className="row">
          <span>{r.applicant_name}: {r.flags.length
            ? r.flags.map((f) => f.code).join(", ") : "clean pack"}</span>
          <button type="button" className="secondary" disabled={!canWrite}
            onClick={() => decide(r.review_id, "approve")}>Approve</button>
          <button type="button" className="secondary" disabled={!canWrite}
            onClick={() => decide(r.review_id, "request_documents")}>Request documents</button>
          <button type="button" className="secondary" disabled={!canWrite}
            onClick={() => decide(r.review_id, "reject")}>Reject</button>
        </div>
      ))}
    </section>
  );
}
