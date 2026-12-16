"""Offline retrieval tests: fake vector store + fake cross-encoder, no models, no network, no LLM."""
import json
from pathlib import Path

import pytest
from langchain_core.documents import Document

from autonomiq.cache import cache_manager
from autonomiq.rag.retriever import BM25Index, HybridRetriever

TEXTS = [
    "Rush service carries a surcharge of 50% of the base price.",            # 0
    "Brochures take 5 business days to produce.",                            # 1
    "Shipping to the Metro zone costs INR 120 and takes 3-4 business days.", # 2
    "Support desk is open Monday to Saturday.",                              # 3
    "Refunds are paid within 5 to 7 business days.",                         # 4
]


class FakeVectorStore:
    """Ranks chunks by word overlap with the query (deterministic stand-in for FAISS)."""

    def __init__(self, chunks, fail=False):
        self.chunks, self.fail = chunks, fail

    def similarity_search(self, query, k=4):
        if self.fail:
            raise RuntimeError("vector store down")
        q = set(query.lower().split())
        ranked = sorted(self.chunks, key=lambda c: -len(q & set(c.page_content.lower().split())))
        return ranked[:k]


class FakeCrossEncoder:
    """Returns pre-set logits per chunk text so selection logic can be tested exactly."""

    def __init__(self, scores):
        self.scores = scores

    def rerank(self, query, texts):
        return [self.scores[t] for t in texts]


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    seen = {"modes": []}
    monkeypatch.setattr(cache_manager, "get_rag_results", lambda q, mode="hybrid": seen["modes"].append(mode))
    monkeypatch.setattr(cache_manager, "set_rag_results", lambda *a, **k: None)
    return seen


def make(scores=None, texts=TEXTS, fail=False):
    chunks = [Document(page_content=t, metadata={"chunk_id": i, "title": f"doc{i}"}) for i, t in enumerate(texts)]
    r = HybridRetriever(FakeVectorStore(chunks, fail), chunks, mode="hybrid_rerank", k=5)
    if scores is not None:
        r._cross_encoder = FakeCrossEncoder({t: s for t, s in zip(texts, scores)})
    return r


def test_hybrid_retrieves_relevant_chunk_first():
    docs, _ = make().retrieve_hybrid("rush surcharge price", top_k=3)
    assert docs[0].metadata["chunk_id"] == 0


def test_hybrid_returns_each_chunk_once_even_if_both_retrievers_find_it():
    docs, _ = make().retrieve_hybrid("business days", top_k=5)
    ids = [d.metadata["chunk_id"] for d in docs]
    assert len(ids) == len(set(ids))


def test_bm25_ignores_zero_score_matches_and_unknown_terms():
    idx = BM25Index()
    idx.fit(TEXTS)
    assert all(s == 0 for s in idx.score("zzzzunknown"))


def test_rerank_drops_irrelevant_chunks_but_keeps_best():
    r = make([-9.0, 4.0, -12.0, -11.0, -10.0])
    docs, _, _ = r.retrieve_hybrid_rerank("brochure production time", top_k=5)
    assert [d.metadata["chunk_id"] for d in docs] == [1]


def test_rerank_keeps_second_fact_chunk_within_margin():
    """Regression: multi-fact questions need the lower-scoring second chunk (old floor dropped it)."""
    r = make([-0.5, 4.0, -12.0, -11.0, -10.0])  # gap 4.5 <= margin 5 -> kept
    docs, _, _ = r.retrieve_hybrid_rerank("rush brochure", top_k=5)
    assert {d.metadata["chunk_id"] for d in docs} == {0, 1}


def test_rerank_keeps_low_absolute_score_chunks_when_best_is_confident():
    """Table-row style chunks score low in absolute terms; only the query-level gate uses the floor."""
    r = make([-7.0, -4.0, -12.0, -11.0, -10.0])  # best=-4 (> -6 gate); chunk 0 is within 5 of best
    docs, _, _ = r.retrieve_hybrid_rerank("anything", top_k=5)
    assert {d.metadata["chunk_id"] for d in docs} == {0, 1}


def test_rerank_returns_empty_when_nothing_is_relevant():
    """Missing-context question: no chunk clears the gate -> no context, agent abstains."""
    r = make([-8.0, -9.0, -10.0, -11.0, -12.0])
    docs, _, _ = r.retrieve_hybrid_rerank("do you ship to mars", top_k=5)
    assert docs == []


def test_rerank_respects_top_k():
    r = make([3.0, 3.1, 3.2, 3.3, 3.4])
    docs, _, _ = r.retrieve_hybrid_rerank("x", top_k=2)
    assert len(docs) == 2


def test_rerank_cache_key_is_versioned(no_cache):
    make([1.0] * 5).retrieve_hybrid_rerank("x", top_k=3)
    assert any(m.startswith("rerank-v2:") for m in no_cache["modes"])


def test_retrieval_failure_propagates_instead_of_returning_fake_context():
    with pytest.raises(RuntimeError):
        make(fail=True).retrieve_hybrid("rush", top_k=3)


def test_invoke_dispatches_by_mode():
    r = make([-9.0, 4.0, -12.0, -11.0, -10.0])
    assert [d.metadata["chunk_id"] for d in r.invoke("brochure production time")] == [1]


BASELINE = Path(__file__).resolve().parents[1] / "eval" / "reports" / "baseline_results.json"


@pytest.mark.skipif(not BASELINE.exists(), reason="baseline report not present")
def test_label_file_and_baseline_report_are_consistent():
    """Cheap regression guard: the golden set and the frozen baseline describe the same dataset."""
    golden = json.loads((Path(BASELINE).parents[1] / "golden_set.json").read_text())
    base = json.loads(BASELINE.read_text())
    assert base["meta"]["dataset_version"] == golden["dataset_version"]
    assert base["meta"]["n_questions_run"] == len(golden["questions"])
