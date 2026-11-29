"""Conformance of the live gateway (CI, daily): challenge, metadata, role-filtered tools, PII masking, refusal of a
destructive tool for a plain user, and, when admin credentials are present, the full approval loop."""
from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drills"))
import mcpctl  # noqa: E402

MCP_URL, ISSUER, CONSOLE = mcpctl.MCP_URL, mcpctl.ISSUER, mcpctl.CONSOLE_URL
DESTRUCTIVE = mcpctl.DESTRUCTIVE


def short(name: str) -> str:
    return name.split("_", 1)[-1] if name.startswith(("ops-", "github")) else name


def test_unauthenticated_call_is_challenged():
    r = httpx.post(MCP_URL, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, timeout=30,
                   headers={"accept": "application/json, text/event-stream", "content-type": "application/json"})
    assert r.status_code == 401
    assert "resource_metadata" in r.headers.get("www-authenticate", "")


def test_protected_resource_metadata():
    r = httpx.get(f"{MCP_URL.rsplit('/mcp', 1)[0]}/.well-known/oauth-protected-resource/mcp", timeout=30)
    assert r.status_code == 200
    body = r.json()
    assert body["resource"].rstrip("/") == MCP_URL.rstrip("/")
    assert body["authorization_servers"]


def test_realm_discovery():
    r = httpx.get(f"{ISSUER}/.well-known/openid-configuration", timeout=30)
    assert r.status_code == 200 and r.json()["issuer"] == ISSUER


@pytest.fixture(scope="module")
def ci_tools():
    return asyncio.run(mcpctl.list_tools(mcpctl.token("ci")))


def test_user_sees_read_tools_only(ci_tools):
    names = {short(t["name"]) for t in ci_tools}
    assert {"list_tables", "query_readonly", "list_pods", "list_instances"} <= names
    assert not (names & DESTRUCTIVE), f"destructive tools visible to a plain user: {names & DESTRUCTIVE}"


def test_github_server_is_multiplexed(ci_tools):
    names = {short(t["name"]) for t in ci_tools}
    assert any(n in names for n in ("search_repositories", "get_file_contents", "list_issues"))


def test_read_tool_and_pii_masking():
    tok = mcpctl.token("ci")
    text, is_err, _ = asyncio.run(mcpctl.call_tool(tok, "query_readonly", {"sql": "select name, email, phone from customers order by id limit 5"}))
    assert not is_err, text
    assert "***@" in text and not re.search(r"[a-z0-9.]{3,}@example\.in", text)
    assert "+91 *****" in text and not re.search(r"\+91 9\d{4} \d{5}", text)


def test_destructive_tool_refused_for_plain_user():
    tok = mcpctl.token("ci")
    with pytest.raises(Exception) as exc:
        text, is_err, _ = asyncio.run(mcpctl.call_tool(tok, "run_migration", {"sql": "select 1"}))
        if is_err:
            raise RuntimeError(text)
    assert exc.value is not None


@pytest.mark.skipif(not os.environ.get("ALICE_PASSWORD") and not os.environ.get("E2E_ADMIN"), reason="admin credentials not provided")
def test_admin_approval_loop():
    tok = mcpctl.token("alice")
    args = {"namespace": "demo-apps", "name": "shop-web", "replicas": 2}
    text, is_err, _ = asyncio.run(mcpctl.call_tool(tok, "scale_deployment", args))
    assert "APPROVAL" in text, text
    aid = re.search(r"\b(A-[0-9a-f]{6})\b", text).group(1)
    t0 = time.perf_counter()
    r = httpx.post(f"{CONSOLE}/api/approvals/{aid}/approve", headers={"Authorization": f"Bearer {tok}"}, timeout=30)
    assert r.status_code == 200, r.text
    text2, is_err2, _ = asyncio.run(mcpctl.call_tool(tok, "scale_deployment", args))
    assert not is_err2 and f"[approved as {aid}]" in text2, text2
    assert time.perf_counter() - t0 < 30


def test_ledger_records_the_calls():
    rows = httpx.get(f"{CONSOLE}/api/audit?limit=50", timeout=30).json()
    tools = {r["tool"] for r in rows}
    assert "query_readonly" in tools
    assert all(r["decision"] in {"executed", "approval_required", "approval_pending", "denied", "error"} for r in rows)
