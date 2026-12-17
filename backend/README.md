# Backend — AutonomIQ

Python backend for **AutonomIQ**: **FastAPI** serves the API, a **LangGraph** supervisor routes questions to database and document specialists, **MCP** exposes PostgreSQL tools over a persistent Python↔Node session, and a **FAISS + BM25** retriever powers document RAG.

See the [root README](../README.md) for the full product overview and frontend setup.

---

## Quick start

```bash
cd backend
uv sync
uv run autonomiq-server   # FastAPI on http://localhost:8001
```

`uv run mcp-server` remains a compatibility alias for the same server.

Or run the terminal chat client:

```bash
uv run python -m autonomiq.main
```

You need a `.env` in this directory or the repository root. At minimum:

```env
GROQ_API_KEY=your_groq_api_key
DATABASE_URL=postgresql://user:password@host:5432/dbname?sslmode=require
PG_ALLOW_WRITE=false
```

Optional: `GEMINI_API_KEY` enables automatic fallback when Groq fails or is rate-limited.

---

## Layout

```text
backend/
├── pyproject.toml                  # uv dependencies, console scripts, pytest config
├── requirements.txt                # pip-compatible deployment requirements
├── tests/
│   └── test_mcp_startup.py         # MCP session timeout/lifecycle tests
└── src/autonomiq/
    ├── server.py                   # FastAPI app + lifespan
    ├── main.py                     # Terminal CLI
    ├── runtime.py                  # Shared state + agent assembly
    ├── llm.py                      # Groq primary, Gemini fallback
    ├── cache.py                    # Redis cache with in-memory fallback
    ├── tracing.py                  # Langfuse helpers
    ├── api/
    │   ├── routes_chat.py          # /api/chat, /api/chat/stream
    │   ├── routes_documents.py     # /api/documents, /api/upload
    │   ├── routes_health.py        # /api/health
    │   └── schemas.py              # Pydantic models
    ├── agents/
    │   ├── supervisor.py           # Routing + response format prompt
    │   ├── database_agent.py       # Schema / query / analytics tools
    │   └── rag_agent.py            # Knowledge-base tool
    ├── guardrails/                 # Input, code, PII, SQL, output guards
    ├── mcp/
    │   └── postgres_client.py      # Persistent MCP session
    └── rag/
        ├── loader.py               # PDF/DOCX/TXT/MD loading
        ├── retriever.py            # FAISS + BM25 hybrid retrieval
        ├── embeddings.py           # Cached FastEmbed embeddings
        ├── vectorstore.py          # FAISS create/load/save
        └── documents/              # Knowledge-base source files
```

The FAISS index is written to `backend/.faiss_index/`.

---

## Request flow

1. `POST /api/chat/stream` or `POST /api/chat` validates the message through input guardrails.
2. If the exact conversation prefix was answered recently, the cached final answer is returned immediately (`CACHE_RESPONSE_TTL`, default 120 s).
3. The supervisor receives the message plus the most recent `CHAT_HISTORY_MAX_MESSAGES` history turns.
4. The supervisor calls one or more specialist tools:
   - `ask_schema_agent` — table/column questions
   - `ask_query_agent` — record retrieval
   - `ask_analytics_agent` — aggregations, rankings, reports
   - `ask_rag_agent` — document knowledge base
5. Database tools generate read-only SQL with the **fast model** (`GROQ_FAST_MODEL`), validate it, run it through the persistent MCP session, and sanitise PII from results.
6. The RAG tool retrieves relevant chunks with FAISS + BM25 (optionally cross-encoder reranked).
7. The supervisor (primary model) synthesises the final answer in the structured report format.
8. Streaming responses pass through an output guardrail buffer before each token is sent.

Analytical SQL results, RAG results, query embeddings, and full responses are cached in Redis when `REDIS_URL` is set. Without Redis, the cache transparently falls back to an in-memory TTL store.

---

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/health` | `{ status, mcp_connected, supervisor_ready }` |
| `POST` | `/api/chat` | `{ response, role }` |
| `POST` | `/api/chat/stream` | SSE events: `status`, `token`, `error`, `done`, then `[DONE]` |
| `GET` | `/api/documents` | `{ documents: [{ name, size_bytes, modified, extension }] }` |
| `POST` | `/api/upload` | Multipart file upload; returns `{ filename, status, message }` |

Uploading a document rebuilds the FAISS index and supervisor in a worker thread, so other requests stay responsive.

---

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | — | Primary LLM key (required unless Gemini is set) |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Primary model — routing + final synthesis |
| `GROQ_MAX_TOKENS` | `500` | Max output tokens |
| `GROQ_FAST_MODEL` | `openai/gpt-oss-20b` | Fast model for intermediate SQL generation |
| `GROQ_FAST_MAX_TOKENS` | `GROQ_MAX_TOKENS` | Max output tokens for the fast model |
| `GROQ_REASONING_EFFORT` | `low` (gpt-oss) | Reasoning effort; only sent when set |
| `GROQ_TEMPERATURE` | `0` | Sampling temperature |
| `GEMINI_API_KEY` / `GOOGLE_API_KEY` | — | Optional fallback LLM key |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Fallback model |
| `GEMINI_MAX_TOKENS` | `GROQ_MAX_TOKENS` | Fallback max output tokens |
| `OPENROUTER_API_KEY` | — | Optional OpenRouter key |
| `OPENROUTER_FALLBACK_MODEL` | — | OpenRouter model used as fallback behind Groq (replaces Gemini) |
| `OPENROUTER_MODEL` | — | Makes OpenRouter the primary model (with the fallback model above, if set) |
| `EVAL_JUDGE_PROVIDER` / `EVAL_JUDGE_MODEL` | `groq` / `GROQ_MODEL` | LLM-as-judge for `eval/run_eval.py --judge`, routed through LiteLLM (eval-only: `uv sync --group eval`) |
| `DATABASE_URL` | — | PostgreSQL connection string (required) |
| `PG_ALLOW_WRITE` | `false` | Forwarded to the MCP server; keep `false` |
| `HF_TOKEN` | — | Hugging Face Hub auth for model downloads |
| `REBUILD_VECTORSTORE` | `false` | Rebuild FAISS on CLI startup |
| `RETRIEVAL_MODE` | `hybrid` | `faiss`, `hybrid`, or `hybrid_rerank` |
| `MCP_STARTUP_TIMEOUT` | `60` | Seconds to wait for the MCP handshake |
| `REDIS_URL` | — | Enables the Redis cache |
| `CACHE_SQL_TTL` | `600` | SQL result cache TTL (seconds) |
| `CACHE_RAG_TTL` | `3600` | RAG result cache TTL |
| `CACHE_EMBEDDING_TTL` | `86400` | Query embedding cache TTL |
| `CACHE_RESPONSE_TTL` | `120` | Full-response cache TTL (`0` disables) |
| `CHAT_HISTORY_MAX_MESSAGES` | `8` | History turns kept per request |
| `WARM_LLM_ON_STARTUP` | `true` | Warm provider TLS/DNS connection at startup |
| `LANGFUSE_*` | — | Optional Langfuse tracing credentials |
| `PORT` | `8001` | FastAPI port |
| `MAX_QUERY_LENGTH` | `2000` | Input guardrail limit |

---

## Database

There is no local SQL/DB file in the runtime path. The backend reads live table data from the PostgreSQL instance in `DATABASE_URL` through the MCP server. Manage the schema and data directly in that database (for example, with the Neon SQL editor or `psql`).

---

## Tests

```bash
cd backend
uv run pytest -q
```

The test suite covers the MCP session lifecycle (handshake timeout and clean shutdown). It does not require a live database or LLM.

---

## Deployment

- Root directory: `backend`
- Build: `pip install -r requirements.txt`
- Start: `uvicorn autonomiq.server:app --host 0.0.0.0 --port $PORT`
- Required env: `GROQ_API_KEY`, `DATABASE_URL`
- Recommended env: `PG_ALLOW_WRITE=false`, plus Gemini / Redis / Langfuse credentials if used

The MCP server is started with `npx -y mcp-postgres-server`, so the runtime image must include Node.js and `npx`.
