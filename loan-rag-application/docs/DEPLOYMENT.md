# Deployment

No credential is needed for the offline demo deployment. Optional
model/JWT credentials come from the environment or a Kubernetes
Secret, never from this repository (`python scripts/scan_secrets.py`
enforces this). Runtime behaviour: [AGENT_RUNTIME.md](AGENT_RUNTIME.md).

## Local
```bash
pip install -e ".[dev]" && pytest -q && python scripts/scan_secrets.py
python scripts/run_evals.py
uvicorn app.api.main:app --reload
python -m app.worker          # optional durable worker, separate terminal
```

## OpenRouter secondary fallback
```bash
export OPENROUTER_MODEL="provider/model-name"
export OPENROUTER_API_KEY="..."        # shell/secret manager only
# optional primary provider:
export PRIMARY_MODEL_BASE_URL="https://your-provider.example/v1"
export PRIMARY_MODEL_NAME="your-primary-model"
export PRIMARY_MODEL_API_KEY="..."
curl http://localhost:8000/admin/model-gateway -H "X-Role: administrator"
```

## Docker / Compose
```bash
docker compose up --build                       # API + SQLite volume
docker compose --profile worker up --build      # + DB-polling worker, Redis
POSTGRES_PASSWORD=... docker compose --profile postgres up --build
curl http://localhost:8000/health/ready
```
Compose passes `OPENROUTER_MODEL`/`OPENROUTER_API_KEY` (and primary
equivalents) through from your shell environment; nothing is baked
into images or committed. Postgres/Redis profiles are provided but
were **not run by the test suite**; validate before production use.
For Postgres set
`DATABASE_URL=postgresql+psycopg://loan_rag:...@postgres:5432/loan_rag`
and install the `postgres` extra in your image.

## Kubernetes
```bash
# Optional secret, created out-of-band:
kubectl create secret generic loan-rag-secrets \
  --from-literal=OPENROUTER_API_KEY=... \
  --from-literal=PRIMARY_MODEL_API_KEY=... \
  --from-literal=AUTH_JWT_SECRET=...
kubectl apply -f k8s/
kubectl rollout status deployment/loan-rag-application
kubectl rollout status deployment/loan-rag-worker
kubectl rollout undo deployment/loan-rag-application   # rollback
```
Set `OPENROUTER_MODEL` (and primary model env) in the Deployment to
enable generation; secret refs are optional, so the app also runs
fully offline. Use a shared Postgres `DATABASE_URL` (via Secret) when
running more than one replica - SQLite files do not share state.

## Helm (canary)
```bash
helm upgrade --install loan-rag-application ./helm/loan-rag-application \
  --set image.tag=<tag> --set replicaCount=2 \
  --set model.openRouterModel="provider/model-name" \
  --set model.existingSecret=loan-rag-secrets
helm rollback loan-rag-application 1
```
Promote only after `python scripts/run_evals.py` gate passes, workflow
smoke tests succeed, and `/metrics` shows no failure/recovery spike;
roll back on readiness failures, eval regression, audit-verify
failures, or dead-letter growth. In-flight workflows survive rollback:
checkpoints are in the database, and the worker resumes them.

## Production upgrade path
1. OIDC/JWKS-verified identity at the gateway, server-side roles,
   tenant row-level security.
2. Managed PostgreSQL + Alembic migrations; the DB-polling worker or
   Celery/Redis adapter with outbox claiming and consumer idempotency.
3. Real embedding model + Qdrant/pgvector behind the `LoanRagService`
   interface; labelled retrieval evals before any index/model change.
4. Document upload with malware scan, OCR, PII redaction, private
   object storage, retention/deletion.
5. OpenTelemetry export, Prometheus scraping/alerts, external audit
   hash anchoring, Redis-backed global rate limiting and shared
   cache/circuit-breaker state.
6. Notification sender for human tasks (outbox consumer), on-call
   runbooks for dead-letter and breaker-open alerts.
7. Qualified legal, privacy, security, and lending review before real use.
