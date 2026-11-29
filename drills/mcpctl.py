#!/usr/bin/env python3
"""Tiny MCP client for drills, CI and the demo: gets a token from Keycloak as alice/bob/ci, talks to the gateway over
plain Streamable HTTP (JSON-RPC over POST, JSON or SSE answers), no SDK needed.

  mcpctl.py tools   --as bob
  mcpctl.py call    --as alice restart_deployment namespace=demo-apps name=shop-web
  mcpctl.py approve --as alice A-1a2b3c
  mcpctl.py latency --as bob --n 50 list_tables
  mcpctl.py token   --as ci

Passwords/secrets come from env (ALICE_PASSWORD, BOB_PASSWORD, CI_CLIENT_SECRET) or, locally, from Secret Manager
`platform-secrets` via gcloud. Never prints secrets.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from typing import Any

import httpx

DOMAIN = os.environ.get("DOMAIN", "jainosoft.com")
PROJECT_ID = os.environ.get("PROJECT_ID", "bj-ai-platform")
MCP_URL = os.environ.get("MCP_URL", f"https://mcp.{DOMAIN}/mcp")
ISSUER = os.environ.get("ISSUER", f"https://auth.{DOMAIN}/realms/mcp")
CONSOLE_URL = os.environ.get("CONSOLE_URL", f"https://console.{DOMAIN}")
DESTRUCTIVE = {"run_migration", "restart_deployment", "scale_deployment", "stop_instance"}
PROTOCOL = "2025-06-18"

_secrets: dict[str, str] | None = None


def secret(name: str) -> str:
    global _secrets
    if os.environ.get(name):
        return os.environ[name]
    if _secrets is None:
        out = subprocess.run(["gcloud", "secrets", "versions", "access", "latest", "--secret", "platform-secrets", "--project", PROJECT_ID],
                             capture_output=True, text=True)
        _secrets = json.loads(out.stdout) if out.returncode == 0 else {}
    if name not in _secrets:
        sys.exit(f"missing {name} (set it in the environment)")
    return _secrets[name]


def token(who: str) -> str:
    cached = os.environ.get(f"{who.upper()}_TOKEN")  # a token minted earlier (demo scenes reuse one for a few calls)
    if cached:
        return cached
    url = f"{ISSUER}/protocol/openid-connect/token"
    if who == "ci":
        data = {"grant_type": "client_credentials", "client_id": "ci", "client_secret": secret("CI_CLIENT_SECRET")}
    else:
        data = {"grant_type": "password", "client_id": "agentgateway", "username": who, "password": secret(f"{who.upper()}_PASSWORD"), "scope": "openid profile email"}
    r = httpx.post(url, data=data, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


class MCPError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status


class Session:
    """Minimal Streamable-HTTP MCP session: initialize, tools/list, tools/call."""

    def __init__(self, tok: str, url: str = MCP_URL):
        self.url, self.sid, self._id = url, None, 0
        self.http = httpx.Client(timeout=httpx.Timeout(60, read=120), headers={
            "Authorization": f"Bearer {tok}", "Accept": "application/json, text/event-stream", "Content-Type": "application/json",
            "MCP-Protocol-Version": PROTOCOL})

    def _post(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        headers = {"Mcp-Session-Id": self.sid} if self.sid else {}
        r = self.http.post(self.url, json=payload, headers=headers)
        if r.status_code >= 400:
            raise MCPError(r.status_code, r.text)
        if "mcp-session-id" in r.headers:
            self.sid = r.headers["mcp-session-id"]
        if r.status_code == 202 or not r.content:
            return None
        if r.headers.get("content-type", "").startswith("text/event-stream"):
            want = payload.get("id")
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    try:
                        msg = json.loads(line[5:].strip())
                    except Exception:
                        continue
                    if msg.get("id") == want and ("result" in msg or "error" in msg):
                        return msg
            raise MCPError(r.status_code, "no response in SSE stream: " + r.text[:200])
        return r.json()

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._id += 1
        msg = self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})
        if msg is None:
            return None
        if "error" in msg:
            raise MCPError(200, json.dumps(msg["error"]))
        return msg["result"]

    def __enter__(self) -> "Session":
        self.rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "mcpctl", "version": "1.0"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.sid:
            try:
                self.http.delete(self.url, headers={"Mcp-Session-Id": self.sid})
            except Exception:
                pass
        self.http.close()

    def tools(self) -> list[dict[str, Any]]:
        return self.rpc("tools/list").get("tools", [])

    def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        if name.startswith(("ops-db_", "ops-k8s_", "ops-cloud_", "github_")):
            full = name  # already the gateway's prefixed name: no tools/list round trip
        else:
            names = {t["name"] for t in self.tools()}
            full = name if name in names else next((t for t in names if t.endswith("_" + name)), name)
        res = self.rpc("tools/call", {"name": full, "arguments": args})
        text = "\n".join(c.get("text", "") for c in res.get("content", []) if isinstance(c, dict))
        return text, bool(res.get("isError"))


def list_tools(tok: str) -> list[dict[str, Any]]:
    with Session(tok) as s:
        return [{"name": t["name"], "description": (t.get("description") or "").split("\n")[0][:90]} for t in s.tools()]


def call_tool(tok: str, name: str, args: dict[str, Any]) -> tuple[str, bool, float]:
    t0 = time.perf_counter()
    with Session(tok) as s:
        text, is_err = s.call(name, args)
    return text, is_err, time.perf_counter() - t0


def parse_args(items: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for it in items:
        k, _, v = it.partition("=")
        try:
            out[k] = json.loads(v)
        except Exception:
            out[k] = v
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["token", "tools", "call", "approve", "deny", "latency", "stats", "pending"])
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--as", dest="who", default="bob")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_intermixed_args()

    if a.cmd == "token":
        t = token(a.who)
        print(f"token for {a.who}: {len(t)} chars (not printed)")
        return
    if a.cmd in ("stats", "pending"):
        r = httpx.get(f"{CONSOLE_URL}/api/{'stats' if a.cmd == 'stats' else 'approvals'}", timeout=30)
        print(json.dumps(r.json(), indent=1, default=str))
        return
    tok = token(a.who)
    if a.cmd == "tools":
        tools = list_tools(tok)
        if a.json:
            print(json.dumps(tools))
            return
        print(f"{a.who} sees {len(tools)} tools through {MCP_URL}")
        for t in tools:
            flag = "  [destructive]" if t["name"].split("_", 1)[-1] in DESTRUCTIVE or t["name"] in DESTRUCTIVE else ""
            print(f"  {t['name']:<34} {t['description']}{flag}")
    elif a.cmd == "call":
        name, args = a.rest[0], parse_args(a.rest[1:])
        try:
            text, is_err, secs = call_tool(tok, name, args)
            print(f"[{a.who} -> {name} {json.dumps(args)}] {'ERROR ' if is_err else ''}({secs*1000:.0f} ms)")
            print(text)
        except MCPError as exc:
            print(f"[{a.who} -> {name} {json.dumps(args)}] REFUSED by the gateway: {exc}")
            sys.exit(3)
    elif a.cmd in ("approve", "deny"):
        aid = a.rest[0]
        r = httpx.post(f"{CONSOLE_URL}/api/approvals/{aid}/{a.cmd}", headers={"Authorization": f"Bearer {tok}"}, timeout=30)
        print(r.status_code, r.text[:300])
    elif a.cmd == "latency":
        name, args = a.rest[0], parse_args(a.rest[1:])
        full: list[float] = []
        only: list[float] = []
        with Session(tok) as s:
            for _ in range(a.n):
                t0 = time.perf_counter()
                s.call(name, args)
                full.append((time.perf_counter() - t0) * 1000)
                t1 = time.perf_counter()
                s.rpc("tools/call", {"name": next(t["name"] for t in s.tools() if t["name"].endswith(name)), "arguments": args})
                only.append((time.perf_counter() - t1) * 1000)
        for label, xs in (("tools/list + tools/call", full), ("tools/call only", only)):
            xs.sort()
            p95 = xs[min(len(xs) - 1, int(0.95 * len(xs)))]
            print(f"{name} x{a.n} {label:<24} p50 {statistics.median(xs):6.0f} ms   p95 {p95:6.0f} ms   min {xs[0]:5.0f} ms")


if __name__ == "__main__":
    main()
