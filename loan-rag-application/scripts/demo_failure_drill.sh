#!/usr/bin/env bash
# Loan Review Copilot failure drill, live against a local server.
#
# FAIL_ONCE_STEPS=policy kills the policy step once mid-run
# (AGENT_MAX_ATTEMPTS=1 so the workflow stops at the failed checkpoint
# instead of retrying in-process). One /recover call then resumes from
# checkpoints: document is NOT re-run, policy -> brief -> decision finish.
#
# Usage: bash scripts/demo_failure_drill.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
[ -x .venv/bin/python ] && PY=.venv/bin/python
PORT="${PORT:-8765}"
BASE="http://127.0.0.1:${PORT}"
H=(-H "X-Tenant-ID: demo-bank" -H "X-User-ID: demo-reviewer" -H "X-Role: reviewer")

rm -f /tmp/loan-copilot-drill.db
DATABASE_URL="sqlite:////tmp/loan-copilot-drill.db" \
ALLOW_FAILURE_INJECTION=true FAIL_ONCE_STEPS=policy \
AGENT_MAX_ATTEMPTS=1 AGENT_RETRY_BASE_SECONDS=0 \
  "$PY" -m uvicorn app.api.main:app --port "$PORT" --log-level warning &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do
  curl -sf "$BASE/health/live" >/dev/null && break || sleep 0.2
done

echo "== Submit flagged file (income mismatch + name mismatch) =="
SUBMIT=$(curl -s -X POST "$BASE/workflows" "${H[@]}" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: drill-$(date +%s)" \
  -d '{"application_id":"demo-flagged-001","applicant_name":"Taylor Example",
       "monthly_income":8000,"monthly_obligations":1800,
       "requested_loan_amount":20000,
       "documents":["identity.pdf","income-paystub.pdf"],
       "document_text":"identity verified; recent income paystub",
       "documented_monthly_income":5200,
       "document_applicant_name":"Jordan Other"}')
echo "$SUBMIT" | "$PY" -m json.tool
ID=$(echo "$SUBMIT" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["workflow_id"])')
sleep 1

echo "== Workflow after injected policy failure =="
curl -s "$BASE/workflows/$ID" "${H[@]}" | "$PY" -c \
  'import json,sys; d=json.load(sys.stdin); print({k:d[k] for k in ("status","failed_step","attempt_count")})'
echo "== Checkpoints: document done, policy failed =="
curl -s "$BASE/workflows/$ID/checkpoints" "${H[@]}" | "$PY" -c \
  'import json,sys; [print(c["step"], c["status"], "attempts="+str(c["attempt_count"])) for c in json.load(sys.stdin)["checkpoints"]]'

echo "== One /recover call: resume from checkpoints =="
curl -s -X POST "$BASE/workflows/$ID/recover" "${H[@]}" \
  -H "Content-Type: application/json" -H "Idempotency-Key: drill-recover-1" \
  -d '{"reason":"dependency fixed"}' | "$PY" -m json.tool
sleep 1

echo "== Checkpoints after recovery (document attempts still 1: not re-run) =="
curl -s "$BASE/workflows/$ID/checkpoints" "${H[@]}" | "$PY" -c \
  'import json,sys; [print(c["step"], c["status"], "attempts="+str(c["attempt_count"])) for c in json.load(sys.stdin)["checkpoints"]]'
curl -s "$BASE/workflows/$ID" "${H[@]}" | "$PY" -c \
  'import json,sys; d=json.load(sys.stdin); print("status:", d["status"], "| recommendation:", d["result"]["recommendation"])'

echo "== Copilot brief (every claim cites evidence) + policy checklist (code) =="
curl -s "$BASE/workflows/$ID/copilot" "${H[@]}" > /tmp/loan-copilot.json
"$PY" - <<'PYEOF'
import json
copilot = json.load(open("/tmp/loan-copilot.json"))["copilot"]
print("brief version:", copilot["brief_version"],
      "| provider:", copilot["generation"]["provider"])
for claim in copilot["brief"]["claims"]:
    print(" claim:", claim["text"], claim["citation_ids"])
for risk in copilot["brief"]["risks"]:
    print(" risk:", risk)
print("recommended_next_step:", copilot["brief"]["recommended_next_step"])
for item in copilot["checklist"]:
    print(f" checklist {item['rule']}: {item['status']} - {item['detail']}")
PYEOF

echo "== Human approves the exact brief version =="
VERSION=$("$PY" -c 'import json; print(json.load(open("/tmp/loan-copilot.json"))["copilot"]["brief_version"])')
curl -s -X POST "$BASE/workflows/$ID/brief/decision" "${H[@]}" \
  -H "Content-Type: application/json" \
  -d "{\"decision\":\"approve\",\"brief_version\":\"$VERSION\",\"reason\":\"flags verified\"}" \
  | "$PY" -m json.tool

echo "== Audit chain verify =="
curl -s "$BASE/workflows/$ID/audit/verify" "${H[@]}" | "$PY" -m json.tool
echo "Drill complete: failed agent resumed from checkpoints; it did not restart."
