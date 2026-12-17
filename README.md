# AutonomIQ

**AutonomIQ** is an agentic **PostgreSQL + RAG data analyst**. Ask a question in plain English about a **live PostgreSQL database** or your **uploaded documents** and get back a grounded, structured answer — Markdown, sortable tables, KPI cards, and charts — streamed token-by-token in the browser.

A LangGraph supervisor routes each question to specialist agents, queries PostgreSQL through the **Model Context Protocol (MCP)** over a persistent Python↔Node session, retrieves document context from a **FAISS + BM25 hybrid index**, runs everything through **layered guardrails**, and synthesises one answer in a consistent business-intelligence report format.

> The project started life as `postgres-rag-mcp` and has been renamed to **AutonomIQ** across the package, API, UI, and docs.

---

## Table of contents

- [What it can do](#what-it-can-do)
- [Architecture](#architecture)
- [Tech stack & libraries](#tech-stack--libraries)
- [Repository structure](#repository-structure)
- [Request lifecycle](#request-lifecycle)
- [The latency journey](#the-latency-journey)
  - [Where the time went](#where-the-time-went)
  - [Every change and its impact](#every-change-and-its-impact)
  - [Connections, pools, and reuse](#connections-pools-and-reuse)
  - [Why SSE changed the *felt* speed](#why-sse-changed-the-felt-speed)
  - [The 20b experiment (and why it was reverted)](#the-20b-experiment-and-why-it-was-reverted)
- [Difficulties faced](#difficulties-faced)
- [API](#api)
- [Prerequisites](#prerequisites)
- [Environment variables](#environment-variables)
- [Run locally](#run-locally)
- [Using documents](#using-documents)
- [Example questions](#example-questions)
- [Tests and builds](#tests-and-builds)
- [Cloud deployment](#cloud-deployment)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [Author](#author)

---

## What it can do

> "Who are the top 5 customers by print job value?"
>
> "What is the total revenue by printing service? Show a comparison table."
>
> "What is the return policy described in the knowledge base?"

The supervisor decides whether to use the database, the document knowledge base, or both, then synthesises one answer. Responses that follow the analytical report format are rendered as KPI cards, charts, and tables in the React UI.

| Feature | Status |
|---|---|
| LangGraph supervisor routing to specialist agents | ✅ |
| PostgreSQL access through MCP (`mcp-postgres-server`) | ✅ |
| Persistent MCP session reused across requests | ✅ |
| Schema inspection, read-only SQL, analytics | ✅ |
| Document upload (PDF, DOCX, TXT, MD) + automatic re-index | ✅ |
| FAISS vector search + BM25 keyword hybrid retrieval | ✅ |
| Optional cross-encoder reranking | ✅ |
| Token-by-token SSE streaming with Stop / Regenerate | ✅ |
| Layered guardrails (input, code requests, PII, SQL safety, output) | ✅ |
| Redis cache with in-memory fallback | ✅ |
| Full-response cache for repeated questions | ✅ |
| Groq primary LLM + automatic Gemini fallback | ✅ |
| Langfuse tracing | ✅ |
| React + TypeScript + Tailwind frontend | ✅ |
| Interactive Bar / Line / Area / Pie charts + sortable tables | ✅ |
| Six built-in themes (3 light, 3 dark) + responsive layout | ✅ |
| Terminal CLI mode | ✅ |

---

## Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│ Browser — React 18 + Vite + Tailwind + Recharts                   │
│  • chat shell / theme / streaming UI                              │
│  • Markdown, KPI cards, charts, sortable tables                   │
└───────────────────────────────┬──────────────────────────────────┘
                                │ REST + SSE (token streaming)
┌───────────────────────────────▼──────────────────────────────────┐
│ FastAPI (server.py)                                               │
│  lifespan: HF auth → Langfuse → LLM (+ warm-up) → MCP session     │
│            → specialists → schema warm-up → supervisor            │
│  routers: chat, documents, health                                 │
└───────────────────────────────┬──────────────────────────────────┘
                                │
┌───────────────────────────────▼──────────────────────────────────┐
│ LangGraph supervisor (create_react_agent)                         │
│   ask_schema_agent / ask_query_agent / ask_analytics_agent        │
│   ask_rag_agent                                                   │
└───────────────┬───────────────────────────────┬──────────────────┘
                │                               │
┌───────────────▼──────────────┐  ┌─────────────▼──────────────────┐
│ PostgreSQL via MCP           │  │ Hybrid RAG                     │
│ persistent stdio session     │  │ FAISS + BM25 + optional        │
│ (Python ↔ Node, one process) │  │ cross-encoder reranking        │
└───────────────┬──────────────┘  └─────────────┬──────────────────┘
                │                               │
                └───────────────┬───────────────┘
                                ▼
              Guardrails + LLM synthesis (structured report)
                                ▼
                 SSE: status → token → done → [DONE]
```

**Backend layers**

| Layer | Files | Responsibility |
|---|---|---|
| App shell | `server.py` | FastAPI app, lifespan boot/shutdown, routers, startup warm-ups |
| API | `api/routes_chat.py`, `api/routes_documents.py`, `api/routes_health.py`, `api/schemas.py` | HTTP endpoints, SSE, Pydantic models |
| Shared runtime | `runtime.py` | Builds agents; holds live `app_state`; serialises index rebuilds |
| Agents | `agents/supervisor.py`, `agents/database_agent.py`, `agents/rag_agent.py` | Routing and specialist tools |
| MCP | `mcp/postgres_client.py` | Persistent Python↔Node MCP session for PostgreSQL tools |
| RAG | `rag/loader.py`, `rag/retriever.py`, `rag/embeddings.py`, `rag/vectorstore.py` | Load, chunk, index, retrieve documents |
| Guardrails | `guardrails/` | Input validation, code blocking, PII masking, SQL safety, output validation |
| Cross-cutting | `llm.py`, `cache.py`, `tracing.py` | LLM failover, Redis cache, Langfuse |

**Documents** live in `backend/src/autonomiq/rag/documents/`. They are split into **750-character chunks with 150-character overlap**, embedded with FastEmbed (`sentence-transformers/all-MiniLM-L6-v2`, 384-dim), and persisted to `backend/.faiss_index/`. Uploading a document rebuilds the index and supervisor off the event loop.

---

## Tech stack & libraries

**Backend**

| Area | Technology / library |
|---|---|
| Language | Python 3.14 (see `backend/.python-version`) |
| Web framework | FastAPI + Uvicorn |
| Agent orchestration | LangChain + LangGraph (`create_react_agent`) |
| LLM clients | `langchain-groq` (+ `langchain-openai` for Gemini/OpenRouter) — retries, timeouts, `with_fallbacks`. LiteLLM is eval-only: it costs ~300 MB RAM, too much for Render's 512 MB free plan |
| Primary LLM | Groq — `openai/gpt-oss-120b` for reasoning, `openai/gpt-oss-20b` for SQL |
| Fallback LLM | Google Gemini — automatic failover via LangChain `with_fallbacks` |
| Database access | `mcp-postgres-server` over **MCP** via `langchain-mcp-adapters` |
| Embeddings | FastEmbed (`sentence-transformers/all-MiniLM-L6-v2`) |
| Vector search | FAISS (`faiss-cpu`) |
| Keyword search | Custom zero-dependency **BM25 Okapi** + Reciprocal Rank Fusion |
| Reranking (optional) | FastEmbed cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2`) |
| Cache | Redis (`redis-py`) with in-memory TTL fallback |
| Observability | Langfuse |
| Documents | `pypdf`, `python-docx` |
| Config | `python-dotenv` |
| Tests | `pytest`, `pytest-asyncio`, `httpx` |

**Frontend**

| Area | Technology / library |
|---|---|
| Framework | React 18 + TypeScript |
| Build | Vite 6 |
| Styling | Tailwind CSS 3 + `@tailwindcss/typography` |
| Theming | CSS custom-property design tokens, two themes (`paper`, `ink`); IBM Plex Sans and Newsreader are self-hosted via Fontsource |
| Charts | Recharts (lazy-loaded, theme-aware palette) |
| Markdown | `react-markdown` + `remark-gfm` |
| Icons | `lucide-react` |
| Utilities | `clsx`, `tailwind-merge` |

---

## Repository structure

```text
autonomiq/
├── README.md                       # This file
├── ARCHITECTURE.md                 # Deeper design notes and invariants
├── start.sh                        # Starts backend + frontend together
├── .env.example                    # Root env template
├── backend/
│   ├── pyproject.toml              # uv project, console scripts, pytest config
│   ├── requirements.txt            # pip-compatible deployment requirements
│   ├── .python-version
│   ├── .env.example                # Backend env template
│   ├── tests/
│   │   └── test_mcp_startup.py     # MCP session timeout/lifecycle tests
│   └── src/autonomiq/
│       ├── server.py               # FastAPI entry point + lifespan warm-ups
│       ├── main.py                 # Terminal CLI
│       ├── runtime.py              # Shared agent wiring/state
│       ├── llm.py                  # Groq primary + Gemini fallback + fast LLM
│       ├── cache.py                # Redis cache (SQL/RAG/embeddings/responses)
│       ├── tracing.py              # Langfuse helpers
│       ├── api/
│       │   ├── routes_chat.py      # /api/chat, /api/chat/stream (SSE)
│       │   ├── routes_documents.py # /api/documents, /api/upload
│       │   ├── routes_health.py    # /api/health
│       │   └── schemas.py          # Pydantic request/response models
│       ├── agents/
│       │   ├── supervisor.py       # Routing + report-format prompt
│       │   ├── database_agent.py   # Schema / query / analytics tools
│       │   └── rag_agent.py        # Knowledge-base tool
│       ├── guardrails/             # Input, code, PII, SQL, output guards
│       ├── mcp/
│       │   └── postgres_client.py  # Persistent MCP stdio session
│       └── rag/
│           ├── loader.py           # PDF/DOCX/TXT/MD loading
│           ├── retriever.py        # FAISS + BM25 hybrid (+ rerank)
│           ├── embeddings.py       # Cached FastEmbed embeddings
│           ├── vectorstore.py      # FAISS create/load/save
│           └── documents/          # Knowledge-base source files
└── frontend/
    ├── package.json                # autonomiq-frontend
    ├── vite.config.ts              # Dev proxy + vendor chunk splitting
    ├── tailwind.config.js
    ├── index.html                  # AutonomIQ title/meta
    └── src/
        ├── App.tsx                 # Chat shell, streaming, theme, rAF batching
        ├── theme.ts                # Theme definitions + persistence helpers
        ├── index.css               # Design tokens and per-theme palettes
        ├── services/api.ts         # REST + SSE client
        ├── components/             # Chat, sidebar, upload, charts, tables
        └── utils/                  # Report/chart/number parsing helpers
```

Runtime artifacts (not committed): `backend/.faiss_index/`, `node_modules/`, `.venv/`, `dist/`, `.env`.

---

## Request lifecycle

1. **Input guardrails** — type/length validation → code-request blocking → sensitive-intent check.
2. **Response cache lookup** — if this exact conversation prefix was answered in the last `CACHE_RESPONSE_TTL` seconds, replay it instantly (no LLM, no DB).
3. **Supervisor** — a LangGraph ReAct agent reads the question (plus trimmed history) and picks one specialist.
4. **Specialist** — `ask_schema_agent`, `ask_query_agent`, `ask_analytics_agent`, or `ask_rag_agent`.
   - Database tools first check the **SQL result cache**. On a miss they load the cached live schema, ask the **fast LLM** for one read-only `SELECT`/`WITH`, validate it, run it through the persistent MCP session, PII-sanitise the rows, and cache the result.
   - The RAG tool embeds the query (cached), retrieves chunks via FAISS + BM25 fusion (cached), and optionally reranks.
5. **Synthesis** — the supervisor (primary model) writes the structured report: Executive Summary → Key Metrics → Data Table → Analytical Insights.
6. **Output guardrail buffer** — validated 20–90 character chunks are emitted; a violation stops the stream.
7. **SSE delivery** — `status` → `token`* → `done` → `[DONE]`. Langfuse flushes in the background.

---

## The latency journey

This is the part most projects don't document: **how response time was reduced, change by change, and what each change actually bought.** All numbers are end-to-end wall-clock for a question that runs one database specialist and one synthesis pass (local dev, Groq, warm backend).

### Where the time went

The original architecture paid for the same expensive setup **on every request**:

- Spawned a fresh `npx mcp-postgres-server` **Node subprocess** and re-did the MCP handshake for every query.
- Re-created LLM clients and re-ran TLS/DNS handshakes.
- Waited for the **entire** answer to finish before sending anything, so the user stared at a spinner.
- Re-introspected the database schema (list tables → describe each table, sequentially).
- Re-generated SQL and re-ran the query even for questions asked seconds earlier.
- Sent the full conversation history every turn.

### Before / after at a glance

| Metric | Original | After first optimization | Final (safe tier) |
|---|---|---|---|
| Novel DB question — total | **6.76 s** | 2.31 s | **2.35–2.65 s** |
| Novel DB question — time to first token (TTFT) | **3.14 s** | ~1.4 s | **~1.0–2.3 s** |
| Repeat of the same question | **2.84 s** | 1.97 s | **0.08 s** ⚡ |
| Answer grounding | — | — | DB `$510,438.50` = app `$510,438.50` ✅ |

> Repeat latency collapsed by ~**35×** and perceived latency (TTFT) dropped by roughly **half to two-thirds**, while novel-question time fell by ~**60–65%** — with accuracy preserved.

### Every change and its impact

| # | Change | What it removes | Approx. impact |
|---|---|---|---|
| 1 | **Persistent MCP stdio session** (Python↔Node) | Per-request `npx` spawn + MCP handshake | **~1–2 s** per query (biggest single win) |
| 2 | **Server-Sent Events streaming** | Waiting for the full answer before rendering | TTFT **3.1 s → ~1.0–2.3 s** (felt speed) |
| 3 | **Redis SQL result cache** (10 min TTL) | Re-generating SQL + re-querying for repeats | **~1.6 s** per cached query |
| 4 | **Full-response cache** (120 s TTL) | Entire pipeline for identical repeats | repeats **2.8 s → 0.08 s** |
| 5 | **Fast model for SQL generation** (`gpt-oss-20b`) | Slow generation of short SQL | **~0.3–0.6 s** per new query |
| 6 | **`reasoning_effort=low` + `temperature=0`** | Excess model reasoning / sampling | Faster TTFT, deterministic output |
| 7 | **Schema warm-up at startup + cached summary** | First-query schema introspection | **~0.5–1 s** on the first query |
| 8 | **Parallel `describe_table`** (`asyncio.gather`) | Sequential per-table introspection | proportional to table count |
| 9 | **Connection warm-up at startup** (Groq TLS/DNS) | One-time handshake on first user turn | **~0.05–0.1 s** (first request only) |
| 10 | **History trimming** (keep 8 messages) | Growing prefill context per turn | **~0.1–0.2 s** on long chats |
| 11 | **Lazy Recharts chunk + rAF token batching** | Chart JS on first paint; a render per token | Smoother, snappier UI |

### Connections, pools, and reuse

The single biggest structural win was **reusing connections instead of rebuilding them**:

- **MCP persistent session (Python ↔ Node).** `mcp/postgres_client.py` opens one `npx -y mcp-postgres-server` process at startup over stdio and keeps it alive for the whole app lifespan (`open_postgres_session`). Previously every request started a Node process and repeated the MCP handshake; now that cost is paid **once at boot**. This is the app's equivalent of a connection pool — a long-lived transport reused by every query. `MCP_STARTUP_TIMEOUT` (default 60 s) protects against a hung handshake blocking startup.
- **One Redis client (singleton).** `cache_manager` connects once (with 3 s socket timeouts) and is shared process-wide, so cache hits are sub-millisecond and don't reconnect per request.
- **Reused LLM clients.** The LangChain chat clients are instantiated once at startup (primary + fast), keeping the underlying HTTP connection alive instead of rebuilding it each turn.
- **Startup warm-ups.** The lifespan fires a tiny LLM call to warm DNS/TLS, and invokes the schema tool once to populate the live schema summary before real traffic arrives.
- **FastEmbed embeddings are cached** (24 h), so repeated/similar queries skip CPU inference.
- **SSE keeps one HTTP response open** and pushes frames as they're produced, avoiding polling and request churn.

### Why SSE changed the *felt* speed

SSE (Server-Sent Events) didn't make the model finish sooner — it made the **answer appear sooner**. Instead of blocking until the whole report was ready, the backend streams `status` events (e.g. *"Querying PostgreSQL database…"*) and then `token` frames as the supervisor writes. The backend sets `Cache-Control: no-cache`, `Connection: keep-alive`, and `X-Accel-Buffering: no` so proxies don't buffer the stream, and polls for client disconnects at most every 250 ms so a closed tab stops work promptly. The streamed text still passes through the streaming guardrail buffer (20–90 char chunks, 32 char overlap) before emission, so safety is preserved.

### The 20b experiment (and why it was reverted)

Using `gpt-oss-20b` for **everything** (routing + synthesis + SQL) was tempting: cached queries dropped to **~1.4 s** and novel ones to **~2.7 s**. But quality testing found it **fabricated business numbers**. Asked for the average print-job amount, it reported:

> 1,200 jobs, std dev 1,100, max $12,000, +8% YoY

The real database says **200 jobs, std dev 1,187.26, max $3,451.50**. `gpt-oss-120b` answered the same question correctly and grounded. So the final config keeps:

- **`GROQ_MODEL=openai/gpt-oss-120b`** → routing + final synthesis (accuracy-critical)
- **`GROQ_FAST_MODEL=openai/gpt-oss-20b`** → SQL generation only (short, constrained output)

Speed was recovered through caching, trimming, warm-ups, and streaming instead of a weaker synthesis model. For a BI tool, a fast wrong number is worse than a slightly slower right one.

> A related correctness bug was found and fixed here: PostgreSQL returns `AVG(...)` as `2552.1900000000000000`, and the credit-card regex was masking the 16-digit fractional part as **`2552.[REDACTED_CREDIT_CARD]`**. `CREDIT_CARD_REGEX`/`PHONE_REGEX` now ignore decimal fractional parts, so money renders correctly while real cards/phones/emails are still redacted.

---

## Difficulties faced

- **Subprocess environment corruption on Render.** Render injects `RENDER_*` variables and values containing `${...}` that broke the Node subprocess. Fixed by sanitising the environment passed to `npx` (drop `RENDER_*`, drop values with `${`).
- **Cold-start MCP handshake timeouts.** On free-tier cold starts the MCP handshake sometimes exceeded the timeout; raised `MCP_STARTUP_TIMEOUT` to 60 s and added clear lifespan logging.
- **Memory limits: PyTorch → FastEmbed.** Swapping the embedding backend to FastEmbed kept the app within Render's free-tier memory.
- **Groq rate limits (OTPM).** Capped `GROQ_MAX_TOKENS` and enabled `reasoning_effort=low` to stay within token-per-minute budgets without truncating reports.
- **Streaming + guardrails.** You can't retract tokens already sent, so the output guardrail must buffer and validate in small chunks. This adds a little latency but bounds the risk; the buffer is tuned to 20/90/32 (min/max/overlap).
- **Stale caches after a code fix.** Once a bad SQL result was cached, restarting didn't help — the fix required explicitly clearing `sql:*` and `resp:*` keys. Lesson: cache invalidation is a first-class concern.
- **Weak model = confident fabrication.** The 20b experiment looked great on latency and terrible on truth; caught only by checking answers against the database directly.
- **Rename mechanics.** `uv_build` requires the distribution name to match the `src/` package directory, so the rename to `autonomiq` needed a fresh `uv lock`/`uv sync`. The saved FAISS index also embeds old document source paths in its metadata (display-only; the index still loads).
- **Tracing must never block.** Langfuse flushes are pushed to the background so observability never sits on the hot path.

---

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Backend, MCP, and supervisor readiness |
| `POST` | `/api/chat` | Single JSON answer |
| `POST` | `/api/chat/stream` | SSE stream: `status`, `token`, `error`, `done` events |
| `GET` | `/api/documents` | List indexed files |
| `POST` | `/api/upload` | Upload and index a PDF/DOCX/TXT/MD file |

`POST /api/chat` accepts:

```json
{
  "message": "Revenue by service",
  "history": [{ "role": "user", "content": "..." }],
  "session_id": "optional-trace-session",
  "user_id": "optional-trace-user",
  "tags": ["optional-trace-tag"]
}
```

SSE stream shape:

```text
data: {"type": "status", "message": "Querying PostgreSQL database..."}
data: {"type": "token", "content": "Revenue "}
data: {"type": "token", "content": "grew ..."}
data: {"type": "done"}
data: [DONE]
```

---

## Prerequisites

| Tool | Version |
|---|---|
| Python | 3.14+ (see `backend/.python-version`) |
| [`uv`](https://docs.astral.sh/uv/) | latest |
| Node.js | 18+ |
| npm / npx | bundled with Node.js |
| PostgreSQL client (`psql`) | any recent version (optional, for inspection) |

You also need:
- A PostgreSQL database URL (Neon, Supabase, or local PostgreSQL)
- A **Groq API key** (primary LLM)
- Optionally a **Gemini API key** for automatic fallback when Groq fails or is rate-limited

---

## Environment variables

Create a `.env` in the repository root (or in `backend/`). The backend loads `.env` automatically. **Never commit it.**

```env
# LLM — at least one provider is required
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-120b        # routing + final synthesis (accuracy)
GROQ_MAX_TOKENS=500
GROQ_FAST_MODEL=openai/gpt-oss-20b    # SQL generation only (speed)
GROQ_REASONING_EFFORT=low
GROQ_TEMPERATURE=0

# Optional automatic fallback when Groq is unavailable
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.5-flash-lite

# Database
DATABASE_URL=postgresql://user:password@host:5432/dbname?sslmode=require
PG_ALLOW_WRITE=false

# RAG
HF_TOKEN=your_huggingface_token          # optional; helps model downloads
REBUILD_VECTORSTORE=false                # CLI only: rebuild the FAISS index on CLI startup
RETRIEVAL_MODE=hybrid                    # faiss | hybrid | hybrid_rerank
MCP_STARTUP_TIMEOUT=60

# Redis cache (optional; falls back to in-memory)
REDIS_URL=redis://default:password@host:port
CACHE_SQL_TTL=600
CACHE_RAG_TTL=3600
CACHE_EMBEDDING_TTL=86400

# Latency / caching tuning (defaults shown)
CACHE_RESPONSE_TTL=120                   # repeat-question cache TTL (0 disables)
CHAT_HISTORY_MAX_MESSAGES=8              # keep only the most recent N history turns
WARM_LLM_ON_STARTUP=true                 # warm provider TLS/DNS at startup

# Langfuse tracing (optional)
LANGFUSE_SECRET_KEY=...
LANGFUSE_PUBLIC_KEY=...
LANGFUSE_BASE_URL=https://cloud.langfuse.com
LANGFUSE_HOST=https://cloud.langfuse.com

# Server
PORT=8001
MAX_QUERY_LENGTH=2000
```

> `GROQ_MODEL` falls back to `qwen/qwen3.8-27b` in code, while `.env.example` uses `openai/gpt-oss-120b`. Set it explicitly to a model your Groq account can access.

Frontend (optional, only when not using the Vite proxy):

```env
VITE_API_URL=http://localhost:8001
```

---

## Run locally

### One command

```bash
./start.sh
```

Backend: `http://localhost:8001` · Frontend: `http://localhost:5173`. Press `Ctrl+C` to stop both.

### Separate terminals

```bash
cd backend
uv sync
uv run autonomiq-server     # FastAPI on :8001  (mcp-server remains a compatibility alias)
```

```bash
cd frontend
npm install                 # first time only
npm run dev                 # Vite on :5173
```

### Terminal CLI

```bash
cd backend
uv run python -m autonomiq.main
```

---

## Using documents

1. Open the app and expand the sidebar.
2. Drop a `.pdf`, `.docx`, `.txt`, or `.md` file onto the upload card, or click it to browse.
3. Wait for “uploaded and indexed successfully”; the FAISS index and supervisor rebuild automatically and both the RAG and response caches are invalidated.
4. Ask questions about the document content.

You can also place files directly in `backend/src/autonomiq/rag/documents/`. Then either upload through the UI or rebuild the index by deleting `backend/.faiss_index/` and restarting the backend (the CLI can also rebuild with `REBUILD_VECTORSTORE=true`).

---

## Example questions

**Database / analytics**
- Who are the top 5 customers by total print job value? Show name and amount.
- What is the total revenue and job item count per printing service? Show a table.
- What is the distribution of print jobs by status?
- Which materials are below their reorder level?
- What is the average job value by month?

**Schema**
- What tables exist?
- Describe the `print_jobs` table.
- Which columns does `customers` have?

**Documents**
- What business rules are defined in the knowledge base?
- Summarise the return policy.
- What does the database schema document say about `payments`?

---

## Tests and builds

```bash
# Backend
cd backend
uv run pytest -q

# Frontend type-check + production build
cd frontend
npm run build
```

---

## Cloud deployment

**Backend** (Render, Railway, Fly.io, …)
- Root directory: `backend`
- Build: `pip install -r requirements.txt`
- Start: `uvicorn autonomiq.server:app --host 0.0.0.0 --port $PORT`
- Env: `GROQ_API_KEY`, `DATABASE_URL`, `PG_ALLOW_WRITE` (keep `false`), plus optional Gemini / Redis / Langfuse variables
- The runtime image must include **Node.js and `npx`** (the MCP server is `npx -y mcp-postgres-server`)

**Frontend** (Vercel, Netlify, Cloudflare Pages)
- Root directory: `frontend`
- Framework: Vite
- Build: `npm run build`
- Output: `dist`
- Env: `VITE_API_URL=https://your-backend.example.com`

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `Neither GROQ_API_KEY nor GEMINI_API_KEY ...` | No LLM key loaded | Add a key to `.env` |
| `DATABASE_URL is missing from .env` | Database URL not set | Add `DATABASE_URL=...` |
| `PostgreSQL MCP startup timed out` | `npx`/`mcp-postgres-server` could not start | Check Node.js; run `npx -y mcp-postgres-server` manually; raise `MCP_STARTUP_TIMEOUT` |
| `No documents found inside rag/documents/` | Empty knowledge base | Upload a document or add a file and rebuild |
| `503 Supervisor not initialized` | Startup still in progress or failed | Wait, then check backend logs |
| Redis warnings | `REDIS_URL` missing or unreachable | Safe to ignore; the app uses in-memory cache |
| Stale/incorrect cached answer | Cached before a code/data fix | Clear `sql:*` / `resp:*` in Redis, lower `CACHE_RESPONSE_TTL`, or restart |
| Port 8001 in use | Another process is bound | Set `PORT=8002` or stop the other process |
| Frontend cannot reach the API | Backend not running or wrong URL | Start the backend, or set `VITE_API_URL` |

---

## Roadmap

- [ ] Authentication and per-user sessions
- [ ] Write operations with explicit confirmation
- [ ] Multiple database connections
- [ ] Persistent conversation history
- [ ] pgvector as a cloud vector store
- [ ] CSV / PDF export
- [ ] Docker and `docker-compose`
- [ ] Additional LLM providers
- [ ] Semantic / fuzzy response cache (beyond exact-match)

---

## Author

**Bhuvana Venkata Chandu**
GitHub: [Bhuvanavenkatachandu/MultiAgent-RAG-MCP](https://github.com/Bhuvanavenkatachandu/MultiAgent-RAG-MCP)
