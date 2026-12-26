# Deployment

## Local
```bash
python examples/demo.py
python -m unittest discover -s tests -v
pip install -r requirements.txt && uvicorn app:app --port 8000
```

## Docker
```bash
docker compose up --build
curl localhost:8000/health
```
Compose also starts Qdrant, Redis and Postgres as the production-shaped
backends the in-memory components map to (see README production mapping).

## Kubernetes
```bash
kubectl apply -f k8s/deployment.yaml
kubectl rollout status deploy/production-rag
```
API pods are stateless and horizontally autoscaled; ingestion workers scale
on queue depth (KEDA in production); the vector index shards by tenant.

## Helm (canary)
```bash
helm upgrade --install production-rag ./helm --set image.tag=<tag> --set canary.weight=10
```
Promote only when the eval gate passes and p95 / groundedness / cost per
successful answer hold on canary traffic; otherwise roll back:
```bash
helm rollback production-rag
```
Index changes ship as a new corpus version; rollback = point serving at the
previous version and invalidate semantic-cache entries (corpus-version check
already rejects stale hits).

## Runbook
- p95 alert: open the trace, find the slowest span (usually generate);
  check provider status, route more traffic to the small model.
- Groundedness drop: check recent corpus/embedding changes; freeze deploys,
  rerun golden evals.
- Queue backlog: scale ingestion workers; inspect dead-letter reasons.
- Cache false-hit guard rising: threshold too low or corpus churn; retune
  with `tune_threshold` on labelled pairs, prefer precision over hit rate.
- Cost spike: check context chunk counts and large-model routing share.
