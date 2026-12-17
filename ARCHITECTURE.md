# AutonomIQ Architecture

This document explains how **AutonomIQ** — the PostgreSQL + RAG data analyst — is put together, why the pieces are separated the way they are, and where to extend it.

---

## System overview

```
┌──────────────────────────────────────────────────────────────────┐
│ Browser                                                          │
│ React 18 + Vite + Tailwind + Recharts                            │
│  • chat shell / theme / streaming UI                             │
│  • Markdown, KPI cards, charts, sortable tables                  │
└───────────────────────────────┬──────────────────────────────────┘
                                │ REST + SSE
┌───────────────────────────────▼──────────────────────────────────┐
│ FastAPI (server.py)                                              │
│  lifespan: LLM → MCP session → specialist agents → supervisor    │
│  routers: chat, documents, health                                │
└───────────────────────────────┬──────────────────────────────────┘
                                │
┌───────────────────────────────▼──────────────────────────────────┐
│ LangGraph supervisor                                             │
│  ask_schema_agent / ask_query_agent / ask_analytics_agent        │
│  ask_rag_agent                                                   │
└───────────────┬───────────────────────────────┬──────────────────┘
                │                               │
┌───────────────▼──────────────┐  ┌─────────────▼──────────────────┐
│ PostgreSQL via MCP           │  │ Hybrid RAG                     │
│ mcp-postgres-server (stdio)  │  │ FAISS + BM25 + optional        │
│ query / describe_table / …   │  │ cross-encoder reranking        │
└──────────────────────────────┘  └────────────────────────────────┘
                │                               │
                └───────────────┬───────────────┘
                                ▼
                    Guardrails + LLM synthesis
```

---

## Backend modules

### `server.py` — app shell

Owns the FastAPI app and the `lifespan` context. Startup order:

1. Configure Hugging Face authentication.
2. Check Langfuse connectivity (optional).
3. Build the LLM (Groq primary with a fast SQL model, Gemini fallback if configured).
4. **Warm the provider connection** (DNS/TLS) with a tiny time-bounded LLM call (`WARM_LLM_ON_STARTUP`).
5. Open a persistent PostgreSQL MCP session and load its tools.
6. Build database tools, the RAG tool, and the supervisor.
7. **Warm the live schema cache** so the first user query skips MCP introspection.
8. Serve requests; on shutdown flush Langfuse and close the MCP session.

Endpoints live in `api/routes_*.py`; `server.py` only wires routers and middleware.

### `runtime.py` — shared wiring and state

Keeps process-wide mutable state in one dict so routers and the CLI can read the live objects without importing `server.py` (which would create an import cycle):

```python
app_state = {
    "llm": None,
    "fast_llm": None,
    "supervisor": None,
    "mcp_client": None,
    "mcp_tools": None,
    "database_tools": None,
    "rag_tool": None,
}
```

`build_application_agents()` is the single place that assembles specialists and the supervisor. `rebuild_supervisor()` rebuilds the RAG tool after an upload and runs off the event loop through `asyncio.to_thread`, guarded by a lock so concurrent uploads cannot race. A rebuild invalidates both the RAG search cache and the full-response cache.

### `api/` — HTTP surface

| File | Endpoints |
|---|---|
| `routes_chat.py` | `POST /api/chat`, `POST /api/chat/stream` |
| `routes_documents.py` | `GET /api/documents`, `POST /api/upload` |
| `routes_health.py` | `GET /api/health` |
| `schemas.py` | `ChatRequest`, `ChatResponse`, `MessageItem` |

Response shapes are intentionally stable: the frontend and any external client depend on them.

### `agents/`

- **`supervisor.py`** — a LangGraph ReAct agent with four tools. Its prompt defines routing rules, refuses general programming requests, and specifies the structured business-intelligence response format (Executive Summary → Key Metrics → Data Table → Analytical Insights). This prompt is what drives the rich frontend report rendering.
- **`database_agent.py`** — exposes three tools to the supervisor:
  - `ask_schema_agent` — uses `describe_table` when available, otherwise returns a cached live schema summary.
  - `ask_query_agent` — asks the **fast LLM** for one read-only SQL statement and executes it.
  - `ask_analytics_agent` — same execution path with an analytics-oriented prompt.

  The schema summary is built once and cached in-process; table descriptions are fetched **concurrently** with `asyncio.gather`. Both query tools validate that SQL is read-only, check the SQL cache, run it through MCP, sanitise the result for PII, and cache the answer.
- **`rag_agent.py`** — a ReAct agent with one tool, `search_knowledge_base`. It retrieves chunks, masks PII, and asks the model to answer strictly from retrieved context.

### `mcp/postgres_client.py`

Starts `npx -y mcp-postgres-server` over stdio **once** at startup and keeps the session open for the application lifespan. This is the app's connection-reuse mechanism: every query travels over the same long-lived Python↔Node transport instead of spawning a new process and handshake per request. A configurable timeout (`MCP_STARTUP_TIMEOUT`, default 60 s) prevents a hanging handshake from blocking startup. The subprocess environment is sanitised (drops `RENDER_*` keys and values containing `${`) so cloud platform variables cannot corrupt the Node process. Tests cover both the timeout and clean-shutdown paths.

### `rag/`

**Loading** (`loader.py`) reads PDF, TXT, MD, and DOCX. DOCX uploads also create a `.txt` companion so the loader does not need to parse DOCX at query time; the loader prefers that companion and skips the original DOCX if it exists.

**Chunking** (`retriever.py`) uses `RecursiveCharacterTextSplitter` with 750-character chunks and 150-character overlap, splitting on paragraphs, lines, sentences, then spaces. This keeps policy paragraphs intact without excessive fragmentation.

**Embeddings** (`embeddings.py`) use FastEmbed with `sentence-transformers/all-MiniLM-L6-v2` (384 dimensions). Query embeddings are cached for 24 hours by default.

**Vector store** (`vectorstore.py`) persists FAISS to `backend/.faiss_index/` (resolved relative to the package).

**Retrieval modes** (`RETRIEVAL_MODE`):

| Mode | Behaviour |
|---|---|
| `faiss` | Pure vector similarity |
| `hybrid` (default) | FAISS + BM25 candidates fused with Reciprocal Rank Fusion (`k = 60`) |
| `hybrid_rerank` | Hybrid candidates reranked by a cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2`) with score-threshold filtering |

BM25 is a small zero-dependency implementation, so keyword matching does not require another service. The cross-encoder is lazy-loaded only when `hybrid_rerank` is active.

### `guardrails/`

Guardrails are layered and cheap by design.

**Input path** (`run_input_guardrails`):
1. **Input validation** — type, non-empty, trimmed, and `MAX_QUERY_LENGTH` (default 2000).
2. **Code blocking** — rejects code-generation, debugging, and programming-tutorial requests while allowing SQL/database questions.
3. **Sensitive-intent check** — rejects requests for passwords, hashes, full card numbers, CVVs, keys, or tokens.

**Data path**
- Generated SQL must start with `SELECT` or `WITH` and must not contain write/DDL keywords.
- A separate SQL policy rejects access to sensitive columns.
- Tool results and retrieved document chunks are PII-masked (emails, phone numbers, cards, credentials).

**Output path**
- Non-streaming responses are validated and sanitised before returning.
- Streaming responses pass through `StreamingGuardrailBuffer` (20–90 character chunks, 32-character overlap). Only validated chunks are emitted; a violation stops the stream and sends an `error` event.

### `llm.py`

Chooses the provider at startup:

- Groq + Gemini configured → Groq primary with a LangChain `with_fallbacks` fallback to Gemini.
- Groq only → Groq.
- Gemini only → Gemini.
- Neither → clear startup error.

Production models are lightweight LangChain clients: `ChatGroq` for Groq and `ChatOpenAI` against the OpenAI-compatible endpoints for Gemini/OpenRouter. They supply retries (`LLM_NUM_RETRIES`, default 2) and a per-call timeout (`LLM_TIMEOUT`, default 60 s); `with_fallbacks` gives the Groq → Gemini fallback. LiteLLM is **not** imported by the server (it costs ~300 MB RAM; Render's free plan has 512 MB) and is used only by the evaluation harness (`autonomiq.eval_llm`).

Two Groq models are built: the **primary** (`GROQ_MODEL`, default `openai/gpt-oss-120b`) drives routing and final synthesis, while a **fast** model (`GROQ_FAST_MODEL`, default `openai/gpt-oss-20b`) generates the short intermediate SQL. Both use `GROQ_REASONING_EFFORT` (defaults to `low` for gpt-oss models) and `GROQ_TEMPERATURE` (default `0`) for fast, deterministic output; `reasoning_effort` is only sent when set so non-reasoning models are unaffected.

Provider settings live in `_build_chat()` (production) and `_provider_params()` (eval judge, `get_judge_llm()`). In the eval harness a `UsageTracker` LiteLLM callback records calls, tokens and `response_cost` per model (`get_usage_summary()`). Embeddings remain local FastEmbed, so there is no provider API to route.

`extract_text_content()` still normalises message content (plain strings vs. content-block lists) for the streaming code and the guardrails.

### `cache.py`

A Redis-backed cache with a transparent in-memory TTL fallback:

| Component | Key content | Default TTL |
|---|---|---|
| SQL results | normalised question → SQL + sanitised result | 600 s |
| RAG results | query + retrieval mode | 3600 s |
| Query embeddings | text → 384-d vector | 86400 s |
| Full responses | exact conversation prefix → final answer | 120 s |

Keys are SHA-256 hashes of normalised text, keeping key length constant. The **full-response cache** is checked before the supervisor runs in both the JSON and SSE endpoints; a hit replays the cached, guardrail-approved answer with no LLM or database call (repeat questions drop to ~0.08 s). Uploads invalidate RAG cache entries and full responses before rebuilding the index. Set `CACHE_RESPONSE_TTL=0` to disable the response cache. If Redis is missing or unreachable, the app logs a notice and continues with the in-memory store.

### `tracing.py`

Wraps Langfuse so the rest of the code does not care whether tracing is configured. The helpers fail soft; tracing problems never break a request.

---

## Streaming design

`POST /api/chat/stream` returns `text/event-stream` with four event types:

```text
data: {"type": "status", "message": "Querying PostgreSQL database..."}
data: {"type": "token", "content": "Revenue "}
data: {"type": "token", "content": "grew ..."}
data: {"type": "done"}
data: [DONE]
```

Key behaviours:

- A repeat-question cache hit streams the stored answer immediately (`Serving cached response...`) without invoking the LLM or MCP.
- Tool start/end events are translated into human-readable status messages.
- Only tokens from the supervisor's final `agent` node are streamed; tool-call chunks are ignored.
- Client disconnects are polled at most every 250 ms, so a closed tab stops work promptly.
- If token streaming produces nothing, a validated fallback answer is sent.
- A guardrail violation sends an `error` event and ends the stream without flushing unvalidated text.
- Errors are surfaced as both an error event and a final token so the UI always shows something useful.
- Conversation history is trimmed to the most recent `CHAT_HISTORY_MAX_MESSAGES` (default 8) turns before sending.

---

## Frontend architecture

**`App.tsx`** is the chat shell. It owns:

- message list and conversation history (last 8 messages sent to the backend)
- `AbortController` for Stop
- requestAnimationFrame-batched token updates to avoid a render per token
- smart autoscroll that disengages when the user scrolls up, plus “jump to latest”
- retry/regenerate flows, connection health retry, persisted theme

**`services/api.ts`** wraps REST and SSE. SSE parsing handles multi-line `data:` frames and the `[DONE]` sentinel.

**Rendering pipeline**

1. `ChatMessage` receives assistant text.
2. `utils/reportParser.ts` detects the structured report format and extracts summary, metrics, table, chart recommendation, and insights.
3. `StructuredReportView` renders the report sections.
4. `DynamicChart` is **lazy-loaded** with `React.lazy` so the Recharts vendor chunk is only downloaded when a chart actually appears.
5. `DataTable` provides sorting and horizontal scrolling for raw rows.
6. If the response is ordinary Markdown, `react-markdown` + `remark-gfm` renders it with copy-enabled code blocks.

**Bundle strategy** (`vite.config.ts`) splits vendors into React, Markdown, icons, and charts chunks. The charts chunk is intentionally isolated and only fetched on demand. Tailwind includes the typography plugin because the UI relies on `prose` classes.

---

## Invariants to preserve

When changing code, keep these stable unless the change is intentional and coordinated across the stack:

- API paths, request fields, and response shapes.
- SSE event types (`status`, `token`, `error`, `done`) and the `[DONE]` sentinel.
- `app_state` keys used by routers.
- Read-only SQL enforcement and PII sanitisation.
- The supervisor's structured-response prompt, which the report parser depends on.
- Chunk size/overlap and embedding model compatibility with the saved FAISS index. Changing either requires a re-index (`REBUILD_VECTORSTORE=true` or an upload).
- Frontend prop contracts between `App`, `ChatMessage`, `ChatInput`, and `StructuredReportView`.

---

## Extension points

| Goal | Where to start |
|---|---|
| Add a specialist agent | `agents/`, then register its tool in `runtime.build_application_agents` |
| Add a new API route | `api/routes_*.py` and include the router in `server.py` |
| Change retrieval strategy | `rag/retriever.py` + `RETRIEVAL_MODE` |
| Add a chart type | `utils/reportParser.ts`, `DynamicChart.tsx`, and the supervisor prompt |
| Swap vector stores | `rag/vectorstore.py` behind the existing create/load interface |
| Add a cache layer or provider | `cache.py` |
| Change guardrail policy | `guardrails/` |
| Add tracing attributes | `api/routes_chat.py` / `tracing.py` |
