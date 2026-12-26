# Deployment & runbook

## Local (no Docker)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # set SESSION_SECRET, DEMO_PASSWORD
uvicorn app:app --reload      # http://localhost:8000/docs
python examples/end_to_end.py # pipeline demo, no server needed
python -m pytest tests -q
```

Without `LLM_*` env vars the service runs the clearly labelled offline
extractor; `/health` reports which extractor is active.

## Docker

```bash
cp .env.example .env          # change every secret
docker compose up --build     # API on http://localhost:8000
curl localhost:8000/health
```

Smoke test:

```bash
TOKEN=$(curl -s localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"operator@insurer-a","password":"demo-password"}' | python -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl -s localhost:8000/claims -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"case_id":"CLM-1","document_text":"Claimant: A Rao Amount: $900 Incident: pipe","name_on_id":"A Rao","has_invoice":true}'
```

## Kubernetes (plain manifests)

```bash
docker build -t ghcr.io/adarsh0d/fde-framework:latest .
docker push ghcr.io/adarsh0d/fde-framework:latest
kubectl create secret generic fde-framework-secrets \
  --from-literal=SESSION_SECRET="$(openssl rand -hex 32)" \
  --from-literal=DEMO_PASSWORD='<set-a-real-password>'
  # add LLM_BASE_URL / LLM_API_KEY / LLM_MODEL for a real model
kubectl apply -f k8s/deployment.yaml
kubectl rollout status deployment/fde-framework
```

## Helm

```bash
helm upgrade --install fde ./helm/fde-framework \
  --set image.tag=<git-sha>
kubectl rollout status deployment/fde
```

## Release process: eval gate → canary → promote or roll back

1. **Regression gate (step 10).** CI runs `python -m pytest tests -q`,
   including the golden evals. A candidate prompt/model version that scores
   below the current version is blocked (`VersionRegistry.regression_gate`).
2. **Canary.** Deploy the candidate beside the current version with a small
   traffic share:
   ```bash
   helm upgrade fde ./helm/fde-framework \
     --set canary.enabled=true --set canary.imageTag=<candidate-sha>
   ```
   Watch `/metrics` (decision counters, cost) and error rate for at least
   one business cycle. `Canary.observe` encodes the rule: error rate above
   threshold means roll back, no debate.
3. **Promote.** Point the main deployment at the candidate and disable the
   canary:
   ```bash
   helm upgrade fde ./helm/fde-framework \
     --set image.tag=<candidate-sha> --set canary.enabled=false
   ```
4. **Roll back** (any time, no rebuild needed):
   ```bash
   helm rollback fde <previous-revision>     # or:
   kubectl rollout undo deployment/fde-framework
   ```

## Runbook

| Symptom | Check | Action |
| --- | --- | --- |
| `/health` failing | `kubectl logs deploy/fde-framework`, secret present? | Fix secret/env, `kubectl rollout restart` |
| Claims stuck in `human_review` | `/metrics` counters, flags in response | Expected when flags fire; review queue is the product, not an error |
| Extraction errors / circuit open | LLM provider status, `LLM_*` env | Breaker fails fast and recovers after reset window; claims can be retried — idempotency keys make replays safe |
| Payment executed twice suspected | `payments` audit + idempotency ledger key `pay-<tenant>-<case>` | Ledger returns the recorded result on replay; reconcile with `failures.reconcile` against the payment provider |
| Cost spike | `/metrics` `cost_usd`, model routing in `ai_layer.select_model` | Route extraction to the small model; check prompt/context size |
| Bad release | error rate vs canary threshold | Roll back first (above), then add the failing case to the golden dataset before re-releasing |

## Honest limitations

Demo HMAC auth and in-memory stores: swap for OIDC and Postgres/Redis
before real traffic. State, ledger and feedback are process-local, so run
a single replica until they are externalised. The offline extractor is a
stand-in for local runs, labelled as such in every response.
