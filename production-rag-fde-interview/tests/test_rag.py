import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from rag import RagPipeline, Document, Principal
from rag.cache import SemanticCache, tune_threshold
from rag.routing import route, summarise_history
from rag.observability import percentile, alerts
from rag.evals import run_evals, gate
from rag.ingestion import chunk_text

EMP = Principal("acme", "u1", frozenset({"employee"}))
ADMIN = Principal("acme", "root", frozenset({"admin"}))

def seeded():
    p = RagPipeline()
    p.ingest(Document("pw", "acme", "Password",
        "Employees reset a forgotten password from the account recovery page."))
    p.ingest(Document("admin-pw", "acme", "Admin Password",
        "Administrators reset passwords through the admin console with MFA.",
        frozenset({"admin"})))
    p.ingest(Document("leave", "acme", "Leave",
        "Employees receive twenty days of annual leave each year."))
    p.ingest(Document("other", "globex", "Other",
        "Employees reset a forgotten password using a magic link."))
    return p

class TestIngestion(unittest.TestCase):
    def test_chunk_overlap(self):
        self.assertGreater(len(chunk_text(" ".join(["w"]*130))), 1)
    def test_idempotent_redelivery(self):
        p = RagPipeline(); d = Document("a", "acme", "A", "hello world policy")
        self.assertTrue(p.ingest(d)); self.assertFalse(p.ingest(d))
    def test_dead_letter_on_empty(self):
        p = RagPipeline(); p.ingest(Document("bad", "acme", "Bad", "   "))
        self.assertEqual(len(p.queue.dead_letter), 1)
    def test_new_version_replaces_chunks(self):
        p = seeded()
        p.ingest(Document("leave", "acme", "Leave",
                          "Employees receive twenty five days of annual leave.", version=2))
        a = p.ask(EMP, "How many days of annual leave do employees receive?")
        self.assertIn("twenty five", a.text)

class TestRetrievalSecurity(unittest.TestCase):
    def test_tenant_isolation(self):
        a = seeded().ask(EMP, "How do employees reset a forgotten password?")
        self.assertNotIn("other", a.citations); self.assertNotIn("magic link", a.text)
    def test_role_isolation(self):
        a = seeded().ask(EMP, "How do administrators reset passwords?")
        self.assertNotIn("admin-pw", a.citations)
    def test_admin_sees_admin_doc(self):
        a = seeded().ask(ADMIN, "Administrators reset passwords admin console MFA")
        self.assertIn("admin-pw", a.citations)
    def test_cited_grounded_answer(self):
        a = seeded().ask(EMP, "annual leave days employees")
        self.assertIn("leave", a.citations); self.assertTrue(a.trace["grounded"])
    def test_unknown_question_not_hallucinated(self):
        a = seeded().ask(EMP, "What is the stock price forecast?")
        self.assertEqual(a.citations, [])

class TestCache(unittest.TestCase):
    def test_second_identical_query_cached(self):
        p = seeded(); q = "How do employees reset a forgotten password?"
        self.assertFalse(p.ask(EMP, q).cached); self.assertTrue(p.ask(EMP, q).cached)
    def test_cross_tenant_cache_blocked(self):
        c = SemanticCache(threshold=0.5)
        c.put(EMP, "reset password", "answer", ["pw"], corpus_version=3)
        other = Principal("globex", "u9", frozenset({"employee"}))
        self.assertIsNone(c.get(other, "reset password", 3))
        self.assertEqual(c.false_hit_guard, 1)
    def test_stale_corpus_version_blocked(self):
        c = SemanticCache(threshold=0.5)
        c.put(EMP, "reset password", "answer", ["pw"], corpus_version=3)
        self.assertIsNone(c.get(EMP, "reset password", 4))
    def test_ttl_expiry(self):
        c = SemanticCache(threshold=0.5, ttl_seconds=10)
        c.put(EMP, "reset password", "a", ["pw"], 3, now=1000)
        self.assertIsNone(c.get(EMP, "reset password", 3, now=2000))
    def test_threshold_tuning_avoids_false_hits(self):
        pairs = [("reset my password", "reset my password please", True),
                 ("employee password policy", "administrator password policy", False)]
        self.assertGreaterEqual(tune_threshold(pairs), 0.7)

class TestRoutingObservabilityEvals(unittest.TestCase):
    def test_simple_routes_small(self):
        self.assertEqual(route("reset password?", 3).model, "small-fast")
    def test_history_summarised(self):
        self.assertEqual(len(summarise_history(list(range(10)))), 5)
    def test_trace_has_spans_and_cost(self):
        a = seeded().ask(EMP, "annual leave days")
        for span in ("retrieve.hybrid", "rerank", "generate", "validate"):
            self.assertIn(span, a.trace["spans_ms"])
        self.assertIn("cost_dollars", a.trace)
    def test_percentile_and_alerts(self):
        self.assertEqual(percentile([1,2,3,4,100], 95), 100)
        self.assertTrue(alerts({"p95_ms": 5000, "success_rate": 0.5}))
    def test_eval_gate(self):
        p = seeded()
        report = run_evals(p, EMP, [("reset forgotten password", "pw"),
                                    ("annual leave days", "leave")])
        self.assertEqual(report["recall_at_5"], 1.0); self.assertTrue(gate(report))

if __name__ == "__main__":
    unittest.main()
