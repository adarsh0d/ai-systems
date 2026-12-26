"""Run: python examples/demo.py  (no API key, fully offline)"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from rag import RagPipeline, Document, Principal
from rag.evals import run_evals, gate

pipe = RagPipeline()
pipe.ingest(Document("password-policy", "acme", "Password Policy",
    "Employees reset a forgotten password from the account recovery page. "
    "Administrators reset passwords only through the admin console with MFA."))
pipe.ingest(Document("leave-policy", "acme", "Leave Policy",
    "Employees receive twenty days of annual leave. Leave requests need manager approval."))
pipe.ingest(Document("secret", "other-tenant", "Other Tenant",
    "Employees reset a forgotten password using a magic link."))
emp = Principal("acme", "u1", frozenset({"employee"}))
for q in ["How do employees reset a forgotten password?",
          "How do employees reset a forgotten password?",
          "How many days of annual leave do employees receive?"]:
    a = pipe.ask(emp, q)
    print(q, "\n ->", a.text, "| cached:", a.cached, "| model:", a.model)
print("metrics:", pipe.metrics.summary())
report = run_evals(pipe, emp, [("reset forgotten password", "password-policy"),
                               ("annual leave days", "leave-policy")])
print("evals:", report, "| gate:", gate(report))
