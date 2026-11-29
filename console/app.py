"""Approvals + audit console for the MCP gateway.

Admins (realm role mcp-admin) sign in with Keycloak (OIDC) and approve or deny destructive tool calls; everyone
can read the ledger and the stats. `/api/approvals/{id}/approve` takes a bearer token (same realm) so drills and
agents can approve programmatically. The ledger lives in Postgres (written by the servers); the gateway's own
access log lands in BigQuery through a log sink, and the dashboard compares the two (audit completeness).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from typing import Any

import jwt
import psycopg
from authlib.integrations.starlette_client import OAuth
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from psycopg.rows import dict_row
from starlette.middleware.sessions import SessionMiddleware

DSN = os.environ["MCP_DSN"]
ISSUER = os.environ["ISSUER"]                      # https://auth.<domain>/realms/mcp
JWKS_URL = os.environ.get("JWKS_URL", f"{ISSUER}/protocol/openid-connect/certs")
CLIENT_ID = os.environ.get("CLIENT_ID", "console")
CLIENT_SECRET = os.environ["CLIENT_SECRET"]
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8080")
PROJECT_ID = os.environ.get("PROJECT_ID", "")
BQ_TABLE = os.environ.get("BQ_TABLE", f"{PROJECT_ID}.audit.stdout")
MCP_URL = os.environ.get("MCP_URL", "")
DESTRUCTIVE = ["run_migration", "restart_deployment", "scale_deployment", "stop_instance"]

app = FastAPI(title="MCP approvals console")
app.add_middleware(SessionMiddleware, secret_key=os.environ["SESSION_SECRET"], https_only=PUBLIC_URL.startswith("https"), same_site="lax")
templates = Jinja2Templates(directory="templates")
oauth = OAuth()
oauth.register("keycloak", client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
               server_metadata_url=f"{ISSUER}/.well-known/openid-configuration",
               client_kwargs={"scope": "openid profile email"})
_jwks = jwt.PyJWKClient(JWKS_URL, cache_keys=True)


def db():
    return psycopg.connect(DSN, row_factory=dict_row, autocommit=True)


def roles_of(access_token: str, verify: bool = True) -> list[str]:
    try:
        if verify:
            key = _jwks.get_signing_key_from_jwt(access_token).key
            claims = jwt.decode(access_token, key, algorithms=["RS256"], audience="agentgateway", issuer=ISSUER, options={"verify_aud": False})
        else:
            claims = jwt.decode(access_token, options={"verify_signature": False})
        return sorted(r for r in claims.get("realm_access", {}).get("roles", []) if r.startswith("mcp-"))
    except Exception:
        return []


def user_of(request: Request) -> dict[str, Any] | None:
    return request.session.get("user")


def require_admin(request: Request) -> dict[str, Any]:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:]
        roles = roles_of(token)
        if "mcp-admin" not in roles:
            raise HTTPException(403, "mcp-admin role required")
        claims = jwt.decode(token, options={"verify_signature": False})
        return {"name": claims.get("preferred_username", "?"), "email": claims.get("email", ""), "roles": roles}
    u = user_of(request)
    if not u:
        raise HTTPException(401, "sign in first")
    if "mcp-admin" not in u["roles"]:
        raise HTTPException(403, "mcp-admin role required")
    return u


# ---------------------------------------------------------------------------
# Stats (Postgres ledger) + gateway rows (BigQuery), cached for a minute.
# ---------------------------------------------------------------------------
_cache: dict[str, Any] = {"t": 0.0, "bq": None}


def bq_gateway_calls(hours: int = 24) -> int | None:
    try:
        from google.cloud import bigquery
        sql = f"""SELECT COUNT(*) AS c FROM `{BQ_TABLE}`
                  WHERE timestamp > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {hours} HOUR)
                    AND jsonPayload.mcp_method_name = 'tools/call'"""
        return int(next(iter(bigquery.Client(project=PROJECT_ID).query(sql).result())).c)
    except Exception:
        return None


def stats(hours: int = 24) -> dict[str, Any]:
    with db() as conn:
        by_decision = conn.execute(
            "SELECT decision, count(*) c FROM audit_log WHERE ts > now() - make_interval(hours => %s) GROUP BY 1 ORDER BY 2 DESC", (hours,)).fetchall()
        lat = conn.execute(
            """SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) p50, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) p95,
                      count(*) n FROM audit_log WHERE decision='executed' AND ts > now() - make_interval(hours => %s)""", (hours,)).fetchone()
        red = conn.execute(
            "SELECT coalesce(sum((SELECT sum(v::int) FROM jsonb_each_text(redactions) kv(k, v))),0) n FROM audit_log WHERE ts > now() - make_interval(hours => %s)", (hours,)).fetchone()
        top = conn.execute(
            "SELECT target, tool, count(*) c FROM audit_log WHERE ts > now() - make_interval(hours => %s) GROUP BY 1,2 ORDER BY 3 DESC LIMIT 8", (hours,)).fetchall()
        users = conn.execute(
            "SELECT coalesce(nullif(user_name,''), user_sub) u, count(*) c FROM audit_log WHERE ts > now() - make_interval(hours => %s) GROUP BY 1 ORDER BY 2 DESC LIMIT 6", (hours,)).fetchall()
        pending = conn.execute("SELECT count(*) c FROM approvals WHERE status='pending'").fetchone()["c"]
        appr = conn.execute(
            """SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM decided_at - created_at)) p50,
                      count(*) n FROM approvals WHERE decided_at IS NOT NULL AND created_at > now() - make_interval(hours => %s)""", (hours,)).fetchone()
    if time.time() - _cache["t"] > 60:
        _cache.update(t=time.time(), bq=bq_gateway_calls(hours))
    ledger = sum(r["c"] for r in by_decision)
    return {"hours": hours, "by_decision": by_decision, "ledger_rows": ledger, "gateway_calls": _cache["bq"],
            "latency_p50_ms": lat["p50"], "latency_p95_ms": lat["p95"], "executed": lat["n"], "redactions": int(red["n"] or 0),
            "top_tools": top, "users": users, "pending": pending, "approval_p50_s": appr["p50"], "approvals_decided": appr["n"]}


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def ctx(request: Request, **kw: Any) -> dict[str, Any]:
    return {"request": request, "user": user_of(request), "mcp_url": MCP_URL, "now": dt.datetime.now(dt.timezone.utc), **kw}


@app.get("/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    with db() as conn:
        pending = conn.execute("SELECT * FROM approvals WHERE status='pending' ORDER BY created_at DESC").fetchall()
        recent = conn.execute("SELECT * FROM audit_log ORDER BY ts DESC LIMIT 25").fetchall()
    return templates.TemplateResponse(request, "index.html", ctx(request, pending=pending, recent=recent, s=stats()))


@app.get("/partials/pending", response_class=HTMLResponse)
def partial_pending(request: Request):
    with db() as conn:
        pending = conn.execute("SELECT * FROM approvals WHERE status='pending' ORDER BY created_at DESC").fetchall()
    return templates.TemplateResponse(request, "_pending.html", ctx(request, pending=pending))


@app.get("/approvals", response_class=HTMLResponse)
def approvals(request: Request):
    with db() as conn:
        rows = conn.execute("SELECT * FROM approvals ORDER BY created_at DESC LIMIT 100").fetchall()
    return templates.TemplateResponse(request, "approvals.html", ctx(request, rows=rows))


@app.get("/approvals/{aid}", response_class=HTMLResponse)
def approval(request: Request, aid: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=%s", (aid,)).fetchone()
        trail = conn.execute("SELECT * FROM audit_log WHERE approval_id=%s ORDER BY ts", (aid,)).fetchall()
    if not row:
        raise HTTPException(404, "no such request")
    return templates.TemplateResponse(request, "approval.html", ctx(request, row=row, trail=trail))


def decide(aid: str, status: str, who: dict[str, Any], reason: str = "") -> dict[str, Any]:
    with db() as conn:
        row = conn.execute(
            "UPDATE approvals SET status=%s, decided_by=%s, decided_at=now(), reason=%s WHERE id=%s AND status='pending' RETURNING *",
            (status, who.get("email") or who.get("name"), reason[:300], aid)).fetchone()
    if not row:
        raise HTTPException(409, "request is not pending")
    print(json.dumps({"event": "approval", "id": aid, "status": status, "by": who.get("email") or who.get("name"), "tool": row["tool"]}), flush=True)
    return row


@app.post("/approvals/{aid}/approve")
def approve_form(request: Request, aid: str, reason: str = Form("")):
    decide(aid, "approved", require_admin(request), reason)
    return RedirectResponse(f"/approvals/{aid}", status_code=303)


@app.post("/approvals/{aid}/deny")
def deny_form(request: Request, aid: str, reason: str = Form("")):
    decide(aid, "denied", require_admin(request), reason)
    return RedirectResponse(f"/approvals/{aid}", status_code=303)


@app.post("/api/approvals/{aid}/{verb}")
def approve_api(request: Request, aid: str, verb: str):
    if verb not in ("approve", "deny"):
        raise HTTPException(404)
    row = decide(aid, "approved" if verb == "approve" else "denied", require_admin(request))
    return {"id": aid, "status": row["status"], "tool": row["tool"], "seconds_open": (row["decided_at"] - row["created_at"]).total_seconds()}


@app.get("/api/approvals")
def api_pending():
    with db() as conn:
        return conn.execute("SELECT id, created_at, user_name, target, tool, args, status FROM approvals WHERE status='pending' ORDER BY created_at DESC").fetchall()


@app.get("/audit", response_class=HTMLResponse)
def audit(request: Request, limit: int = 100, tool: str = "", decision: str = ""):
    q, params = "SELECT * FROM audit_log WHERE true", []
    if tool:
        q += " AND tool=%s"; params.append(tool)
    if decision:
        q += " AND decision=%s"; params.append(decision)
    q += " ORDER BY ts DESC LIMIT %s"; params.append(max(1, min(limit, 1000)))
    with db() as conn:
        rows = conn.execute(q, params).fetchall()
    return templates.TemplateResponse(request, "audit.html", ctx(request, rows=rows, tool=tool, decision=decision, limit=limit))


@app.get("/api/stats")
def api_stats(hours: int = 24):
    return JSONResponse(json.loads(json.dumps(stats(hours), default=str)))


@app.get("/api/audit")
def api_audit(limit: int = 50):
    with db() as conn:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY ts DESC LIMIT %s", (max(1, min(limit, 1000)),)).fetchall()
    return JSONResponse(json.loads(json.dumps(rows, default=str)))


# ---------------------------------------------------------------------------
# OIDC login
# ---------------------------------------------------------------------------
@app.get("/login")
async def login(request: Request):
    return await oauth.keycloak.authorize_redirect(request, f"{PUBLIC_URL}/auth/callback")


@app.get("/auth/callback")
async def callback(request: Request):
    token = await oauth.keycloak.authorize_access_token(request)
    info = token.get("userinfo") or {}
    request.session["user"] = {"name": info.get("preferred_username", "?"), "email": info.get("email", ""),
                               "roles": roles_of(token["access_token"], verify=False)}
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)
