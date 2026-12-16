# AutonomIQ: Technical Project Review

A natural-language analyst over a live PostgreSQL printing-press database and an indexed document
knowledge base. This review covers the architecture, how retrieval (RAG) was evaluated and
improved, what keeps responses fast, and what is still open.

Everything below is taken from the code in this repository. Where something was not measured,
it says so.

---

## 1. What the system does

A user asks a question in plain language. The system decides whether it needs the database,
the documents, or both, gathers the facts, and returns a structured report:
summary, key figures, chart, and a sortable table.

| Layer | Technology |
|---|---|
| API | FastAPI, `autonomiq.server:app`, port 8001. Routes under `/api`: `health`, `chat`, `chat/stream` (SSE), `documents`, `upload` |
| Orchestration | LangGraph `create_react_agent`: one supervisor plus specialist agents exposed as tools (schema, query, analytics, RAG) |
| Database access | **MCP only**: `mcp-postgres-server` over stdio, a persistent session opened at startup via `langchain-mcp-adapters`. The app never opens its own DB connection |
| Retrieval | FastEmbed `all-MiniLM-L6-v2` embeddings, FAISS vector index, custom BM25 index, Reciprocal Rank Fusion, cross-encoder reranker (`Xenova/ms-marco-MiniLM-L-6-v2`) |
| LLM | LiteLLM `Router` wrapped by `ChatLiteLLMRouter` (retries, timeouts, fallback) |
| Cache | Redis Cloud with an in-memory TTL fallback |
| Observability | Langfuse tracing on agents, tools and guardrail outcomes |
| Safety | Four guardrail layers (input, code-request blocking, PII, output) plus a read-only SQL gate |
| Frontend | React 18, Vite 6, TypeScript (strict), Tailwind 3, Recharts, react-markdown |

### Request flow

```
Browser ──SSE──> /api/chat/stream
   1. Input guardrails (validation, code-request block, PII)      rejects in ~10 ms, no LLM call
   2. Response cache lookup (120 s TTL)                           hit: streams the stored answer, no LLM/MCP
   3. Supervisor (LangGraph ReAct) picks specialist tools
        ├─ ask_query_agent / ask_analytics_agent
        │     SQL cache -> (miss) fast LLM writes SQL -> read-only gate -> MCP query tool -> sanitize
        └─ ask_rag_agent
              embedding cache -> FAISS + BM25 -> RRF -> cross-encoder rerank -> chunks
   4. Supervisor synthesizes the report in a fixed template
   5. Output guardrail buffer scans streamed tokens, then tokens go out over SSE
Frontend parses the markdown into summary / metrics / chart / table
```

---

## 2. Main components

### 2.1 Multi-agent orchestration
The supervisor has a routing prompt: database questions go straight to the query or analytics
agent (never schema first), document questions go to the RAG agent, hybrid questions consult
both once. It makes one tool call per area, which caps the number of LLM round trips. The
response template (Executive Summary / Key Metrics / Data Table / Analytical Insights) is fixed
so the UI can parse it deterministically.

### 2.2 MCP database path
- A single persistent MCP session is opened in the FastAPI lifespan, so there is no
  process-spawn cost per request.
- The schema is introspected once through MCP (`list_tables`, describe, row estimates) and
  summarized into a compact string that is held in memory. It is warmed at startup, so the first
  user query skips introspection.
- Generated SQL must pass a read-only gate (only `SELECT`/`WITH`; `DROP`, `DELETE`, `UPDATE`,
  `INSERT`, `ALTER`, `TRUNCATE`, `GRANT`, `REVOKE` are rejected) before it reaches the MCP query tool.

### 2.3 Hybrid retrieval
`HybridRetriever` supports three strategies, so they can be compared:
1. **FAISS**: dense similarity search.
2. **Hybrid**: FAISS top 10 + BM25 top 10 fused with Reciprocal Rank Fusion (k=60, equal 0.5
   weights, BM25 matches with score 0 dropped).
3. **Hybrid + rerank** (opt-in with `RETRIEVAL_MODE=hybrid_rerank`): the top `RERANK_POOL` (10)
   hybrid candidates are scored by a cross-encoder, then filtered (see 3.3).

**The default mode is `hybrid`** (`RETRIEVAL_MODE` defaults to `hybrid`). Reranking is more
precise but costs about 130-210 ms per query on CPU, so it is off unless you turn it on.

Chunking is 750 characters with 150 overlap.

### 2.4 LLM layer (LiteLLM)
- `Router` with `num_retries` (default 2), per-call `timeout` (default 60 s), and a
  `primary -> fallback` mapping.
- Provider selection is environment-driven (`llm.py`):
  - Groq primary + Gemini fallback (original behaviour).
  - Groq primary + OpenRouter fallback when `OPENROUTER_API_KEY` and `OPENROUTER_FALLBACK_MODEL` are set.
  - OpenRouter alone when `OPENROUTER_MODEL` is also set.
- `ChatLiteLLMRouter` exposes the router as a LangChain chat model, so LangGraph tool calling,
  `astream_events` and Langfuse callbacks work unchanged.
- A separate **fast model** (`get_fast_llm`, default `openai/gpt-oss-20b`) handles the
  intermediate SQL-writing step; the larger model is only used for supervisor reasoning/synthesis.

### 2.5 Guardrails
1. **Input**: structure and length checks.
2. **Code blocking**: refuses general programming requests while allowing SQL and analytics.
3. **PII**: emails, phones, addresses, credentials, card numbers.
4. **Output**: a streaming buffer scans tokens before they leave the server, masks PII and blocks credentials.

Violations are recorded on the Langfuse span.

---

## 3. How RAG was evaluated and improved

### 3.1 Evaluation harness (`backend/eval/`)
- **Eval-only corpus**: 18 markdown documents -> 37 chunks, kept apart from the production
  `rag/documents/`. It includes deliberately hard material: a conflicting archived returns policy,
  a festive-promotion conflict, table-heavy pricing and turnaround documents, and 8 distractor
  documents so that top-K is not trivially saturated.
- **Golden set** (`golden_set.json`, v1.0, 38 questions): 33 answerable and 5 unanswerable.
  Answerable categories: factual (11), table/numeric (7), multi-document (4), multi-hop (4),
  ambiguous (3), conflicting (4). Each question has hand-written evidence spans and a
  reference answer.
- **Relevance labelling**: a chunk is relevant if it contains at least one evidence span
  (whitespace- and case-normalised). Labels are deterministic and need no LLM judge.
- **Metrics**: Precision@K, Recall@K, MRR, NDCG@K, p50/p95 retrieval latency (median of 3
  repeats), irrelevant chunks per query, and chunks returned for unanswerable questions.
- **Same code path as production**: `get_retriever(rebuild=True)` with runtime patches (eval
  corpus directory, in-memory FAISS, caches off, `REDIS_URL=""`, Langfuse tracing off), so scores
  reflect the real retriever and not a copy of it.
- **RAGAS** (faithfulness, answer relevancy, context precision/recall, answer correctness) is
  wired in as an optional step (`--generate --judge`). It lives in an isolated `.venv-eval` so
  production never depends on it. The judge uses the existing Groq/Gemini config, with no
  hardcoded keys.

### 3.2 Baseline findings (original rule, K=5, 33 answerable)

| Strategy | P@5 | R@5 | MRR | NDCG | p50 / p95 |
|---|---|---|---|---|---|
| FAISS | 0.279 | 0.965 | 0.915 | 0.915 | 2.2 / 3.9 ms |
| Hybrid | 0.291 | 0.990 | 0.874 | 0.910 | 2.3 / 4.7 ms |
| Hybrid + rerank (opt-in) | 0.819 | 0.889 | 0.970 | 0.890 | 203 / 318 ms |

Reading: dense and hybrid retrieval have excellent recall but poor precision, because they
always return K chunks. The reranker removes irrelevant chunks, so precision roughly triples and
the right chunk is ranked first (MRR 0.97), but it **lost recall** (0.99 -> 0.89), most visibly on
multi-document questions (recall 0.42), and it cost about 200 ms.

### 3.3 Root-cause analysis and fix
- **Not the candidate pool**: the hybrid top 10 already contained 100% of the evidence;
  pools of 15 and 20 changed nothing.
- **Cause of the recall loss**: a per-chunk absolute score floor (-6.0) plus a 5-point
  margin below the best score. The MS-MARCO cross-encoder scores "second-fact" chunks and table
  rows low even when they are needed, so they were cut.
- **Cause of the latency**: the cross-encoder runs on CPU at about 21-27 ms per chunk.
  Embedding + FAISS + BM25 together cost about 3 ms. Thread count and batch size did not help; a
  12-layer model was 2x slower; two smaller alternatives ranked worse.
- **Fix** (`retrieve_hybrid_rerank`):
  - Replaced the per-chunk floor with a **query-level gate**: if the best cross-encoder score is
    below -6.0, the query is treated as unanswerable and returns no chunks.
  - Kept chunks within `RERANK_MARGIN` (5.0) of the best score, capped at `top_k`.
  - Made `RERANK_POOL` and `RERANK_MARGIN` environment-tunable; the cache key was bumped to
    `rerank-v2` so stale results are never served.
- Offline sweeps over dev and test halves showed no rule dominating everywhere, but
  margin-5 with no floor plus the gate dominated the old rule.

### 3.4 After (current code, K=5, `hybrid_rerank` mode)

| Metric | Baseline | After (pool 10) | After (pool 6, opt-in) |
|---|---|---|---|
| Precision@5 | 0.819 | 0.824 | 0.830 |
| Recall@5 | 0.889 | 0.914 | 0.914 |
| MRR@5 | 0.970 | 0.970 | 0.970 |
| NDCG@5 | 0.890 | 0.909 | 0.909 |
| Chunks returned for unanswerable questions | 1.0 | 0.0 | 0.0 |
| Multi-document recall | 0.42 | 0.62 | not recorded |
| p50 / p95 latency | 203 / 318 ms | 207 / 267 ms | 128 / 174 ms |

Per question versus baseline: 2 improved, 0 regressed, 31 unchanged, plus one unanswerable
question that now correctly returns nothing. FAISS and hybrid scores are identical before and
after, so they act as a control: only the rerank rule changed. Eleven offline tests cover the
retriever logic with a fake vector store and cross-encoder.

### 3.5 What was and was not established (be careful quoting these)
- Retrieval metrics are deterministic and reproducible; an identical rerun gave identical chunk IDs.
- The gains are modest. Recall +2.5 points, NDCG +1.9 points, and the main clear win is
  abstaining on unanswerable questions.
- **RAGAS generation metrics were never run before and after**, because of Groq token quota, and
  no old-code generation outputs exist. So faithfulness before/after is **not established**.
- The fuller quantitative report requested later (abstention counts, relevant chunks discarded,
  controlled `RERANK_MARGIN` / `RERANK_POOL` sweeps, false-abstention check) was **not completed**.
  An offline sweep suggests the -6.0 gate is safe on this dataset (best score for answerable
  questions was never below -3.8; unanswerable best scores were at or below -7.0), but that
  is not a formal result.
- The 38-question set is small and hand-built; treat the numbers as a regression guard, not as
  production accuracy.
- `RERANK_POOL=6` is faster (p50 128 ms) with equal or better scores on this set, but it is not
  the default; that is still an open decision.

---

## 4. What makes responses fast

| Mechanism | Where | Effect |
|---|---|---|
| **Streaming (SSE)** | `/api/chat/stream`, `astream_events` | First tokens and live status ("Querying PostgreSQL database...") appear before the full answer exists |
| **Response cache** | Redis, SHA-256 key over normalised messages, 120 s TTL | A repeated question skips every LLM and MCP call and replays instantly |
| **SQL result cache** | Redis, 600 s TTL | Skips LLM SQL generation and the DB round trip (the code documents about 1.6 s saved) |
| **RAG result cache** | Redis, 3600 s TTL, invalidated on document upload | Skips retrieval and rerank |
| **Embedding cache** | Redis, 24 h TTL (`CachedFastEmbedEmbeddings`) | Skips re-embedding repeated queries |
| **Resilient cache** | In-memory TTL fallback if Redis is missing or down | The app never fails because of the cache |
| **Fast model for SQL** | `get_fast_llm` (`gpt-oss-20b`) | Intermediate step runs on a smaller, quicker model |
| **Warm-up at startup** | `lifespan` | LLM connection warmed (DNS/TLS), schema summary pre-built, persistent MCP session, embedding and rerank models loaded once |
| **One call per area** | Supervisor prompt | Caps LLM round trips |
| **Bounded outputs** | `GROQ_MAX_TOKENS=600`, a prompt under 200 words, `reasoning_effort=low` for gpt-oss | Fewer generated tokens, so lower latency |
| **Early rejection** | Input guardrails | Bad or off-topic requests return in about 10 ms |
| **Frontend** | Recharts loaded lazily, manual vendor chunks, token updates batched with `requestAnimationFrame` | Faster first load and smooth streaming |

Measured in this repo: retrieval is about 3 ms in the default `hybrid` mode and about 130-210 ms
with `hybrid_rerank` (CPU). Live checks after the LiteLLM change: a RAG answer in about 2.0 s, a DB query through MCP
in about 1.6 s, and a guardrail rejection in about 0.01 s. These are single-machine timings, not a load test.

---

## 5. Notable work done in this project phase

1. **RAG evaluation harness and corpus** (section 3), with 11 retriever tests.
2. **Rerank rule fix** (query-level gate and relative margin) and duplicate cache code collapsed
   into two helpers.
3. **LiteLLM migration**: custom Groq/Gemini wrappers replaced by one Router (`llm.py`
   142 -> 111 lines). Dependencies went from 18 to 17 direct (dropped `langchain`,
   `langchain-groq`, `langchain-google-genai`; added `litellm`, `langchain-litellm`).
   Retrieval was verified identical on 114/114 per-question checks, and 12 new offline tests
   cover the LLM config (26 tests pass in total).
4. **OpenRouter support** as an optional fallback or primary provider.
5. **Frontend redesign** ("press proof" identity): two themes (Paper, Ink), self-hosted
   IBM Plex Sans and Newsreader, ruled report sections instead of cards, accessible controls,
   reduced-motion support, rupee display (₹) for all money values, and about 800 fewer lines of
   components and CSS.

---

## 6. Open issues and risks

| Issue | Detail |
|---|---|
| **Daily LLM quota** | Groq free tier: `openai/gpt-oss-120b` allows 100 requests/day per *organization*, so new keys in the same account do not help. Use `GROQ_MODEL=openai/gpt-oss-20b` or a fallback provider |
| **Fallback coverage** | Gemini fallback was only tested offline and with a substitute model. The OpenRouter Gemma fallback is untested live and was rate-limited upstream once. Free models may not support tool calling reliably |
| **Unusable model** | `nvidia/nemotron-3.5-decision-8b:free` is a "decisions" model; OpenRouter does not serve it on the chat endpoint |
| **Faithfulness** | The supervisor template once produced a RAG claim not present in the document ("undamaged and with all accessories"). The fixed template pressures the model to fill sections |
| **Currency** | The model writes `$`; the UI swaps `$` before a number for `₹` for display only. The database values themselves carry no currency |
| **Insights hidden** | The UI no longer shows "Analytical Insights" (the model's bullets were rendering with raw `**` marks). The backend still generates them, which costs tokens |
| **Chart scales** | A chart with series of very different magnitudes (revenue versus count) squashes the smaller one |
| **Secrets** | API keys pasted into chat sessions should be treated as exposed and rotated. Nothing is hardcoded in the repository (checked). Real keys live only in the git-ignored `.env` |
| **Settings not persisted** | The working Groq-20b + OpenRouter-Gemma setup was started with temporary environment variables. To keep it, set them in `backend/.env` |
| **Eval size** | 38 questions on a synthetic corpus: good for regressions, not a claim about real-world accuracy |

---

## 7. How to run and verify

```bash
# backend (port 8001)
cd backend && .venv/bin/autonomiq-server

# frontend (port 5173, proxies /api to 8001)
cd frontend && npm run dev

# tests (26, offline)
cd backend && .venv/bin/python -m pytest tests -q

# retrieval evaluation (deterministic, no LLM needed)
cd backend && python eval/run_eval.py --out eval/reports/after_results.json
```

Reports: `backend/eval/reports/before_after_report.md` (generated) and the JSON result files next to it.
