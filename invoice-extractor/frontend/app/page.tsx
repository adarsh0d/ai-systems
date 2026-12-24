"use client";

import { useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const CLEAN_SAMPLE = `Vendor: Northwind Studio Inc.
Invoice #: INV-2026-0142
Issue date: 2026-12-01
Due date: 2026-12-31
Currency: CAD

Line items:
Website redesign | 1 | 2400.00 | 2400.00
Hosting setup x2 @ 150.00 = 300.00
Support hours | 5 | 120.00 | 600.00

Subtotal: 3300.00
Tax: 429.00
Total: 3729.00`;

const MESSY_SAMPLE = `Vendor: QuickFix Repairs
Invoice #: QF-88
Issue date: 2026-12-10
Currency: CAD

Line items:
Emergency callout | 1 | 250.00 | 250.00
Parts x3 @ 80.00 = 200.00
Labour | 4 | 95.00 | 380.00

Subtotal: 900.00
Tax: 117.00
Total: 1050.00`;

type LineItem = { description: string; quantity: number; unit_price: number; amount: number };
type Result = {
  mode: string;
  invoice: {
    vendor: string | null; invoice_number: string | null; issue_date: string | null;
    due_date: string | null; currency: string | null; line_items: LineItem[];
    subtotal: number | null; tax: number | null; total: number | null;
  };
  confidence: Record<string, number>;
  warnings: string[];
};

const money = (v: number | null) => (v === null ? "—" : v.toFixed(2));

export default function Page() {
  const [text, setText] = useState(CLEAN_SAMPLE);
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function extract() {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${API}/extract`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (!res.ok) throw new Error(`Backend returned ${res.status}. Is FastAPI running on ${API}?`);
      setResult(await res.json());
    } catch (e) {
      setResult(null);
      setError(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setLoading(false);
    }
  }

  const inv = result?.invoice;
  const fields: [string, string][] = inv
    ? [
        ["Vendor", inv.vendor ?? "—"],
        ["Invoice #", inv.invoice_number ?? "—"],
        ["Issue date", inv.issue_date ?? "—"],
        ["Due date", inv.due_date ?? "—"],
        ["Currency", inv.currency ?? "—"],
        ["Subtotal", money(inv.subtotal)],
        ["Tax", money(inv.tax)],
        ["Total", money(inv.total)],
      ]
    : [];

  return (
    <main>
      <header>
        <p className="eyebrow">30 AI Systems · System 01</p>
        <h1>Invoice Extractor</h1>
        <p className="sub">
          Next.js product surface → FastAPI AI service → structured JSON.
          Structured outputs give you shape. Validation gives you trust.
        </p>
      </header>

      <section className="card">
        <div className="row">
          <strong>Invoice text</strong>
          <span>
            <button className="ghost" onClick={() => setText(CLEAN_SAMPLE)}>Load clean sample</button>
            <button className="ghost" onClick={() => setText(MESSY_SAMPLE)}>Load messy sample</button>
          </span>
        </div>
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={14} />
        <button className="primary" onClick={extract} disabled={loading || !text.trim()}>
          {loading ? "Extracting…" : "Extract structured data"}
        </button>
        {error && <p className="error">{error}</p>}
      </section>

      {result && inv && (
        <section className="card">
          <div className="row">
            <strong>Extracted invoice</strong>
            <span className={`badge ${result.mode}`}>
              {result.mode === "llm" ? "LLM mode" : "Demo mode · no API key"}
            </span>
          </div>

          {result.warnings.length > 0 ? (
            <div className="warnings">
              <strong>⚠ {result.warnings.length} validation warning(s)</strong>
              <ul>{result.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
            </div>
          ) : (
            <p className="ok">✓ All validation checks passed</p>
          )}

          <table>
            <tbody>
              {fields.map(([k, v]) => (
                <tr key={k}><td>{k}</td><td>{v}</td></tr>
              ))}
            </tbody>
          </table>

          <h2>Line items</h2>
          <table>
            <thead>
              <tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr>
            </thead>
            <tbody>
              {inv.line_items.map((i, idx) => (
                <tr key={idx}>
                  <td>{i.description}</td><td>{i.quantity}</td>
                  <td>{money(i.unit_price)}</td><td>{money(i.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <h2>Raw JSON</h2>
          <pre>{JSON.stringify(result, null, 2)}</pre>
        </section>
      )}
    </main>
  );
}
