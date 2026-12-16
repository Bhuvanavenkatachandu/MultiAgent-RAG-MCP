# Before / After Retrieval Report

Dataset v1.0 (38 questions; 33 answerable, 5 unanswerable), eval corpus 18 docs / 37 chunks. Retrieval metrics are deterministic and judge-free; evidence-span labels were written by hand.

**Generation metrics (Faithfulness, Answer Relevancy, Answer Correctness, Context Precision/Recall, end-to-end latency, tokens, cost) are UNAVAILABLE for both baseline and after.** The full RAGAS run was not executed: it needs roughly 300K+ judge tokens per strategy, more than the 200K tokens/day limit of the configured Groq model, and was not approved. A 3-question smoke test validated the pipeline only and is not a baseline.

## 1. Hybrid + rerank: before vs after (K=5)

Columns: Baseline = original rule; After = new rule, pool 10 (default); After(pool 6) = new rule, `RERANK_POOL=6` (opt-in).

| Metric | Baseline | After | After (pool 6) | Change (After / pool 6) |
|---|---|---|---|---|
| Precision@5 | 0.819 | 0.824 | 0.830 | +0.5 pp / +1.2 pp |
| Recall@5 | 0.889 | 0.914 | 0.914 | +2.5 pp / +2.5 pp |
| MRR@5 | 0.970 | 0.970 | 0.970 | +0.0 pp / +0.0 pp |
| NDCG@5 | 0.890 | 0.909 | 0.909 | +1.9 pp / +1.9 pp |
| Irrelevant chunks / query | 0.58 | 0.58 | 0.52 | +0% / -11% |
| Chunks returned for unanswerable Qs | 1.0 | 0.0 | 0.0 | -100% / -100% |
| Retrieval p50 (ms) | 203 | 207 | 128 | +2% / -37% |
| Retrieval p95 (ms) | 318 | 267 | 174 | -16% / -45% |

Scores are in absolute units (percentage-point change shown); latency and counts show percentage change. Latency is single-process CPU, median of 3 repeats per query, caches disabled.

## 2. All strategies

| Strategy | P@5 base→after | R@5 base→after | MRR base→after | NDCG base→after | p50 ms base→after |
|---|---|---|---|---|---|
| faiss | 0.279 → 0.279 | 0.965 → 0.965 | 0.915 → 0.915 | 0.915 → 0.915 | 2.2 → 2.1 |
| hybrid | 0.291 → 0.291 | 0.990 → 0.990 | 0.874 → 0.874 | 0.910 → 0.910 | 2.3 → 2.5 |
| hybrid_rerank | 0.819 → 0.824 | 0.889 → 0.914 | 0.970 → 0.970 | 0.890 → 0.909 | 203.3 → 206.7 |

FAISS and hybrid code paths were not changed; their scores are identical (differences in latency are timing noise). This is a useful control: only the rerank selection rule moved the metrics.

## 3. By category (hybrid + rerank, K=5, P / R)

| Category | n | Baseline | After |
|---|---|---|---|
| ambiguous | 3 | 0.53 / 0.83 | 0.53 / 0.83 |
| conflicting | 4 | 0.94 / 1.00 | 0.94 / 1.00 |
| factual | 11 | 0.89 / 1.00 | 0.89 / 1.00 |
| multi_document | 4 | 0.88 / 0.42 | 0.92 / 0.62 |
| multi_hop | 4 | 0.88 / 0.79 | 0.88 / 0.79 |
| table_numeric | 7 | 0.69 / 1.00 | 0.69 / 1.00 |

## 4. Per-question (hybrid + rerank, K=5)

Faithfulness / answer correctness / unsupported-claim columns require the judge run and are unavailable.

| ID | Question | Relevant chunk IDs | Retrieved (before) | Retrieved (after) | P before→after | R before→after | Status | Faithfulness / correct / unsupported |
|---|---|---|---|---|---|---|---|---|
| f01 | How much extra does next-day rush production cost? | [9] | [9] | [9] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| f02 | How quickly will I receive a digital proof? | [8] | [24, 8] | [24, 8] | 0.50→0.50 | 1.00→1.00 | unchanged | unavailable |
| f03 | What is the maximum weight of a single parcel? | [3] | [3] | [3] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| f04 | What bleed do my print files need? | [32] | [32] | [32] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| f05 | When is the support desk open? | [27] | [27] | [27] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| f06 | How long are my print files stored? | [24] | [24] | [24] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| f07 | Which payment methods do you accept? | [17] | [17] | [17] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| f08 | Can flyers be laminated? | [33] | [33] | [33] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| f09 | What is the widest material the large format printer can han | [33] | [33, 26, 10] | [33, 26, 10] | 0.33→0.33 | 1.00→1.00 | unchanged | unavailable |
| f10 | How does the loyalty credit work? | [27] | [27] | [27] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| f11 | How much does a hard-copy proof cost and is a digital proof  | [24] | [24] | [24] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| n01 | What is the price of 500 double-sided A5 flyers before GST? | [12] | [12, 13] | [12, 13] | 0.50→0.50 | 1.00→1.00 | unchanged | unavailable |
| n02 | What is the shipping charge and delivery time to the Metro z | [2] | [2, 3, 28] | [2, 3, 28] | 0.33→0.33 | 1.00→1.00 | unchanged | unavailable |
| n03 | Which volume discount applies to an order of 6,000 flyers? | [13] | [13, 14] | [13, 14] | 0.50→0.50 | 1.00→1.00 | unchanged | unavailable |
| n04 | What GST rate applies to a saddle-stitched booklet order? | [13] | [13, 12] | [13, 12] | 0.50→0.50 | 1.00→1.00 | unchanged | unavailable |
| n05 | How long does a 150-page booklet take to produce? | [8] | [8] | [8] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| n06 | What tolerance applies to the delivered quantity of a run of | [23] | [23] | [23] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| n07 | I approved my proof and now want to cancel before printing s | [16] | [16] | [16] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| d01 | How many parcels will a 40 kg order be split into, and what  | [2, 3] | [3] | [3] | 1.00→1.00 | 0.50→0.50 | unchanged | unavailable |
| d02 | A customer no longer wants the custom banners they ordered.  | [34, 35] | [35] | [35] | 1.00→1.00 | 0.33→0.33 | unchanged | unavailable |
| d03 | I want 250 A4 tri-fold brochures. What do they cost, how lon | [8, 9, 12] | [12, 19] | [12, 19, 9] | 0.50→0.67 | 0.33→0.67 | improved | unavailable |
| d04 | My artwork was in RGB and my brochure colours look dull. Can | [23, 32] | [32] | [32, 23] | 1.00→1.00 | 0.50→1.00 | improved | unavailable |
| m01 | How many business days will a brochure order take to produce | [8, 9] | [9] | [9] | 1.00→1.00 | 0.50→0.50 | unchanged | unavailable |
| m02 | A corporate account customer orders 6,000 flyers. Which disc | [13, 14] | [14, 13] | [14, 13] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| m03 | I approve the proof for 100 matte business cards at 9:00 and | [9, 12] | [9] | [9] | 1.00→1.00 | 0.67→0.67 | unchanged | unavailable |
| m04 | I am reordering an identical brochure job I printed 8 months | [8, 14] | [14, 34, 8, 16] | [14, 34, 8, 16] | 0.50→0.50 | 1.00→1.00 | unchanged | unavailable |
| x01 | Do you ship to the United States? | [] | [3] | [] | n/a | n/a | improved (fewer irrelevant) | unavailable |
| x02 | What is the price of a custom 3D embossed wedding invitation | [] | [35] | [] | n/a | n/a | improved (fewer irrelevant) | unavailable |
| x03 | Is there a student discount? | [] | [13] | [] | n/a | n/a | improved (fewer irrelevant) | unavailable |
| x04 | How long does foil stamping last before it wears off? | [] | [26] | [] | n/a | n/a | improved (fewer irrelevant) | unavailable |
| x05 | Who is the account manager for the Mumbai region? | [] | [2] | [] | n/a | n/a | improved (fewer irrelevant) | unavailable |
| a01 | How long does delivery take? | [2, 8] | [2, 35, 31, 4, 3] | [2, 35, 31, 4, 3] | 0.20→0.20 | 0.50→0.50 | unchanged | unavailable |
| a02 | What is the refund period? | [34, 35] | [31, 35, 34, 36, 16] | [31, 35, 34, 36, 16] | 0.40→0.40 | 1.00→1.00 | unchanged | unavailable |
| a03 | Can I cancel my order? | [16] | [16] | [16] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| c01 | Within how many days of delivery must a defective print job  | [31, 34] | [34, 31] | [34, 31] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| c02 | What is the return window and restocking fee for standard st | [31, 35] | [35, 31] | [35, 31] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |
| c03 | What is the minimum order value for free shipping? | [2, 3, 28] | [3, 28, 15, 2] | [3, 28, 15, 2] | 0.75→0.75 | 1.00→1.00 | unchanged | unavailable |
| c04 | How long do refunds take and when is manager approval needed | [31, 35] | [31, 35] | [31, 35] | 1.00→1.00 | 1.00→1.00 | unchanged | unavailable |

Answerable questions: 2 improved, 0 regressed or mixed, 31 unchanged.

## 5. Regression analysis (not hidden)

- No answerable question lost precision or recall versus baseline.
- **No latency win at the default setting**: pool 10 p50 is statistically unchanged (cross-encoder cost is linear in candidates, ~21-27 ms/chunk). Latency only improves with the opt-in `RERANK_POOL=6` (about 38% lower p50/p95), validated on a 37-chunk corpus only.
- **Precision@5 for FAISS/hybrid remains ~0.29** by construction: they always return 5 chunks while a question has ~1.5 relevant ones. This is not a defect to "fix" by dropping chunks; reranked selection is the only precision lever.
- **Multi-document recall is still the weak point** (0.42→0.62 under rerank, vs 0.92 under plain hybrid): the second fact's chunk often scores >5 logits below the first, or is a table row the MS-MARCO cross-encoder scores low. Raising the margin to 8 gives R@5 0.975 but P@5 0.629, so the trade-off is real, not removed.
- **Abstention gate risk**: returning no chunks when the best score is below -6.0 relies on only 5 unanswerable questions for validation. On this set the best unanswerable score is -7.0 and the lowest best-relevant score is -3.8, but a real query with only low-scoring (e.g. tabular) evidence could be falsely abstained.
- Token consumption and cost: unchanged for retrieval (no extra LLM calls); generation tokens not measured at scale.

## 6. What was tested and found not to help

- **Larger candidate pools (15, 20)**: no effect; hybrid top-10 already holds 100% of the evidence spans.
- **Protecting hybrid top-N candidates** against the reranker's cut: raises recall to 0.95-0.98 but drops P@5 to 0.44-0.60.
- **Gap/elbow cut-offs, absolute-only floors, fixed rerank top-3/4/5, RRF of hybrid and rerank ranks**: all sit on or below the same precision/recall frontier (see below).
- **Other rerankers**: MiniLM-L-12 is 2x slower for the same Recall@5; Jina tiny/turbo rank worse (MRR 0.900/0.949 vs 0.970). Production reranker kept.
- **Cross-encoder threads/batch size**: threads 4 or 8 give no gain over default; batch_size=4 about 16% faster in isolation, not adopted.
- Selection-rule sweep (pool 10, same scores; dev/test = even/odd question halves): margin 4: P .849 R .914; margin 5: .824/.914; margin 6: .763/.934; gap>6: .694/.965; margin 8: .629/.975; unfiltered top-5: .285/.975.

## 7. Final engineering summary

**Kept (measured):** replace the per-chunk -6 floor with a query-level gate on the best score and keep the existing 5-point relative margin. Recall@5 0.889→0.914, Precision@5 0.819→0.824, NDCG@5 0.890→0.909, unanswerable questions now get 0 chunks instead of 1 irrelevant chunk, multi-document recall 0.42→0.62. Dev/test halves agree. No new tuned constants.
**Also changed (not a quality claim):** rerank cache key bumped to `rerank-v2` so results cached under the old rule are not served; pool and margin made env-configurable with unchanged defaults.
**Not shown:** any faithfulness improvement. The retrieval change plausibly helps faithfulness (fewer distractors, explicit empty-context abstention), but this is unmeasured until the RAGAS run is done.
**Next:** run RAGAS with a subset/cheaper judge or a second provider; consider query decomposition or neighbouring-chunk expansion for multi-document recall; consider a table-aware chunker for table rows; validate the gate on more unanswerable questions; decide on `RERANK_POOL=6`.

## 8. Reproducibility

- Code version: git `af83460` + uncommitted changes (working tree already contained a large rename/refactor); baseline run on `af83460` with the original `retriever.py`.
- Dataset: v1.0 sha256 `fa39f82bd4fbc974`; corpus sha256 `d07e72ca3d26878c`.
- Embedding: sentence-transformers/all-MiniLM-L6-v2 (FastEmbed). Chunking: 750 chars / 150 overlap, separators ["\n\n", "\n", ". ", " "].
- Retrieval: BM25(k1=1.5, b=0.75) + FAISS, RRF k=60, 10 candidates per side. Rerank: Xenova/ms-marco-MiniLM-L-6-v2, pool 10, margin 5.0, gate -6.0.
- LLM / judge: not used for any number in this report (judge: openai/gpt-oss-120b via Groq was only used in a smoke test).
- Dependencies: {"langchain-core": "1.8.4", "langchain-community": "0.4.2", "langchain-text-splitters": "1.1.3", "faiss-cpu": "1.16.0", "fastembed": "0.9.1", "numpy": "2.5.5", "ragas": "0.4.4", "langchain-groq": "1.2.0", "langchain-google-genai": "4.5.2", "python": "3.14.4"}
- Commands: `python eval/run_eval.py --out eval/reports/baseline_results.json` (baseline, original code); `python eval/run_eval.py --out eval/reports/after_results.json` (after); `RERANK_POOL=6 python eval/run_eval.py --out eval/reports/after_results_pool6.json`. Run from `backend/` in `.venv-eval`.
- Note: baseline_results.json meta lacks `rerank_pool`/`rerank_margin` fields because the harness recorded them only after the change; the baseline used pool 10, margin 5.0 and a per-chunk floor of -6.0 (read from the original source).
