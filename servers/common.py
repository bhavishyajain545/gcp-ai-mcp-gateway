"""Shared plumbing for the MCP servers behind the gateway.

Every tool is wrapped by `audited` (who, what, how long, what was redacted -> Postgres ledger) and destructive tools
by `guarded` as well: the first call creates a pending approval and returns instructions, the same call after an
admin approved it in the console executes. The gateway already authenticated the caller (JWT) and authorised the
tool (CEL rules); the servers trust the identity headers the gateway adds and never see unauthenticated traffic.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import inspect
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from typing import Any, Callable

import psycopg
from psycopg.rows import dict_row

TARGET = os.environ.get("MCP_TARGET", "unknown")
CONSOLE_URL = os.environ.get("CONSOLE_URL", "https://console.futurnex.io")
APPROVAL_TTL_MIN = int(os.environ.get("APPROVAL_TTL_MIN", "15"))
MAX_RESULT_CHARS = 20000


# ---------------------------------------------------------------------------
# Identity: headers set by the gateway's `transformations` policy, else the forwarded bearer token (unverified
# decode: the gateway verified signature, issuer, audience and expiry before the request reached us).
# ---------------------------------------------------------------------------
def _headers() -> dict[str, str]:
    try:
        from fastmcp.server.dependencies import get_http_headers
        return {k.lower(): v for k, v in get_http_headers().items()}
    except Exception:
        return {}


def _jwt_payload(token: str) -> dict[str, Any]:
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(part))
    except Exception:
        return {}


def caller() -> dict[str, Any]:
    h = _headers()
    claims: dict[str, Any] = {}
    auth = h.get("authorization", "")
    if auth.lower().startswith("bearer "):
        claims = _jwt_payload(auth[7:])
    roles = sorted((claims.get("realm_access") or {}).get("roles", []))
    return {
        "sub": h.get("x-user-sub") or claims.get("sub") or "anonymous",
        "email": h.get("x-user-email") or claims.get("email") or "",
        "name": h.get("x-user-name") or claims.get("preferred_username") or "",
        "roles": [r for r in roles if r.startswith("mcp-")],
    }


# ---------------------------------------------------------------------------
# PII redaction of tool output (what the model sees), counted in the ledger.
# ---------------------------------------------------------------------------
_PATTERNS: list[tuple[str, re.Pattern[str], Callable[[re.Match[str]], str]]] = [
    ("email", re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"), lambda m: f"{m.group(1)}***@{m.group(2)}"),
    ("card", re.compile(r"(?<![\d-])(?:\d{4}[ -]?){3}\d{4}(?![ -]?\d)"), lambda m: "**** **** **** " + m.group(0)[-4:]),
    ("aadhaar", re.compile(r"(?<![\d-])\d{4}[ -]?\d{4}[ -]?\d{4}(?![ -]?\d)"), lambda m: "XXXX-XXXX-" + m.group(0)[-4:]),
    ("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), lambda m: m.group(0)[:2] + "XXXXXXX" + m.group(0)[-1]),
    ("phone", re.compile(r"(?<!\d)(?:\+91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)"), lambda m: "+91 ***** " + re.sub(r"\D", "", m.group(0))[-4:]),
]


def redact(text: str) -> tuple[str, dict[str, int]]:
    counts: dict[str, int] = {}
    for name, pat, repl in _PATTERNS:
        text, n = pat.subn(repl, text)
        if n:
            counts[name] = n
    return text, counts


# ---------------------------------------------------------------------------
# Ledger + approvals in Postgres (db `mcp`).
# ---------------------------------------------------------------------------
@contextmanager
def db():
    conn = psycopg.connect(os.environ["MCP_DSN"], row_factory=dict_row, autocommit=True)
    try:
        yield conn
    finally:
        conn.close()


def _args_hash(tool: str, args: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps({"tool": tool, "args": args}, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _public_args(sig: inspect.Signature, args: tuple, kwargs: dict) -> dict[str, Any]:
    bound = sig.bind_partial(*args, **kwargs)
    bound.apply_defaults()
    return {k: v for k, v in bound.arguments.items()}


def record(user: dict[str, Any], tool: str, args: dict[str, Any], decision: str, latency_ms: float, *,
           approval_id: str | None = None, redactions: dict[str, int] | None = None, note: str = "") -> None:
    red_json, _ = redact(json.dumps(args, default=str))
    try:
        with db() as conn:
            conn.execute(
                """INSERT INTO audit_log(user_sub, user_email, user_name, roles, target, tool, args, decision, latency_ms,
                                         approval_id, redactions, note)
                   VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s::jsonb,%s)""",
                (user["sub"], user["email"], user["name"], ",".join(user["roles"]), TARGET, tool, red_json, decision,
                 round(latency_ms, 1), approval_id, json.dumps(redactions or {}), note[:500]),
            )
    except Exception as exc:  # the ledger must never break the tool
        print(json.dumps({"event": "ledger_error", "error": str(exc)}), flush=True)


def _finish(result: Any) -> tuple[str, dict[str, int]]:
    text = result if isinstance(result, str) else json.dumps(result, default=str, indent=1)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + f"\n... truncated ({len(text)} chars)"
    return redact(text)


def audited(fn: Callable[..., Any]) -> Callable[..., str]:
    """Read tool: run, redact PII in the output, write the ledger row."""
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> str:
        user, t0 = caller(), time.perf_counter()
        pub = _public_args(sig, args, kwargs)
        try:
            out, red = _finish(fn(*args, **kwargs))
        except Exception as exc:
            record(user, fn.__name__, pub, "error", (time.perf_counter() - t0) * 1000, note=f"{type(exc).__name__}: {exc}")
            raise
        record(user, fn.__name__, pub, "executed", (time.perf_counter() - t0) * 1000, redactions=red)
        return out

    return wrapper


def guarded(fn: Callable[..., Any]) -> Callable[..., str]:
    """Destructive tool: needs an approval row for (user, tool, args) that an admin approved within the TTL."""
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> str:
        user, t0 = caller(), time.perf_counter()
        pub = _public_args(sig, args, kwargs)
        h = _args_hash(fn.__name__, pub)
        with db() as conn:
            conn.execute("UPDATE approvals SET status='expired' WHERE status IN ('pending','approved') AND created_at < now() - make_interval(mins => %s)", (APPROVAL_TTL_MIN,))
            ok = conn.execute(
                "SELECT id FROM approvals WHERE status='approved' AND user_sub=%s AND args_hash=%s ORDER BY decided_at DESC LIMIT 1",
                (user["sub"], h)).fetchone()
            if ok:
                conn.execute("UPDATE approvals SET status='consumed', consumed_at=now() WHERE id=%s", (ok["id"],))
            else:
                row = conn.execute(
                    "SELECT id, status, reason FROM approvals WHERE user_sub=%s AND args_hash=%s AND status IN ('pending','denied') ORDER BY created_at DESC LIMIT 1",
                    (user["sub"], h)).fetchone()
                if row and row["status"] == "pending":
                    record(user, fn.__name__, pub, "approval_pending", (time.perf_counter() - t0) * 1000, approval_id=row["id"])
                    return (f"APPROVAL PENDING: request {row['id']} for {fn.__name__} is waiting for an admin at "
                            f"{CONSOLE_URL}/approvals/{row['id']}. Call the tool again with the same arguments once it is approved.")
                if row and row["status"] == "denied":
                    conn.execute("UPDATE approvals SET status='closed' WHERE id=%s", (row["id"],))
                    record(user, fn.__name__, pub, "denied", (time.perf_counter() - t0) * 1000, approval_id=row["id"], note=row["reason"] or "")
                    return f"DENIED: an admin denied request {row['id']} for {fn.__name__}" + (f": {row['reason']}" if row["reason"] else ".")
                new_id = "A-" + secrets.token_hex(3)
                conn.execute(
                    "INSERT INTO approvals(id, user_sub, user_email, user_name, target, tool, args, args_hash) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s)",
                    (new_id, user["sub"], user["email"], user["name"], TARGET, fn.__name__, json.dumps(pub, default=str), h))
                record(user, fn.__name__, pub, "approval_required", (time.perf_counter() - t0) * 1000, approval_id=new_id)
                return (f"APPROVAL REQUIRED: {fn.__name__} is a destructive tool. Request {new_id} was created for an admin at "
                        f"{CONSOLE_URL}/approvals/{new_id} (valid {APPROVAL_TTL_MIN} min). Call the tool again with exactly the same "
                        f"arguments once it is approved; do not retry before that.")
        try:
            out, red = _finish(fn(*args, **kwargs))
        except Exception as exc:
            record(user, fn.__name__, pub, "error", (time.perf_counter() - t0) * 1000, approval_id=ok["id"], note=f"{type(exc).__name__}: {exc}")
            raise
        record(user, fn.__name__, pub, "executed", (time.perf_counter() - t0) * 1000, approval_id=ok["id"], redactions=red)
        return f"[approved as {ok['id']}] " + out

    return wrapper


def serve(mcp: Any, port: int = 8000) -> None:
    """Streamable-HTTP, stateless (any replica can answer), with a plain /health for the load balancer."""
    import uvicorn
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "target": TARGET})

    app = mcp.http_app(path="/mcp", stateless_http=True)
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
