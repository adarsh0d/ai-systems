# Deployment

No credential is needed for the demo deployment. Production identity must come
from an OIDC/JWT provider; never commit credentials to this repository
(`python scripts/scan_secrets.py` enforces this in CI/local checks).

## Local
```bash
pip install -e ".[dev]" && pytest -q && python scripts/scan_secrets.py
uvicorn app.api.main:app --reload
```

## Docker / Compose
```bash
docker compose up --build
curl http://localhost:8000/health/ready
```

## Kubernetes
```bash
kubectl apply -f k8s/
kubectl rollout status deployment/loan-rag-application
kubectl rollout undo deployment/loan-rag-application   # rollback
```

## Helm (canary)
```bash
helm upgrade --install loan-rag-application ./helm/loan-rag-application \
  --set image.tag=<tag> --set replicaCount=2
helm rollback loan-rag-application 1
```
Promote only after `/rag/evals` gate passes and workflow smoke tests succeed;
roll back on readiness failures, eval regression, or audit gaps.

## Production upgrade path
1. OIDC/JWT-verified identity, server-side roles, tenant row-level security.
2. Managed PostgreSQL + Alembic migrations; durable workers (Temporal/Celery)
   with outbox claiming, leases, retries, consumer idempotency.
3. Real embedding model + Qdrant/pgvector behind the `LoanRagService`
   interface; labelled retrieval evals before any index/model change.
4. Document upload with malware scan, OCR, PII redaction, private object
   storage, retention/deletion.
5. OpenTelemetry traces (retrieval, ranking, answer, review), Prometheus
   metrics, redacted structured logs, load + failure-injection tests.
6. Qualified legal, privacy, security, and lending review before real use.
