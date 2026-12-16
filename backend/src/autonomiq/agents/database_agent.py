import asyncio
import json
import re
from typing import Any, Dict, List, Optional

from langchain_core.tools import BaseTool, tool
from autonomiq.tracing import CallbackHandler, get_client, observe
from autonomiq.guardrails import sanitize_tool_result, validate_sql_query_safety
from autonomiq.llm import extract_text_content
from autonomiq.cache import cache_manager

SQL_CODE_BLOCK_PATTERN = re.compile(r"```(?:sql)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)

# Tool names exposed by the mcp-postgres-server (v0.3.x).
SCHEMA_NAME = "public"

DOMAIN_CONTEXT = (
    "The connected database belongs to a printing press / print-shop business. "
    "Core entities include customers, employees, services, materials, machines, "
    "print jobs, job items, payments, job status history, and business expenses. "
    "A customer order is represented by a row in `print_jobs`, and its billable "
    "lines are stored in `job_items`."
)


def extract_sql_query(raw_text: Any) -> str:
    """Extract clean SQL string from model output."""
    normalized = extract_text_content(raw_text)
    match = SQL_CODE_BLOCK_PATTERN.search(normalized)
    if match:
        return match.group(1).strip()
    return normalized.strip().strip("`").strip()


def validate_read_only_sql(sql: str) -> bool:
    """Ensures SQL is strictly read-only SELECT/WITH statements."""
    clean = sql.strip().upper()
    if not (clean.startswith("SELECT") or clean.startswith("WITH")):
        return False
    disallowed_keywords = ["DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "TRUNCATE", "GRANT", "REVOKE"]
    for kw in disallowed_keywords:
        if re.search(rf"\b{kw}\b", clean):
            return False
    return True


def _mcp_json_payload(result: Any) -> Optional[Any]:
    """Decode the JSON payload returned by an MCP tool.

    mcp-postgres-server returns content blocks shaped like
    ``[{"type": "text", "text": "{\"tables\": [...]}"}]``. This helper
    normalizes that into a Python object, while tolerating plain strings.
    """
    if result is None:
        return None

    if isinstance(result, str):
        candidates = [result]
    elif isinstance(result, list):
        candidates = []
        for block in result:
            if isinstance(block, dict) and block.get("type") == "text":
                candidates.append(block.get("text"))
            elif isinstance(block, str):
                candidates.append(block)
    elif isinstance(result, dict):
        if result.get("type") == "text" and "text" in result:
            candidates = [result.get("text")]
        else:
            return result
    else:
        candidates = [str(result)]

    for raw in candidates:
        text = (raw or "").strip()
        if not text:
            continue
        try:
            return json.loads(text)
        except (json.JSONDecodeError, TypeError):
            continue
    return None


def _format_schema_summary(
    tables: List[str],
    columns_by_table: Dict[str, List[dict]],
    row_estimates: Optional[Dict[str, int]] = None,
) -> str:
    """Render live MCP metadata into a compact schema summary for the LLM."""
    row_estimates = row_estimates or {}
    lines = ["PostgreSQL Tables & Schema Details (introspected live through MCP):"]
    for table in tables:
        columns = columns_by_table.get(table) or []
        rendered: List[str] = []
        for column in columns:
            if not isinstance(column, dict):
                continue
            name = column.get("column") or column.get("name")
            if not name:
                continue
            parts = [str(name)]
            col_type = column.get("type") or column.get("data_type")
            if col_type:
                parts.append(str(col_type))
            if column.get("is_primary_key"):
                parts.append("PK")
            if column.get("nullable") is False:
                parts.append("NOT NULL")
            rendered.append(" ".join(parts))
        row_hint = ""
        if table in row_estimates:
            row_hint = f" [~{row_estimates[table]} rows]"
        if rendered:
            lines.append(f"- {table} ({', '.join(rendered)}){row_hint}")
        else:
            lines.append(f"- {table}{row_hint}")
    return "\n".join(lines)


def build_database_agents(llm, mcp_tools: List[BaseTool]):
    available_tools = {item.name: item for item in mcp_tools}

    query_tool = available_tools.get("query")
    if not query_tool:
        raise RuntimeError("Required MCP tool 'query' unavailable in PostgreSQL MCP server")

    describe_tool = available_tools.get("describe_table")
    list_tables_tool = available_tools.get("list_tables")

    schema_state: Dict[str, Any] = {"summary": None, "tables": []}

    async def _list_table_names() -> List[str]:
        if not list_tables_tool:
            return []
        payload = _mcp_json_payload(await list_tables_tool.ainvoke({"schema": SCHEMA_NAME}))
        if isinstance(payload, dict):
            return [t for t in payload.get("tables", []) if isinstance(t, str)]
        return []

    async def _describe(table: str) -> Optional[dict]:
        if not describe_tool:
            return None
        payload = _mcp_json_payload(
            await describe_tool.ainvoke({"table": table, "schema": SCHEMA_NAME})
        )
        return payload if isinstance(payload, dict) else None

    async def _load_row_estimates() -> Dict[str, int]:
        """Fetch approximate row counts so the model prefers populated tables."""
        try:
            payload = _mcp_json_payload(
                await query_tool.ainvoke(
                    {
                        "sql": (
                            "SELECT relname AS table_name, n_live_tup AS row_estimate "
                            "FROM pg_stat_user_tables WHERE schemaname = 'public'"
                        )
                    }
                )
            )
        except Exception:
            return {}

        if not isinstance(payload, dict):
            return {}

        estimates: Dict[str, int] = {}
        for row in payload.get("rows", []) or []:
            if not isinstance(row, dict):
                continue
            name = row.get("table_name")
            count = row.get("row_estimate")
            if isinstance(name, str):
                try:
                    estimates[name] = int(count)
                except (TypeError, ValueError):
                    continue
        return estimates

    async def _load_schema_summary(force: bool = False) -> str:
        """Build and cache the live schema summary using MCP introspection."""
        if schema_state["summary"] and not force:
            return schema_state["summary"]

        tables = await _list_table_names()

        # Describe every table concurrently; MCP calls are I/O-bound and the
        # sequential loop made the first query noticeably slower.
        descriptions = await asyncio.gather(
            *(_describe(table) for table in tables),
            return_exceptions=True,
        )
        columns_by_table: Dict[str, List[dict]] = {}
        for table, description in zip(tables, descriptions):
            if not isinstance(description, dict):
                description = None
            columns_by_table[table] = (
                description.get("columns", []) if description else []
            )

        row_estimates = await _load_row_estimates()

        if tables:
            summary = _format_schema_summary(tables, columns_by_table, row_estimates)
        else:
            summary = (
                f"No tables were found in schema '{SCHEMA_NAME}'. "
                "The connected database may be empty."
            )

        schema_state["tables"] = tables
        schema_state["summary"] = summary
        return summary

    @tool
    @observe(name="schema-agent", as_type="tool")
    async def ask_schema_agent(question: str) -> str:
        """Delegate database structure, tables, and column questions to Schema Agent."""
        q_lower = question.lower()

        # If the user names a table, answer from its live MCP description.
        try:
            tables = schema_state["tables"] or await _list_table_names()
        except Exception:
            tables = schema_state["tables"]

        if describe_tool:
            for table in tables:
                if table.lower() in q_lower:
                    try:
                        description = await _describe(table)
                    except Exception:
                        description = None
                    if description is not None:
                        return (
                            f"Table `{table}` (live from PostgreSQL via MCP):\n"
                            f"{json.dumps(description, indent=2)}"
                        )

        try:
            summary = await _load_schema_summary()
        except Exception as exc:
            return f"Unable to introspect the database schema through MCP: {exc}"
        return f"Database Schema Details:\n{summary}"

    async def _run_sql_agent(question: str, role_title: str, instruction: str, span_name: str) -> str:
        langfuse = get_client()
        langfuse.update_current_span(input={"question": question})

        # Check Cache (Component 1: SQL Query Results, ~15 MB target allocation)
        # Avoids ~1,600 ms of repeated LLM generation and database roundtrips
        cached = cache_manager.get_sql_result(question)
        if cached and isinstance(cached, dict):
            cached_sql = cached.get("sql", "")
            cached_result = cached.get("result", "")
            output_text = f"Executed SQL (Cached): {cached_sql}\n\nQuery Result:\n{cached_result}"
            langfuse.update_current_span(
                output={"sql": cached_sql, "result": str(cached_result)[:2000], "cache_hit": True}
            )
            return output_text

        try:
            schema_summary = await _load_schema_summary()
        except Exception as exc:
            err_msg = (
                "Unable to load the database schema through MCP, so no SQL could be "
                f"generated safely: {exc}"
            )
            langfuse.update_current_span(
                level="ERROR",
                status_message="Schema introspection failed",
                output={"error": err_msg},
            )
            return err_msg

        prompt = f"""You are a PostgreSQL {role_title}.
{instruction}
{DOMAIN_CONTEXT}
{schema_summary}
Rules:
- Generate standard PostgreSQL SQL.
- Use ONLY the tables and columns listed in the schema above. Do not assume any other schema.
- Join tables using their matching *_id columns (for example print_jobs.customer_id = customers.customer_id).
- Keep the SQL focused, clean, and concise using direct aggregations.
- When comparing text, prefer ILIKE for case-insensitive matching.
- Output ONLY the raw SQL query with no explanation, markdown comments, or formatting text.
Question: {question}"""

        handler = CallbackHandler()
        llm_response = await llm.ainvoke(
            prompt,
            config={"callbacks": [handler], "run_name": f"generate-{role_title.replace(' ', '-')}-sql"}
        )
        raw_content = llm_response.content if hasattr(llm_response, "content") else str(llm_response)
        sql = extract_sql_query(raw_content)

        if not validate_read_only_sql(sql):
            err_msg = f"Error: Only read-only queries are permitted. Refusing: {sql}"
            langfuse.update_current_span(
                level="WARNING",
                status_message="Non-read-only SQL rejected",
                output={"error": err_msg, "sql": sql}
            )
            return err_msg

        is_safe, sec_err = validate_sql_query_safety(sql)
        if not is_safe:
            err_msg = f"Security Policy Refusal: {sec_err}"
            langfuse.update_current_span(
                level="WARNING",
                status_message="Sensitive column access rejected",
                output={"error": err_msg, "sql": sql}
            )
            return err_msg

        try:
            with langfuse.start_as_current_observation(name=span_name, as_type="tool") as query_span:
                query_span.update(input={"sql": sql})
                result = await query_tool.ainvoke({"sql": sql})
                sanitized_result = sanitize_tool_result(result)
                query_span.update(output={"result": str(sanitized_result)[:2000]})

            output_text = f"Executed SQL: {sql}\n\nQuery Result:\n{sanitized_result}"
            # Cache analytical query and sanitized result for 10 minutes (TTL)
            cache_manager.set_sql_result(question, sql=sql, result=str(sanitized_result))
            langfuse.update_current_span(output={"sql": sql, "result": str(sanitized_result)[:2000], "cache_hit": False})
            return output_text
        except Exception as e:
            err = f"Database query failed for SQL '{sql}': {str(e)}"
            langfuse.update_current_span(
                level="ERROR",
                status_message=str(e),
                output={"error": err, "sql": sql}
            )
            return err

    @tool
    @observe(name="query-agent", as_type="agent", capture_input=False, capture_output=False)
    async def ask_query_agent(question: str) -> str:
        """Delegate data retrieval questions to Query Agent."""
        return await _run_sql_agent(
            question=question,
            role_title="query specialist",
            instruction="Write a single read-only PostgreSQL query (SELECT or WITH) to answer the user's question.",
            span_name="execute-postgres-query",
        )

    @tool
    @observe(name="analytics-agent", as_type="agent", capture_input=False, capture_output=False)
    async def ask_analytics_agent(question: str) -> str:
        """Delegate analytical questions (aggregations, sums, counts, rankings, revenue, statistics) to Analytics Agent."""
        return await _run_sql_agent(
            question=question,
            role_title="analytics specialist",
            instruction="Write an analytical PostgreSQL query using aggregations, rankings, or groupings to answer the user's question.",
            span_name="execute-analytics-query",
        )

    return [
        ask_schema_agent,
        ask_query_agent,
        ask_analytics_agent
    ]
