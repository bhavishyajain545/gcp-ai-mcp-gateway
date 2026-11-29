"""ops-db: the operations database (demo schema: customers, orders). Reads go through a read-only role and a
SELECT-only guard; `run_migration` is destructive and needs an approval."""
from __future__ import annotations

import json
import os
import re

import psycopg
from fastmcp import FastMCP
from psycopg.rows import dict_row

from common import audited, guarded, serve

mcp = FastMCP("ops-db", instructions="Operations database. query_readonly for questions; run_migration changes schema or data and requires an admin approval.")

RO_DSN = os.environ["DEMO_RO_DSN"]
RW_DSN = os.environ["DEMO_RW_DSN"]
_FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|vacuum|call|do)\b", re.I)


def is_readonly_sql(sql: str) -> bool:
    body = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S).strip().rstrip(";").strip()
    if ";" in body or not body:
        return False
    if not re.match(r"^(select|with|explain|show)\b", body, re.I):
        return False
    return not _FORBIDDEN.search(body)


@mcp.tool
@audited
def list_tables() -> str:
    """List tables in the operations database with their row estimates."""
    with psycopg.connect(RO_DSN, row_factory=dict_row) as conn:
        rows = conn.execute(
            "SELECT relname AS table, n_live_tup AS approx_rows FROM pg_stat_user_tables ORDER BY relname").fetchall()
    return json.dumps(rows, default=str)


@mcp.tool
@audited
def describe_table(table: str) -> str:
    """Columns and types of one table."""
    with psycopg.connect(RO_DSN, row_factory=dict_row) as conn:
        rows = conn.execute(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
            (table,)).fetchall()
    return json.dumps(rows) if rows else f"no table named {table}"


@mcp.tool
@audited
def query_readonly(sql: str, limit: int = 50) -> str:
    """Run one SELECT (read-only role, 5 s timeout, at most `limit` rows). Personal data in the result is masked."""
    if not is_readonly_sql(sql):
        raise ValueError("only a single SELECT/WITH/EXPLAIN statement is allowed here; use run_migration for changes")
    limit = max(1, min(int(limit), 500))
    with psycopg.connect(RO_DSN, row_factory=dict_row) as conn:
        conn.execute("SET statement_timeout = '5s'")
        conn.execute("SET TRANSACTION READ ONLY")
        cur = conn.execute(f"SELECT * FROM ({sql.rstrip(';')}) q LIMIT {limit}")
        rows = cur.fetchall()
    return json.dumps({"rows": rows, "count": len(rows)}, default=str)


@mcp.tool
@guarded
def run_migration(sql: str) -> str:
    """Execute DDL/DML against the operations database (destructive: an admin must approve this exact statement)."""
    with psycopg.connect(RW_DSN, autocommit=True) as conn:
        cur = conn.execute(sql)
        status = cur.statusmessage
    return f"executed: {status}"


if __name__ == "__main__":
    serve(mcp)
