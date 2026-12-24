"use client";
import { useRef, useState } from "react";
const API = "http://localhost:8000";
const CUSTOMER_ID = "cust-adarsh";
type Msg = { role: string; content: string };
type Memory = { turns_total: number; turns_verbatim: number;
  turns_folded_into_summary: number; summary: string };
type Trace = { trace_id: string; latency_ms: number; ttft_ms: number | null;
  input_tokens_est: number; output_tokens_est: number;
  cost_usd_est: number; status: string };

export default function Home() {
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [memory, setMemory] = useState<Memory | null>(null);
  const [traces, setTraces] = useState<Trace[]>([]);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const session = useRef("demo-" + Math.random().toString(36).slice(2, 8));

  async function refreshTraces() {
    const res = await fetch(`${API}/traces?limit=5&session_id=${session.current}`);
    if (res.ok) setTraces((await res.json()).traces);
  }

  async function ingestCase() {
    // Idempotent: clicking again with the same key returns the existing
    // case (created=false) instead of creating a duplicate.
    const res = await fetch(`${API}/cases`, {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Idempotency-Key": `demo-case-1042-${session.current}` },
      body: JSON.stringify({
        case_id: "case-1042", customer_id: CUSTOMER_ID,
        customer_name: "Adarsh Kumar", order_id: "1042",
        product: "Wireless headphones", amount_paid: 129, currency: "USD",
        issue: "left earbud is not working",
        requested_resolution: "replacement", session_id: session.current }),
    });
    const body = await res.json();
    setNotice(res.ok
      ? `Case ${body.case_id} ${body.created ? "ingested" : "already existed (idempotent retry, no duplicate)"}; summary seeded.`
      : `Ingestion failed: ${body.detail ?? res.status}`);
    const mem = await fetch(`${API}/sessions/${session.current}/memory`);
    if (mem.ok) setMemory(await mem.json());
  }

  async function runEvals() {
    setNotice("Running golden recall evals…");
    const res = await fetch(`${API}/evals/run`, { method: "POST" });
    const body = await res.json();
    setNotice(`Evals ${body.passed ? "PASS" : "FAIL"}: recall accuracy ` +
      `${(body.recall_accuracy * 100).toFixed(0)}% ` +
      `(${body.facts_matched}/${body.facts_total} facts across ` +
      `${body.cases} cases, threshold ${(body.pass_threshold * 100).toFixed(0)}%)`);
  }

  async function send(text: string) {
    if (!text.trim() || busy) return;
    setBusy(true); setInput(""); setNotice("");
    setMsgs(m => [...m, { role: "user", content: text },
                        { role: "assistant", content: "" }]);
    const res = await fetch(`${API}/chat/stream`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: session.current, message: text,
                             customer_id: CUSTOMER_ID }),
    });
    if (!res.ok) {  // guardrail (403) or rate limit (429) rejection
      const body = await res.json().catch(() => ({}));
      setMsgs(m => { const c = [...m];
        c[c.length - 1] = { role: "assistant",
          content: `Blocked (${res.status}): ${body.detail ?? "request rejected"}` };
        return c; });
      setBusy(false); refreshTraces(); return;
    }
    const reader = res.body!.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n\n"); buf = lines.pop() ?? "";
      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        const ev = JSON.parse(line.slice(6));
        if (ev.type === "token")
          setMsgs(m => { const c = [...m];
            c[c.length - 1] = { role: "assistant",
              content: c[c.length - 1].content + ev.text }; return c; });
        if (ev.type === "done") setMemory(ev.memory);
      }
    }
    setBusy(false); refreshTraces();
  }

  return (
    <main style={{ maxWidth: 980, margin: "0 auto", padding: 24 }}>
      <h1>Support Agent with Memory</h1>
      <p style={{ color: "#8b949e" }}>E-commerce support that streams replies
        over SSE and remembers the customer, order and issue through a long
        conversation. Older turns fold into a case summary. Cases are
        ingested idempotently, PII is redacted, orders are ownership-checked,
        and every turn is traced.</p>
      <section style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(200px,1fr))",
        gap: 12, margin: "18px 0" }}>
        {[["Customer", "Adarsh"], ["Order", "#1042 · Wireless headphones"],
          ["Paid", "$129"], ["Issue", "Left earbud is not working"],
          ["Resolution", "Replacement requested"]].map(([k, v]) => (
          <div key={k} style={{ background: "#161b22", border: "1px solid #30363d",
            borderRadius: 12, padding: 14 }}>
            <div style={{ color: "#8b949e", fontSize: 13 }}>{k}</div>
            <strong>{v}</strong>
          </div>))}
      </section>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button onClick={ingestCase}>0. Ingest the case (idempotent)</button>
        <button onClick={() => send("Hi, my name is Adarsh. My order number is 1042. I ordered wireless headphones, paid $129. The issue is left earbud is not working. I want a replacement.")}>
          1. Open the support case</button>
        <button onClick={() => send("Can you check the warranty, delivery options and return policy in detail please?")}>
          2. Chat a while (repeat)</button>
        <button onClick={() => send("What is my order and my issue?")}>
          3. Ask it to recall</button>
        <button onClick={runEvals}>Run recall evals</button>
      </div>
      {notice && <p style={{ color: "#3fb950" }}>{notice}</p>}
      <div style={{ marginTop: 20, display: "grid", gap: 10 }}>
        {msgs.map((m, i) => (
          <div key={i} style={{ alignSelf: m.role === "user" ? "end" : "start",
            background: m.role === "user" ? "#1f6feb" : "#161b22",
            padding: "10px 14px", borderRadius: 12, maxWidth: "80%" }}>
            {m.content || "…"}</div>))}
      </div>
      {memory && <pre style={{ background: "#161b22", padding: 14,
        borderRadius: 12, whiteSpace: "pre-wrap" }}>
        {`memory: ${memory.turns_total} turns total, ` +
         `${memory.turns_verbatim} verbatim, ` +
         `${memory.turns_folded_into_summary} folded into summary\n` +
         (memory.summary || "(no summary yet)")}</pre>}
      {traces.length > 0 && (
        <section style={{ background: "#161b22", border: "1px solid #30363d",
          borderRadius: 12, padding: 14, marginTop: 12, overflowX: "auto" }}>
          <strong>Turn traces</strong>
          <table style={{ width: "100%", fontSize: 13, marginTop: 8,
            borderCollapse: "collapse" }}>
            <thead><tr>{["trace", "status", "latency", "ttft", "tokens in/out",
              "cost est."].map(h => (
              <th key={h} style={{ textAlign: "left", color: "#8b949e",
                padding: "4px 8px 4px 0" }}>{h}</th>))}</tr></thead>
            <tbody>{traces.map(t => (
              <tr key={t.trace_id}>
                <td style={{ padding: "4px 8px 4px 0" }}>{t.trace_id.slice(0, 8)}</td>
                <td style={{ padding: "4px 8px 4px 0" }}>{t.status}</td>
                <td style={{ padding: "4px 8px 4px 0" }}>{t.latency_ms} ms</td>
                <td style={{ padding: "4px 8px 4px 0" }}>
                  {t.ttft_ms ?? "—"} ms</td>
                <td style={{ padding: "4px 8px 4px 0" }}>
                  {t.input_tokens_est}/{t.output_tokens_est}</td>
                <td style={{ padding: "4px 8px 4px 0" }}>
                  ${t.cost_usd_est.toFixed(6)}</td>
              </tr>))}</tbody>
          </table>
        </section>)}
      <form onSubmit={e => { e.preventDefault(); send(input); }}
        style={{ display: "flex", gap: 8, marginTop: 16 }}>
        <input value={input} onChange={e => setInput(e.target.value)}
          placeholder="Message support…" style={{ flex: 1, padding: 12,
          borderRadius: 8, border: "1px solid #30363d",
          background: "#0d1117", color: "#e6edf3" }} />
        <button disabled={busy} style={{ padding: "12px 20px" }}>Send</button>
      </form>
    </main>
  );
}
