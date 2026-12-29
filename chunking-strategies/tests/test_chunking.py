import pytest

from app.chunking import (STRATEGIES, chunk_corpus, contextual, fixed_size,
                          late_chunking, parent_child, recursive, semantic,
                          structure)
from app.corpus import DOCUMENTS, Document
from app.evaluate import evaluate_all, evaluate_strategy, gate
from app.retrieval import TfidfIndex, normalise

DOC = DOCUMENTS[0]


def test_fixed_size_bounds_overlap_and_coverage():
    chunks = fixed_size(DOC, size=220, overlap=30)
    assert all(len(c.text) <= 220 for c in chunks)
    assert chunks[0].start == 0 and chunks[-1].end == len(DOC.text)
    for prev, nxt in zip(chunks, chunks[1:]):
        assert nxt.start == prev.end - 30  # exact overlap, no gaps
    with pytest.raises(ValueError):
        fixed_size(DOC, size=100, overlap=100)


def test_recursive_respects_size_and_prefers_paragraph_breaks():
    for doc in DOCUMENTS:
        chunks = recursive(doc, size=240, overlap=30)
        assert chunks and all(c.text.strip() for c in chunks)
        assert all(len(c.text) <= 240 for c in chunks)


def test_semantic_splits_at_topic_shift():
    doc = Document("t", "T", "# T\n\n## A\n"
                   "Cats sleep all day. Cats groom themselves. "
                   "Cats chase mice. Cats purr when content.\n\n"
                   "## B\n"
                   "Quarterly revenue grew strongly. Revenue beat forecasts. "
                   "Investors welcomed the revenue report. Margins expanded.")
    chunks = semantic(doc)
    assert len(chunks) >= 2
    cat_chunks = [c for c in chunks if "Cats sleep" in c.text]
    assert cat_chunks and "revenue" not in cat_chunks[0].text.lower()


def test_semantic_chunks_nonempty_and_bounded():
    for doc in DOCUMENTS:
        chunks = semantic(doc)
        assert chunks and all(c.text.strip() for c in chunks)
        # max_chars + one sentence of slack
        assert all(len(c.text) <= 700 for c in chunks)


def test_structure_keeps_heading_with_its_text():
    for doc in DOCUMENTS:
        for chunk in structure(doc):
            assert chunk.text.startswith("##"), chunk.text[:60]
            assert chunk.section in chunk.text.split("\n", 1)[0]


def test_structure_keeps_table_row_with_heading():
    doc = next(d for d in DOCUMENTS if d.doc_id == "data-retention")
    chunk = next(c for c in structure(doc) if "Support tickets" in c.text)
    assert "Retention periods" in chunk.text
    assert "| Support tickets | 2 years |" in chunk.text


def test_parent_child_returns_parent_not_child():
    children, parents = parent_child(DOC)
    assert children and parents
    assert all(c.parent_id in parents for c in children)
    assert all(len(c.text) <= 160 for c in children)
    index = TfidfIndex(children)
    top_child, _ = index.search("gift cards refundable cash", k=1)[0]
    parent = parents[top_child.parent_id]
    assert parent.section == "Exceptions"
    assert len(parent.text) > len(top_child.text)
    assert "Gift cards are not refundable" in parent.text


def test_contextual_header_on_every_chunk():
    for doc in DOCUMENTS:
        for chunk in contextual(doc):
            assert chunk.text.startswith(f"[{doc.title} > ")
            assert chunk.metadata["context_header"] in chunk.text
            # offsets still point at the body in the source
            assert normalise(doc.text[chunk.start:chunk.end]) in \
                normalise(chunk.text)


def test_late_chunking_is_an_honest_stub():
    with pytest.raises(NotImplementedError, match="long-context"):
        late_chunking(DOC)


def test_every_strategy_chunks_the_whole_corpus():
    for strategy in STRATEGIES:
        indexed, parents = chunk_corpus(strategy, DOCUMENTS)
        assert indexed, strategy
        assert {c.doc_id for c in indexed} == {d.doc_id for d in DOCUMENTS}
        if strategy == "parent-child":
            assert parents
        else:
            assert not parents


def test_retrieval_is_deterministic():
    indexed, _ = chunk_corpus("recursive", DOCUMENTS)
    index = TfidfIndex(indexed)
    first = [c.chunk_id for c, _ in index.search("refund gift card", k=3)]
    second = [c.chunk_id for c, _ in index.search("refund gift card", k=3)]
    assert first == second


def test_eval_gate_and_strategy_ordering():
    results = {r.strategy: r for r in evaluate_all()}
    assert gate(list(results.values()))
    # The measured claims the README/video make -- if these flip, update both.
    assert results["structure"].recall_at_k == 1.0
    assert results["parent-child"].recall_at_k == 1.0
    assert results["fixed"].recall_at_k < results["structure"].recall_at_k
    assert results["structure"].mrr >= results["fixed"].mrr
    # Parent-child pays for recall in returned context.
    assert (results["parent-child"].avg_returned_chars
            > results["recursive"].avg_returned_chars)


def test_eval_metrics_are_well_formed():
    for strategy in STRATEGIES:
        r = evaluate_strategy(strategy)
        assert 0.0 <= r.recall_at_k <= 1.0
        assert 0.0 <= r.mrr <= 1.0
        assert r.indexed_chunks > 0 and r.avg_chunk_chars > 0
