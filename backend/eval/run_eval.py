"""RAG evaluation harness (isolated from production data).

Deterministic retrieval metrics (default, no LLM, no network after model download):
    python eval/run_eval.py --out eval/reports/baseline_results.json

Optional generation + RAGAS judge (costs tokens; never runs unless asked):
    python eval/run_eval.py --judge --limit 3 --strategies hybrid --out eval/reports/smoke_judge.json

How it stays isolated from production
-------------------------------------
* The *real* ``autonomiq.rag.retriever.get_retriever(rebuild=True)`` is used, so chunking,
  BM25, RRF and reranking are exactly the production code paths.
* Only three things are swapped at runtime (no production file is modified):
  the document source (``eval/corpus`` instead of ``rag/documents``), FAISS persistence
  (in-memory instead of ``.faiss_index``) and the Redis/RAM caches (disabled, because cache
  keys are query+mode only and would otherwise leak production results into the eval).
* Redis and Langfuse are switched off before ``autonomiq`` is imported.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
import json
import math
import os
import re
import statistics
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path
from typing import Any, Dict, List, Optional

# --- isolate from production services BEFORE importing autonomiq -------------------------
os.environ["REDIS_URL"] = ""                 # dotenv(override=False) will not replace it
os.environ["LANGFUSE_TRACING_ENABLED"] = "false"
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

EVAL_DIR = Path(__file__).resolve().parent
BACKEND_DIR = EVAL_DIR.parent
sys.path.insert(0, str(BACKEND_DIR / "src"))

CORPUS_DIR = EVAL_DIR / "corpus"
GOLDEN_PATH = EVAL_DIR / "golden_set.json"
STRATEGIES = ["faiss", "hybrid", "hybrid_rerank"]
ABSTAIN_RE = re.compile(r"does not contain|do not contain|no relevant documents|not (?:documented|specified|mentioned)", re.I)
REPORT_KS = (3, 4, 5)  # 4 == production default k; 5 == requested primary K


# ------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------
def norm(text: str) -> str:
    """Case/whitespace-insensitive form; spaces around table pipes are dropped."""
    text = re.sub(r"\s+", " ", text.lower()).strip()
    return re.sub(r"\s*\|\s*", "|", text)


def sha256_of(paths: List[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def percentile(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, math.ceil(pct / 100 * len(s)) - 1))
    return s[idx]


def mean(values: List[float]) -> Optional[float]:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def git_info() -> Dict[str, Any]:
    def run(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=BACKEND_DIR, capture_output=True, text=True).stdout.strip()

    return {
        "commit": run("rev-parse", "--short", "HEAD"),
        "dirty_files_in_rag_code": run("status", "--short", "--", "src/autonomiq/rag", "src/autonomiq/agents").splitlines(),
    }


def dependency_versions() -> Dict[str, str]:
    out = {}
    for name in ["langchain-core", "langchain-community", "langchain-text-splitters", "faiss-cpu",
                 "fastembed", "numpy", "ragas", "langchain-groq", "langchain-google-genai"]:
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = "not installed"
    out["python"] = sys.version.split()[0]
    return out


# ------------------------------------------------------------------------------------------
# build the retriever on the eval corpus with the production code path
# ------------------------------------------------------------------------------------------
def build_eval_retriever(k: int):
    import autonomiq.rag.loader as loader_mod
    import autonomiq.rag.retriever as retriever_mod
    import autonomiq.rag.vectorstore as vs_mod
    from autonomiq.cache import cache_manager
    from langchain_community.vectorstores import FAISS

    prod_index = vs_mod.VECTORSTORE_DIR
    prod_index_mtime = (prod_index / "index.faiss").stat().st_mtime if (prod_index / "index.faiss").exists() else None

    loader_mod.DOCUMENTS_DIR = CORPUS_DIR                                   # eval-only documents
    retriever_mod.create_vectorstore = lambda chunks, emb: FAISS.from_documents(chunks, emb)  # in-memory

    # Disable caches: keys are query+mode only, so they would cross-contaminate corpora.
    cache_manager.get_rag_results = lambda *a, **kw: None
    cache_manager.set_rag_results = lambda *a, **kw: None
    cache_manager.get_embedding = lambda *a, **kw: None
    cache_manager.set_embedding = lambda *a, **kw: None

    retriever = retriever_mod.get_retriever(mode="hybrid", rebuild=True, k=k)

    after = (prod_index / "index.faiss").stat().st_mtime if (prod_index / "index.faiss").exists() else None
    assert prod_index_mtime == after, "production FAISS index was modified by the eval run!"
    return retriever, retriever_mod


def retrieval_config(retriever_mod) -> Dict[str, Any]:
    """Read tunables from production source so the report reflects what actually ran."""
    get_src = inspect.getsource(retriever_mod.get_retriever)
    cls_src = inspect.getsource(retriever_mod.HybridRetriever)

    def grab(pattern: str, src: str):
        m = re.search(pattern, src)
        return m.group(1) if m else "unknown"

    return {
        "chunk_size": grab(r"chunk_size=(\d+)", get_src),
        "chunk_overlap": grab(r"chunk_overlap=(\d+)", get_src),
        "separators": grab(r"separators=(\[.*?\])", get_src),
        "embedding_model": "sentence-transformers/all-MiniLM-L6-v2 (FastEmbed)",
        "fusion": "RRF",
        "rrf_k": grab(r"k_rrf = (\d+)", cls_src),
        "rrf_weights": "0.5 vector / 0.5 bm25 (from source)",
        "per_retriever_candidates": "min(10, n_chunks)",
        "bm25": {"k1": grab(r"k1: float = ([\d.]+)", inspect.getsource(retriever_mod.BM25Index)),
                 "b": grab(r"b: float = ([\d.]+)", inspect.getsource(retriever_mod.BM25Index))},
        "rerank_model": grab(r'model_name="([^"]+)"', cls_src),
        "rerank_pool": getattr(retriever_mod, "RERANK_POOL", "10 (hard-coded in source)"),
        "rerank_margin": getattr(retriever_mod, "RERANK_MARGIN", "5.0 (hard-coded in source)"),
        "rerank_score_threshold_default": grab(r"score_threshold: float = (-?[\d.]+)", cls_src),
        "retriever_py_sha256": hashlib.sha256(inspect.getsource(retriever_mod).encode()).hexdigest()[:16],
    }


# ------------------------------------------------------------------------------------------
# labels
# ------------------------------------------------------------------------------------------
def chunk_span_index(chunks, questions) -> Dict[str, Dict[int, List[int]]]:
    """For each question id: chunk_id -> list of evidence-span indices contained in that chunk.

    A span only counts in a chunk that comes from the span's declared document.
    """
    index: Dict[str, Dict[int, List[int]]] = {}
    for q in questions:
        per_chunk: Dict[int, List[int]] = {}
        for si, ev in enumerate(q["evidence"]):
            target = norm(ev["span"])
            for ch in chunks:
                if ch.metadata.get("title") != Path(ev["doc"]).stem:
                    continue
                if target in norm(ch.page_content):
                    per_chunk.setdefault(ch.metadata["chunk_id"], []).append(si)
        index[q["id"]] = per_chunk
    return index


def verify_labels(chunks, questions, span_index) -> List[str]:
    errors = []
    docs = {p.name: norm(p.read_text(encoding="utf-8")) for p in CORPUS_DIR.glob("*.md")}
    for q in questions:
        if q["answerable"] != bool(q["evidence"]):
            errors.append(f"{q['id']}: answerable flag inconsistent with evidence")
        for si, ev in enumerate(q["evidence"]):
            if ev["doc"] not in docs:
                errors.append(f"{q['id']}[{si}]: unknown doc {ev['doc']}")
            elif norm(ev["span"]) not in docs[ev["doc"]]:
                errors.append(f"{q['id']}[{si}]: span not found verbatim in {ev['doc']}: {ev['span']!r}")
            elif not any(si in spans for spans in span_index[q["id"]].values()):
                errors.append(f"{q['id']}[{si}]: span exists in doc but is split across chunks (no chunk contains it)")
    return errors


# ------------------------------------------------------------------------------------------
# metrics (deterministic, no LLM)
# ------------------------------------------------------------------------------------------
def score_ranking(retrieved_ids: List[int], n_spans: int, per_chunk: Dict[int, List[int]], k: int) -> Dict[str, Any]:
    top = retrieved_ids[:k]
    rel_flags = [1 if cid in per_chunk else 0 for cid in top]
    n_ret = len(top)
    covered = set()
    redundant = 0
    for cid in top:
        spans = set(per_chunk.get(cid, []))
        if spans and spans <= covered:
            redundant += 1  # relevant, but adds no new evidence (overlap / duplicate content)
        covered |= spans
    precision = sum(rel_flags) / n_ret if n_ret else 0.0
    recall = len(covered) / n_spans if n_spans else None
    mrr = next((1.0 / (i + 1) for i, f in enumerate(rel_flags) if f), 0.0)
    dcg = sum(f / math.log2(i + 2) for i, f in enumerate(rel_flags))
    n_rel_total = len(per_chunk)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(min(k, n_rel_total)))
    ndcg = dcg / idcg if idcg else 0.0
    return {
        "retrieved": n_ret,
        "precision": precision,
        "recall": recall,
        "mrr": mrr,
        "ndcg": ndcg,
        "irrelevant_chunks": n_ret - sum(rel_flags),
        "redundant_relevant_chunks": redundant,
        "missed_spans": sorted(set(range(n_spans)) - covered),
    }


def run_strategy(retriever, strategy: str, query: str, top_k: int):
    if strategy == "faiss":
        docs, ms = retriever.retrieve_faiss(query, top_k=top_k)
        return docs, ms, 0.0
    if strategy == "hybrid":
        docs, ms = retriever.retrieve_hybrid(query, top_k=top_k)
        return docs, ms, 0.0
    if strategy == "hybrid_rerank":
        docs, ret_ms, rr_ms = retriever.retrieve_hybrid_rerank(query, top_k=top_k)
        return docs, ret_ms, rr_ms
    raise ValueError(strategy)


def evaluate_retrieval(retriever, questions, span_index, strategies, k, repeats) -> Dict[str, Any]:
    results: Dict[str, Any] = {}
    for strategy in strategies:
        run_strategy(retriever, strategy, "warm up the models", k)  # load models outside timing
        per_q = []
        for q in questions:
            lat_total, lat_rr = [], []
            docs = []
            for _ in range(repeats):
                t0 = time.perf_counter()
                docs, ret_ms, rr_ms = run_strategy(retriever, strategy, q["question"], k)
                lat_total.append(ret_ms + rr_ms)
                lat_rr.append(rr_ms)
            ids = [d.metadata["chunk_id"] for d in docs]
            per_chunk = span_index[q["id"]]
            entry = {
                "id": q["id"], "category": q["category"], "question": q["question"],
                "answerable": q["answerable"],
                "relevant_chunk_ids": sorted(per_chunk),
                "retrieved_chunk_ids": ids,
                "retrieved_titles": [d.metadata.get("title") for d in docs],
                "retrieval_latency_ms": statistics.median(lat_total),
                "rerank_latency_ms": statistics.median(lat_rr),
            }
            if q["answerable"]:
                entry["at_k"] = {str(kk): score_ranking(ids, len(q["evidence"]), per_chunk, kk) for kk in REPORT_KS}
            else:
                entry["at_k"] = {str(kk): {"retrieved": len(ids[:kk]), "irrelevant_chunks": len(ids[:kk])}
                                 for kk in REPORT_KS}
            per_q.append(entry)
        results[strategy] = {"per_question": per_q, "summary": summarize(per_q)}
    return results


def summarize(per_q: List[Dict[str, Any]]) -> Dict[str, Any]:
    answerable = [e for e in per_q if e["answerable"]]
    unanswerable = [e for e in per_q if not e["answerable"]]
    lat = [e["retrieval_latency_ms"] for e in per_q]
    summary: Dict[str, Any] = {
        "n_answerable": len(answerable), "n_unanswerable": len(unanswerable),
        "retrieval_latency_ms": {"mean": mean(lat), "p50": percentile(lat, 50), "p95": percentile(lat, 95)},
        "rerank_latency_ms_mean": mean([e["rerank_latency_ms"] for e in per_q]),
        "at_k": {}, "by_category_at_5": {},
    }
    for kk in REPORT_KS:
        key = str(kk)
        m = {name: mean([e["at_k"][key][name] for e in answerable])
             for name in ("precision", "recall", "mrr", "ndcg", "irrelevant_chunks", "redundant_relevant_chunks", "retrieved")}
        m["unanswerable_mean_chunks_returned"] = mean([e["at_k"][key]["retrieved"] for e in unanswerable])
        summary["at_k"][key] = m
    cats = sorted({e["category"] for e in answerable})
    for c in cats:
        rows = [e for e in answerable if e["category"] == c]
        summary["by_category_at_5"][c] = {
            "n": len(rows),
            **{n: mean([e["at_k"]["5"][n] for e in rows]) for n in ("precision", "recall", "mrr", "ndcg")},
        }
    return summary


# ------------------------------------------------------------------------------------------
# optional: end-to-end generation with the production RAG agent + RAGAS judge
# ------------------------------------------------------------------------------------------
async def generate_answers(retriever_mod, retriever, questions, strategy, gen_k, pause):
    """Runs the real production RAG agent (real prompt/tools) against the eval retriever."""
    from langchain_core.callbacks import get_usage_metadata_callback
    import autonomiq.agents.rag_agent as rag_agent_mod
    from autonomiq.llm import get_configured_llm

    retriever.mode, retriever.k = strategy, gen_k
    captured: List[List[Any]] = []
    original_invoke = retriever.invoke

    def recording_invoke(query):
        docs = original_invoke(query)
        captured.append(docs)
        return docs

    retriever.invoke = recording_invoke
    rag_agent_mod.get_retriever = lambda *a, **kw: retriever
    ask = rag_agent_mod.build_rag_agent(get_configured_llm())

    rows = []
    for q in questions:
        captured.clear()
        with get_usage_metadata_callback() as usage_cb:
            t0 = time.perf_counter()
            try:
                answer = await ask.ainvoke({"question": q["question"]})
                err = None
            except Exception as exc:  # keep going; record the failure honestly
                answer, err = "", f"{type(exc).__name__}: {exc}"
            e2e_ms = (time.perf_counter() - t0) * 1000
        contexts = [d.page_content for docs in captured for d in docs]
        rows.append({
            "id": q["id"], "question": q["question"], "answer": str(answer), "error": err,
            "contexts": contexts, "retrieval_calls": len(captured),
            "retrieved_chunk_ids": [d.metadata["chunk_id"] for docs in captured for d in docs],
            "end_to_end_latency_ms": e2e_ms, "token_usage": dict(usage_cb.usage_metadata),
        })
        await asyncio.sleep(pause)
    retriever.invoke = original_invoke
    return rows


def build_judge_llm(provider: Optional[str], model: Optional[str]):
    from autonomiq.llm import _build_groq

    provider = provider or os.getenv("EVAL_JUDGE_PROVIDER") or ("groq" if os.getenv("GROQ_API_KEY") else "gemini")
    if provider == "groq":
        model = model or os.getenv("EVAL_JUDGE_MODEL") or os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        return _build_groq(model, int(os.getenv("EVAL_JUDGE_MAX_TOKENS", "4096"))), provider, model
    from langchain_google_genai import ChatGoogleGenerativeAI
    model = model or os.getenv("EVAL_JUDGE_MODEL") or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    return ChatGoogleGenerativeAI(model=model, google_api_key=key, max_output_tokens=4096), provider, model


def run_ragas(rows, questions_by_id, judge_provider, judge_model, price_in, price_out):
    try:
        from ragas import EvaluationDataset, evaluate
        from ragas.embeddings import LangchainEmbeddingsWrapper
        from ragas.llms import LangchainLLMWrapper
        from ragas.metrics import (AnswerCorrectness, Faithfulness, LLMContextPrecisionWithReference,
                                   LLMContextRecall, ResponseRelevancy)
    except ImportError as exc:
        return {"status": "unavailable", "reason": f"ragas not installed ({exc}). pip install -r eval/requirements-eval.txt"}
    from ragas.run_config import RunConfig
    from langchain_core.callbacks import get_usage_metadata_callback
    from langchain_core.embeddings import Embeddings
    from autonomiq.rag.embeddings import get_embeddings

    class _LocalEmbeddings(Embeddings):
        """Thin shim: ragas reads a string ``.model``; FastEmbed's ``.model`` is an object."""
        model = "sentence-transformers/all-MiniLM-L6-v2"

        def __init__(self):
            self._inner = get_embeddings()

        def embed_documents(self, texts):
            return self._inner.embed_documents(texts)

        def embed_query(self, text):
            return self._inner.embed_query(text)

    llm, provider, model = build_judge_llm(judge_provider, judge_model)
    ragas_llm = LangchainLLMWrapper(llm)
    ragas_emb = LangchainEmbeddingsWrapper(_LocalEmbeddings())  # local FastEmbed: no API cost

    # Unanswerable questions are scored deterministically (abstention), not by the judge: RAGAS
    # faithfulness treats a correct "the documentation does not say" as an unsupported claim (0.0).
    usable = [r for r in rows if not r["error"] and r["answer"].strip() and questions_by_id[r["id"]]["answerable"]]
    if not usable:
        return {"status": "unavailable", "reason": "no usable answers to judge",
                "generation_errors": {r["id"]: (r["error"] or "empty answer")[:300] for r in rows}}
    dataset = EvaluationDataset.from_list([
        {"user_input": r["question"], "response": r["answer"], "retrieved_contexts": r["contexts"] or [""],
         "reference": questions_by_id[r["id"]]["reference_answer"]} for r in usable])
    metrics = [LLMContextPrecisionWithReference(llm=ragas_llm), LLMContextRecall(llm=ragas_llm),
               Faithfulness(llm=ragas_llm), ResponseRelevancy(llm=ragas_llm, embeddings=ragas_emb, strictness=1),  # strictness=1: Groq rejects n>1
               AnswerCorrectness(llm=ragas_llm, embeddings=ragas_emb)]
    t0 = time.perf_counter()
    with get_usage_metadata_callback() as cb:
        result = evaluate(dataset, metrics=metrics, show_progress=False, raise_exceptions=False,
                          run_config=RunConfig(timeout=int(os.getenv("EVAL_JUDGE_TIMEOUT", "300")),
                                               max_workers=int(os.getenv("EVAL_JUDGE_WORKERS", "4"))))
    judge_secs = time.perf_counter() - t0
    df = result.to_pandas()
    usage = dict(cb.usage_metadata)
    in_tok = sum(u.get("input_tokens", 0) for u in usage.values())
    out_tok = sum(u.get("output_tokens", 0) for u in usage.values())
    cost = None
    if price_in is not None and price_out is not None:
        cost = in_tok / 1e6 * price_in + out_tok / 1e6 * price_out
    score_cols = [c for c in df.columns if c not in ("user_input", "response", "retrieved_contexts", "reference")]
    per_question = {}
    for r, (_, row) in zip(usable, df.iterrows()):
        per_question[r["id"]] = {c: (None if row[c] != row[c] else float(row[c])) for c in score_cols}
    return {
        "status": "ok", "judge_provider": provider, "judge_model": model, "judge_seconds": judge_secs,
        "judge_token_usage": usage or "unavailable (provider returned no usage metadata)",
        "judge_tokens": {"input": in_tok, "output": out_tok},
        "judge_cost_usd": cost if cost is not None else "unavailable (pass --price-in/--price-out per 1M tokens)",
        "means": {c: mean(list(v[c] for v in per_question.values())) for c in score_cols},
        "n_scored_per_metric": {c: sum(1 for v in per_question.values() if v[c] is not None) for c in score_cols},
        "note": "answerable questions only; None = judge call failed/timed out for that metric and is excluded from the mean",
        "per_question": per_question, "evaluated_ids": [r["id"] for r in usable],
    }


# ------------------------------------------------------------------------------------------
# main
# ------------------------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strategies", default=",".join(STRATEGIES))
    ap.add_argument("--k", type=int, default=5, help="top-k requested from each strategy (default 5)")
    ap.add_argument("--repeats", type=int, default=3, help="timing repeats per query; median is reported")
    ap.add_argument("--out", default=str(EVAL_DIR / "reports" / "baseline_results.json"))
    ap.add_argument("--question-ids", default="", help="comma separated subset")
    ap.add_argument("--limit", type=int, default=0, help="use only the first N (selected) questions")
    ap.add_argument("--generate", action="store_true", help="also run the production RAG agent (LLM tokens)")
    ap.add_argument("--judge", action="store_true", help="also score with RAGAS (implies --generate; LLM tokens)")
    ap.add_argument("--gen-k", type=int, default=4, help="k for generation runs (production default 4)")
    ap.add_argument("--judge-provider", choices=["groq", "gemini"], default=None)
    ap.add_argument("--judge-model", default=None)
    ap.add_argument("--price-in", type=float, default=None, help="USD per 1M input tokens (for cost estimate)")
    ap.add_argument("--price-out", type=float, default=None, help="USD per 1M output tokens")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between LLM calls (rate limits)")
    args = ap.parse_args()

    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    questions = golden["questions"]
    strategies = [s for s in args.strategies.split(",") if s]
    if args.question_ids:
        wanted = set(args.question_ids.split(","))
        questions = [q for q in questions if q["id"] in wanted]
    if args.limit:
        questions = questions[: args.limit]

    retriever, retriever_mod = build_eval_retriever(args.k)
    chunks = retriever.chunks
    span_index = chunk_span_index(chunks, golden["questions"])
    errors = verify_labels(chunks, golden["questions"], span_index)
    if errors:
        print("LABEL ERRORS:\n  " + "\n  ".join(errors))
        return 2

    report: Dict[str, Any] = {
        "meta": {
            "run_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "git": git_info(),
            "dataset_version": golden["dataset_version"],
            "dataset_sha256": sha256_of([GOLDEN_PATH]),
            "corpus_sha256": sha256_of(list(CORPUS_DIR.glob("*.md"))),
            "n_questions_total": len(golden["questions"]), "n_questions_run": len(questions),
            "k": args.k, "report_ks": list(REPORT_KS), "timing_repeats": args.repeats,
            "retrieval_config": retrieval_config(retriever_mod),
            "corpus": {"documents": len(list(CORPUS_DIR.glob("*.md"))), "chunks": len(chunks),
                       "chunk_chars_mean": mean([len(c.page_content) for c in chunks]),
                       "chunk_chars_max": max(len(c.page_content) for c in chunks)},
            "dependency_versions": dependency_versions(),
            "command": "python " + " ".join(sys.argv),
            "caches": "disabled (Redis off, RAG-result and embedding caches bypassed)",
            "metric_definitions": {
                "relevance": "chunk is relevant iff it contains >=1 manually written evidence span of the question",
                "precision@k": "relevant chunks / chunks actually returned in top-k (rerank may return fewer than k)",
                "recall@k": "fraction of the question's evidence spans contained in the union of top-k chunks",
                "mrr@k": "1/rank of the first relevant chunk (0 if none)",
                "ndcg@k": "binary gain, ideal = min(k, #relevant chunks) relevant at the top",
                "latency": "median of repeats; hybrid_rerank = hybrid retrieval + cross-encoder; cache bypassed",
                "unanswerable": "no evidence; excluded from P/R/MRR/NDCG; chunks returned are all irrelevant by definition",
            },
        },
        "label_verification": {"status": "ok", "questions_checked": len(golden["questions"])},
        "retrieval": evaluate_retrieval(retriever, questions, span_index, strategies, args.k, args.repeats),
        "generation": {"status": "not_run", "reason": "pass --generate/--judge; costs LLM tokens"},
    }

    if args.generate or args.judge:
        by_id = {q["id"]: q for q in golden["questions"]}
        report["generation"] = {"gen_k": args.gen_k, "strategies": {}}
        for strategy in strategies:
            rows = asyncio.run(generate_answers(retriever_mod, retriever, questions, strategy, args.gen_k, args.pause))
            in_tok = sum(u.get("input_tokens", 0) for r in rows for u in r["token_usage"].values())
            out_tok = sum(u.get("output_tokens", 0) for r in rows for u in r["token_usage"].values())
            block: Dict[str, Any] = {
                "answers": rows,
                "e2e_latency_ms": {"mean": mean([r["end_to_end_latency_ms"] for r in rows]),
                                   "p95": percentile([r["end_to_end_latency_ms"] for r in rows], 95)},
                "agent_tokens": {"input": in_tok, "output": out_tok,
                                 "per_query_mean": (in_tok + out_tok) / len(rows) if rows else None},
                "errors": [r["id"] for r in rows if r["error"]],
            }
            abst = [(by_id[r["id"]]["answerable"], ABSTAIN_RE.search(r["answer"]) is not None) for r in rows]
            block["abstention"] = {  # deterministic, judge-free
                "correct_abstentions": sum(1 for ans, ab in abst if not ans and ab),
                "n_unanswerable": sum(1 for ans, _ in abst if not ans),
                "false_abstentions_on_answerable": [r["id"] for r, (ans, ab) in zip(rows, abst) if ans and ab],
                "pattern": ABSTAIN_RE.pattern}
            if args.price_in is not None and args.price_out is not None:
                block["agent_cost_usd"] = in_tok / 1e6 * args.price_in + out_tok / 1e6 * args.price_out
            if args.judge:
                block["ragas"] = run_ragas(rows, by_id, args.judge_provider, args.judge_model, args.price_in, args.price_out)
            report["generation"]["strategies"][strategy] = block

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print_summary(report)
    print(f"\nSaved {out}")
    return 0


def print_summary(report: Dict[str, Any]) -> None:
    c = report["meta"]["corpus"]
    print(f"\ncorpus: {c['documents']} docs, {c['chunks']} chunks | questions run: {report['meta']['n_questions_run']}")
    print(f"{'strategy':<15}{'K':>3}{'P@K':>8}{'R@K':>8}{'MRR':>8}{'NDCG':>8}{'irrel':>7}{'redund':>8}{'ret p50':>9}{'ret p95':>9}")
    for strat, block in report["retrieval"].items():
        s = block["summary"]
        for kk in report["meta"]["report_ks"]:
            m = s["at_k"][str(kk)]
            f = lambda v: "  n/a " if v is None else f"{v:7.3f}"
            print(f"{strat:<15}{kk:>3}{f(m['precision'])}{f(m['recall'])}{f(m['mrr'])}{f(m['ndcg'])}"
                  f"{m['irrelevant_chunks'] or 0:7.2f}{m['redundant_relevant_chunks'] or 0:8.2f}"
                  f"{s['retrieval_latency_ms']['p50']:9.1f}{s['retrieval_latency_ms']['p95']:9.1f}")


if __name__ == "__main__":
    raise SystemExit(main())
