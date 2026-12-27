# Deployment

## Local
```bash
python -m venv .venv && .venv/bin/pip install fastapi "pydantic>=2.8" uvicorn
.venv/bin/uvicorn app.main:app --port 8000
```

## Docker / Compose
```bash
docker compose up --build   # app on :8000, env from .env (empty placeholders by default)
```

## Kubernetes / Helm
```bash
kubectl apply -f k8s/deployment.yaml
helm upgrade --install recon ./helm --set image.tag=<tag>
```
Model credentials come from a Secret you create out of band
(`kubectl create secret generic recon-model --from-env-file=.env`); the chart
only references it. No key is ever committed.

## Release gate + rollback
1. `pytest -q` and `GET /evals` must pass (6/6 golden cases) before promotion.
2. Canary: deploy the new tag to one replica, watch `/healthz`, exception
   rate and approval latency; promote or `helm rollback recon` /
   `kubectl rollout undo deployment/recon`.
3. Ingestion and approval are idempotent, so replaying batches or approvals
   during a rollback does not double-post adjustments.

## Runbook
- Exception spike after a batch: check the batch checksum in the audit log,
  replay is safe; a 409 means a key was reused with different data — stop and
  reconcile the source file, do not force it.
- Model provider down: explanations fall back primary → OpenRouter →
  extractive; matching and approvals are unaffected.
- Duplicate adjustment fear: adjustments are keyed by approval idempotency
  key; verify in `/dashboard` before any manual correction.
