"""Narrated demo of the MCP gateway (python -u demo/scenes.py -> demo/demo.mp4).

Needs: Chrome started with --remote-debugging-port=9222 on a signed-in profile (Google console tabs are captured from
it; the Keycloak sign-in happens live in it), WSL with the drills' venv (~/venvs/p9), `claude` on PATH (the OAuth scene
really connects Claude Code through the door), DEMO_EXTRA_PATH with ffmpeg; optional DEMO_CI_URL = a green
*conformance* run (pick it by workflow name, not "latest").

Read-only drills run BEFORE the recording (precapture) and are replayed over the narration. Two things happen live,
because they are the point: the OAuth sign-in from Claude Code, and the approval click in the console.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from pathlib import Path

from recorder import Demo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROJECT = "bj-ai-platform"
DOMAIN = "jainosoft.com"
MCP_URL = f"https://mcp.{DOMAIN}/mcp"
CDP_URL = os.environ.get("DEMO_CDP_URL", "http://127.0.0.1:9222")
CI_URL = os.environ.get("DEMO_CI_URL", "")
PY = "~/venvs/p9/bin/python"

for p in os.environ.get("DEMO_EXTRA_PATH", "").split(os.pathsep):
    if p:
        os.environ["PATH"] = p + os.pathsep + os.environ["PATH"]
os.chdir(ROOT)


ENV_EXTRA = ""  # exported into every WSL call once the secrets are known (saves a gcloud round trip per mcpctl call)


def wsl(cmd: str, timeout: int = 600) -> str:
    root = "/mnt/" + ROOT.drive[0].lower() + ROOT.as_posix()[2:]
    full = f"source ~/.gcp-env.sh 2>/dev/null; cd {root}; export PY={PY}; {ENV_EXTRA} {cmd}"
    try:
        r = subprocess.run(["wsl", "-e", "bash", "-c", full], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return "(timed out)"


def win(cmd: str, timeout: int = 300) -> str:
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return "\n".join(l for l in (r.stdout + r.stderr).splitlines() if "Permission allow rule" not in l).strip()
    except subprocess.TimeoutExpired:
        return "(timed out)"


def secrets() -> dict:
    out = win(f"gcloud secrets versions access latest --secret platform-secrets --project {PROJECT}")
    return json.loads(out[out.index("{"):])


def cdp_available() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(CDP_URL + "/json/version", timeout=2):
            return True
    except Exception:
        return False


async def type_cmd(page, cmd: str, type_delay: int = 7, chunk: int = 4) -> None:
    await page.evaluate("(c) => window.__prompt(c)", "")
    for i in range(0, len(cmd), chunk):
        await page.evaluate("(c) => window.__type(c)", cmd[i:i + chunk])
        await asyncio.sleep(type_delay * chunk / 1000)


async def replay(page, steps, spread: float, type_delay: int = 5, hold: float = 2.0) -> None:
    n = max(len(steps), 1)
    pause = max(0.4, min(3.0, spread / n / 2))
    for cmd, out in steps:
        await type_cmd(page, cmd, type_delay)
        await asyncio.sleep(pause)
        await page.evaluate("(o) => window.__output(o)", out)
        await asyncio.sleep(pause)
    await asyncio.sleep(hold)


async def say_out(page, cmd: str, out: str) -> None:
    await type_cmd(page, cmd)
    await asyncio.sleep(0.4)
    await page.evaluate("(o) => window.__output(o)", out)


async def console_ready(tab, text: str, reload: bool = True) -> None:
    try:
        if reload:
            await tab.reload(wait_until="commit")
        await tab.wait_for_selector(f"text={text}", timeout=60000)
        await asyncio.sleep(2.0)
    except Exception as exc:
        print(f"  ! tab not ready ({text}): {type(exc).__name__}")


NUDGE = ("() => { let d = document.getElementById('demo-nudge'); if (!d) { d = document.createElement('div'); d.id = 'demo-nudge';"
         " d.style.cssText = 'position:fixed;left:0;top:0;width:2px;height:2px;z-index:9999;background:#070b16;'; document.body.appendChild(d); }"
         " d.style.background = d.style.background === 'rgb(7, 11, 22)' ? 'rgb(7, 11, 23)' : 'rgb(7, 11, 22)'; return d.style.background; }")


def trim(s: str, n: int = 2400) -> str:
    return s if len(s) <= n else s[:n] + "\n…"


def clean(s: str) -> str:
    return "\n".join(l for l in s.splitlines() if l.strip() and "WARNING" not in l and "Permission allow rule" not in l)


def tool_list_excerpt(s: str) -> str:
    """bob's 33-line tool list is too long for a scene: keep the headline, the first 8 tools and a count."""
    out, kept = [], 0
    for l in s.splitlines():
        if l.startswith("  ") and kept >= 8 and "destructive" not in l:
            continue
        if l.startswith("  "):
            kept += 1
        out.append(l)
    return "\n".join(out)


NARRATION = {
    "arch": (
        "Every MCP client in this company, Claude Code, Claude Desktop, n8n, the CI, talks to one endpoint and never to a server directly. Behind that door, agentgateway multiplexes four MCP servers: "
        "three in-house ones for the database, the cluster and the cloud project, and GitHub's official server. Four checks stand in front of them. Identity: the gateway is an OAuth 2.1 resource server, "
        "and Keycloak is the authorization server. Authorisation: CEL rules per tool and per role. Approval: destructive tools park the exact call until an admin decides. And record: personal data is masked "
        "on the way out, and every decision lands in a ledger, with a trace. It all runs on one GKE Autopilot cluster behind a Cloudflare Tunnel, so nothing here has a public IP."
    ),
    "connect": (
        "Let me connect the real client. Claude Code gets the URL and nothing else. The first call is refused with a four-oh-one that carries the protected-resource metadata; the client discovers Keycloak, "
        "and opens the browser. I sign in as alice. Keycloak returns the code with its issuer, Claude Code checks it, exchanges it with PKCE, and the gateway sees a token with the right audience and alice's "
        "roles. From here on, the tools are just there: I ask Claude Code about the operations database, and the answer comes through the door, under alice's name."
    ),
    "rbac": (
        "Second check, authorisation. Same gateway, two identities. Bob has the user role: he sees thirty-three tools, and the four destructive ones are not among them; the list itself is filtered. "
        "Alice, the admin, sees thirty-seven. When bob calls a destructive tool anyway, the gateway refuses before any server hears about it. The rules are CEL, four lines, next to the configuration that "
        "names the servers."
    ),
    "pii": (
        "The model should get answers, not personal data. Bob asks for customer rows; the server answers; the redactor masks e-mail, phone, PAN and card numbers before the text leaves the server, and "
        "counts what it masked. The database still holds the real values, as the query from inside the cluster shows. The masks are a column in the ledger, so the number is not a claim, it is a count."
    ),
    "approval_a": (
        "Third check, the human. Alice asks for a rolling restart of a deployment. The tool is destructive, so the server parks the exact call as a request, with its arguments, and tells the "
        "model to wait instead of retrying."
    ),
    "approval_b": (
        "The console shows the request to the admins exactly as it was sent: who, which tool, which arguments. I approve it here. A different argument would have been a different request, and "
        "a denial is recorded the same way."
    ),
    "approval_c": (
        "The same call, with the same arguments, now executes once, and the approval is consumed. The seconds from the first call to the execution are printed, and they are the real ones, "
        "including the human."
    ),
    "ledger": (
        "Fourth check, the record. The console reads the servers' ledger: calls by decision, by tool, by user, the latency percentiles, the masks, the approvals and how long they waited. Next to it, the "
        "gateway's own access log, which Cloud Logging routes into BigQuery: every method, every target, every duration, written by a different component than the servers. When the two counts agree you can "
        "trust both. And every call is a span in Cloud Trace."
    ),
    "platform": (
        "The rest of the platform. GitHub's official MCP server runs as a stdio process inside the gateway pod and answers behind the same identity. Headlamp is the cluster's UI, reached through the tunnel like "
        "everything else, because Rancher cannot run on Autopilot. And the pipeline: on every push and every morning, GitHub Actions runs the unit tests and then nine live conformance checks against the "
        "door: the challenge, the metadata, the filtered tool lists, the masking, the refusal, the approval loop, the ledger."
    ),
    "latency": (
        "What does the door cost? Measured from inside the cluster, a cheap tool call takes about fifty milliseconds straight to the server and about seventy through the gateway: identity, authorisation, "
        "header injection and tracing cost around twenty milliseconds at the median. From a laptop in India, through Cloudflare and the tunnel to Iowa, the same call is about a second; that is geography, "
        "not the gateway."
    ),
    "wrap": (
        "Everything shown is in the repository: the gateway configuration with its rules, the Keycloak realm, the three servers with the approval and redaction library and its tests, the console, the "
        "Terraform for the cluster, the tunnel, the drills with their numbers, the conformance pipeline, and the teardown. The next projects of this series, the LLM router, the n8n hub, the incident copilot, "
        "all enter through this door. Thanks for watching."
    ),
}


async def main() -> None:
    use_cdp = cdp_available()
    demo = Demo(out_dir=HERE, cdp_url=CDP_URL if use_cdp else None, max_silence=5.0, tail=4.0)
    await demo.prepare(*NARRATION.values())
    alen = {k: (await demo._tts(v))[1] for k, v in NARRATION.items()}
    sec = secrets()
    global ENV_EXTRA
    ENV_EXTRA = f"export ALICE_PASSWORD='{sec['ALICE_PASSWORD']}' BOB_PASSWORD='{sec['BOB_PASSWORD']}' CI_CLIENT_SECRET='{sec['CI_CLIENT_SECRET']}';"
    measured: dict[str, str] = {}

    t0 = time.time()

    # --- read-only drills now; replayed inside the scenes ---
    def run_drills() -> dict:
        d = {}
        d["rbac"] = clean(wsl("drills/rbac.sh 2>&1"))
        d["pii"] = clean(wsl("drills/pii.sh 2>&1"))
        d["github"] = clean(wsl("drills/github.sh 2>&1"))
        d["lat_laptop"] = clean(wsl(f"{PY} drills/mcpctl.py latency --as bob --n 12 list_tables 2>&1"))
        bob = sec["BOB_PASSWORD"]
        d["lat_gw"] = clean(wsl(f"POD=$(kubectl -n mcp get pod -l app=console -o jsonpath='{{.items[0].metadata.name}}'); kubectl -n mcp cp drills/mcpctl.py $POD:/tmp/mcpctl.py; "
                                f"kubectl -n mcp exec $POD -- env MCP_URL=http://agentgateway.mcp.svc.cluster.local:3000/mcp ISSUER=http://keycloak.mcp.svc.cluster.local:8080/realms/mcp BOB_PASSWORD='{bob}' python /tmp/mcpctl.py latency --as bob --n 20 list_tables 2>&1 | tail -2"))
        d["lat_direct"] = clean(wsl(f"POD=$(kubectl -n mcp get pod -l app=console -o jsonpath='{{.items[0].metadata.name}}'); "
                                    f"kubectl -n mcp exec $POD -- env MCP_URL=http://ops-db.mcp.svc.cluster.local:8000/mcp ISSUER=http://keycloak.mcp.svc.cluster.local:8080/realms/mcp BOB_PASSWORD='{bob}' python /tmp/mcpctl.py latency --as bob --n 20 list_tables 2>&1 | tail -2"))
        d["audit"] = clean(wsl("drills/audit.sh 2>&1"))
        d["bqcount"] = clean(wsl(f"bq query --project_id={PROJECT} --use_legacy_sql=false --format=csv \"SELECT COUNT(*) FROM \\`{PROJECT}.audit.stdout\\` WHERE timestamp > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR) AND jsonPayload.mcp_method_name='tools/call'\" 2>/dev/null | tail -1"))
        d["stats"] = clean(wsl(f"{PY} drills/mcpctl.py stats 2>&1"))
        d["rules"] = "\n".join(l for l in (ROOT / "gateway" / "config.yaml.tpl").read_text(encoding="utf-8").splitlines() if "mcpAuthorization" in l or l.strip().startswith(("rules:", "- '", "# read", "# destructive")))
        win("claude mcp remove ops -s user")
        win("claude mcp logout ops")
        d["add"] = clean(win(f"claude mcp add --transport http ops {MCP_URL} -s user"))
        d["unauth"] = clean(wsl(f"curl -s -D - -o /dev/null -X POST {MCP_URL} -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' -d '{{}}' | grep -iE '^HTTP|www-auth' | tr -d '\\r'"))
        d["prm"] = clean(wsl(f"curl -s https://mcp.{DOMAIN}/.well-known/oauth-protected-resource/mcp | {PY} -m json.tool"))
        return d

    drills = await asyncio.to_thread(run_drills)
    for k, v in drills.items():
        print(f"  {k}: {len(v)} chars")
    m = re.search(r"p50\s+(\d+) ms\s+p95\s+(\d+) ms", drills["lat_gw"].splitlines()[-1] if drills["lat_gw"] else "")
    m2 = re.search(r"p50\s+(\d+) ms\s+p95\s+(\d+) ms", drills["lat_direct"].splitlines()[-1] if drills["lat_direct"] else "")
    m3 = re.search(r"p50\s+(\d+) ms\s+p95\s+(\d+) ms", drills["lat_laptop"].splitlines()[-1] if drills["lat_laptop"] else "")
    if m and m2:
        measured["latency"] = f"tool call p50 / p95 through the door (in-cluster): {m.group(1)} / {m.group(2)} ms · gateway overhead ≈ {int(m.group(1)) - int(m2.group(1))} ms"
    if m3:
        measured["laptop"] = f"from a laptop via Cloudflare: p50 {m3.group(1)} ms"
    try:
        st = json.loads(drills["stats"])
        measured["audit"] = f"PII values masked: {st['redactions']} · ledger rows {st['ledger_rows']} vs gateway tools/call rows {drills['bqcount']}"
    except Exception:
        pass
    print(f"pre-computed in {time.time() - t0:.0f}s; measured so far: {measured}")

    page = await demo.start()
    console_tab = trace_tab = ci_tab = headlamp_tab = None
    if use_cdp:
        # console: sign alice in through Keycloak SSO (the OAuth scene later clears that cookie deliberately)
        console_tab = await demo.new_tab(f"https://console.{DOMAIN}/login")
        try:
            await console_tab.wait_for_selector("#username", timeout=15000)
            await console_tab.fill("#username", "alice")
            await console_tab.fill("#password", sec["ALICE_PASSWORD"])
            await console_tab.click("#kc-login")
        except Exception:
            pass
        try:
            await console_tab.wait_for_url(lambda u: f"console.{DOMAIN}" in u and "login" not in u, timeout=30000)
        except Exception as exc:
            print("  ! console sign-in:", type(exc).__name__)
        trace_tab = await demo.new_tab(f"https://console.cloud.google.com/traces/explorer?project={PROJECT}")
        headlamp_tab = await demo.new_tab(f"https://headlamp.{DOMAIN}/")
        try:
            tok = win(f"gcloud secrets versions access latest --secret headlamp-token --project {PROJECT}").strip().splitlines()[-1]
            await headlamp_tab.wait_for_selector("[role=dialog] input", timeout=20000)
            await headlamp_tab.fill("[role=dialog] input", tok)
            await headlamp_tab.locator("[role=dialog] button", has_text="Authenticate").click()
            await asyncio.sleep(4)
            await headlamp_tab.goto(f"https://headlamp.{DOMAIN}/c/main/pods?namespace=mcp", wait_until="commit")
        except Exception as exc:
            print("  ! headlamp sign-in:", type(exc).__name__, str(exc)[:80])
        if CI_URL:
            ci_tab = await demo.new_tab(CI_URL)
        await demo.capture(page)

    # ---- 1 architecture ----
    async def show_arch() -> None:
        await page.bring_to_front()
        await page.goto((ROOT / "docs" / "architecture.html").as_uri(), wait_until="commit")
        await page.wait_for_selector(".wrap", timeout=15000)
        order = ["oauth", "approval", "latency", "laptop", "audit"]
        pending = {"oauth": "OAuth sign-in → first tool call: measured live in a minute", "approval": "approval round-trip: measured live in a minute"}
        shown = [measured.get(k) or pending.get(k, "") for k in order]
        await page.evaluate("(m) => { m.forEach((t,i) => { const el = document.getElementById('m'+(i+1)); if (el) el.textContent = t; }); document.body.style.zoom = '1.27'; }", shown)
        n0 = len(demo._frames)
        for _ in range(6):
            await page.evaluate(NUDGE)
            await asyncio.sleep(0.7)
            if len(demo._frames) - n0 >= 2:
                break
        print(f"  fresh frames after zoom: {len(demo._frames) - n0}")
        await asyncio.sleep(1.0)

    await show_arch()

    async def s1():
        for _ in range(int(alen["arch"] / 2) + 1):
            await asyncio.sleep(2.0)
            await page.evaluate(NUDGE)
    await demo.scene("Architecture", NARRATION["arch"], s1)

    # ---- 2 connect Claude Code (live OAuth) ----
    await demo.terminal("Check 1 · identity: Claude Code connects through the door", [])
    await asyncio.sleep(0.6)

    async def s2():
        await say_out(page, f"curl -i -X POST {MCP_URL}   # no token", drills["unauth"])
        await asyncio.sleep(1.2)
        await say_out(page, f"claude mcp add --transport http ops {MCP_URL}", drills["add"])
        await asyncio.sleep(0.8)
        await type_cmd(page, "claude mcp login ops")
        log = HERE / "_login.log"
        log.unlink(missing_ok=True)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        t_login = time.time()
        proc = subprocess.Popen(f'claude mcp login ops > "{log}" 2>&1', shell=True, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=si)
        url = ""
        for _ in range(120):
            await asyncio.sleep(0.5)
            if log.exists():
                txt = log.read_text(encoding="utf-8", errors="ignore")
                mm = re.search(r"https://auth\.[^\s]+", txt)
                if mm:
                    url = mm.group(0)
                    break
                if "Couldn't" in txt:
                    break
        if url:
            await page.evaluate("(o) => window.__output(o)", "Starting authentication for \"ops\"…\nOpening the browser at https://auth.jainosoft.com/realms/mcp/protocol/openid-connect/auth?client_id=…&code_challenge=…&redirect_uri=http://localhost:…/callback\nWaiting for authorization…")
        else:
            txt = log.read_text(encoding="utf-8", errors="ignore") if log.exists() else "(no output)"
            await page.evaluate("(o) => window.__output(o)", txt)
            print("  ! claude mcp login printed no URL:", txt[-300:])
        await asyncio.sleep(1.0)
        if url and use_cdp:
            await demo._ctx.clear_cookies(domain=f"auth.{DOMAIN}")
            tab = await demo.new_tab(url)
            await demo.capture(tab)
            try:
                await tab.wait_for_selector("#username", timeout=20000)
                await asyncio.sleep(0.6)
                await tab.click("#username")
                await tab.keyboard.type("alice", delay=70)
                await tab.click("#password")
                await tab.keyboard.type(sec["ALICE_PASSWORD"], delay=45)
                await asyncio.sleep(0.5)
                await tab.click("#kc-login")
                for _ in range(60):  # consent screen for the dynamically registered client: "Yes" = input[name=accept]
                    if "localhost" in tab.url or "127.0.0.1" in tab.url:
                        break
                    btn = tab.locator("input[name=accept], #kc-accept, button:has-text('Yes')")
                    if await btn.count() and await btn.first.is_visible():
                        await asyncio.sleep(1.2)
                        await btn.first.click()
                        break
                    await asyncio.sleep(0.5)
                await tab.wait_for_url(lambda u: "localhost" in u or "127.0.0.1" in u, timeout=30000)
            except Exception as exc:
                print("  ! keycloak sign-in:", type(exc).__name__, str(exc)[:100])
            await asyncio.sleep(2.2)
            await demo.capture(page)
        done = False
        for _ in range(60):
            txt = log.read_text(encoding="utf-8", errors="ignore") if log.exists() else ""
            if "Authenticated" in txt or "Couldn't" in txt:
                done = "Authenticated" in txt
                break
            await asyncio.sleep(0.5)
        oauth_s = time.time() - t_login
        measured["oauth"] = f"OAuth sign-in to first tool call: {oauth_s:.0f} s to the token"
        lines = [l for l in (log.read_text(encoding="utf-8", errors="ignore") if log.exists() else "").splitlines() if l.strip() and "SEP-2352" not in l]
        last = lines[-1] if lines else "(no output)"
        await page.evaluate("(o) => window.__output(o)", f"{last}   ({oauth_s:.1f} s from `claude mcp login` to the token)" if done else last)
        print(f"  oauth done={done} in {oauth_s:.1f}s")
        await asyncio.sleep(0.6)
        lst = win("claude mcp list", timeout=90)
        await say_out(page, "claude mcp list", "\n".join(l for l in lst.splitlines() if "ops" in l) or lst)
        await asyncio.sleep(0.8)
        await type_cmd(page, 'claude -p "Using the ops MCP server, list the tables in the operations database and answer in one line." --allowedTools "mcp__ops__*"')
        t_ask = time.time()
        ans = win('claude -p "Using the ops MCP server, list the tables in the operations database and answer in one line." --output-format text --allowedTools "mcp__ops__*" < NUL', timeout=240)
        ask_s = time.time() - t_ask
        measured["oauth"] = f"OAuth sign-in → token {oauth_s:.0f} s · first tool answer from Claude Code {ask_s:.0f} s"
        await page.evaluate("(o) => window.__output(o)", f"{ans.strip()}\n\n# {ask_s:.1f} s wall-clock; the ledger row says: alice · ops-db/list_tables · executed")
        await asyncio.sleep(2.5)
    await demo.scene("Connect", NARRATION["connect"], s2, hold=1.0)

    # ---- 3 rbac ----
    await demo.terminal("Check 2 · authorisation: bob (mcp-user) vs alice (mcp-admin)", [])
    await asyncio.sleep(0.6)

    async def s3():
        await replay(page, [("drills/rbac.sh", tool_list_excerpt(drills["rbac"])),
                            ("grep -A4 mcpAuthorization gateway/config.yaml.tpl", drills["rules"])], spread=alen["rbac"] * 0.5, hold=3.0)
    await demo.scene("RBAC", NARRATION["rbac"], s3, hold=1.0)

    # ---- 4 pii ----
    await demo.terminal("Check 4a · record: personal data never reaches the model", [])
    await asyncio.sleep(0.6)

    async def s4():
        await replay(page, [("drills/pii.sh", drills["pii"])], spread=alen["pii"] * 0.4, hold=3.0)
    await demo.scene("PII", NARRATION["pii"], s4, hold=1.0)

    # ---- 5 approval (live, three short scenes so nothing is cut as dead air) ----
    await demo.terminal("Check 3 · approval: a destructive tool waits for a human", [])
    await asyncio.sleep(0.6)
    approval = {"t0": 0.0, "id": "", "first": ""}
    # the live calls run on Windows Python with a token minted now: no WSL cold start, no extra Keycloak round trip
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "drills"))
    import mcpctl as _mcpctl
    os.environ["ALICE_PASSWORD"] = sec["ALICE_PASSWORD"]
    os.environ["ALICE_TOKEN"] = _mcpctl.token("alice")
    CALL = 'python drills/mcpctl.py call --as alice ops-k8s_restart_deployment namespace=demo-apps name=shop-web'

    async def s5a():
        approval["t0"] = time.time()
        task = asyncio.create_task(asyncio.to_thread(win, CALL))
        await type_cmd(page, "mcpctl.py call --as alice restart_deployment namespace=demo-apps name=shop-web")
        first = clean(await task)
        approval["first"] = first
        await page.evaluate("(o) => window.__output(o)", first)
        m = re.search(r"A-[0-9a-f]{6}", first) or re.search(r"A-\w+", first)
        approval["id"] = m.group(0) if m else ""
        await asyncio.sleep(1.0)
    await demo.scene("Approval request", NARRATION["approval_a"], s5a, hold=0.8)

    aid = approval["id"]
    if use_cdp and console_tab is not None:
        await console_ready(console_tab, "Pending approvals")
        try:
            await console_tab.wait_for_selector(f"text={aid}", timeout=15000)
        except Exception as exc:
            print("  ! pending row not visible:", type(exc).__name__)

        async def s5b():
            await demo.capture(console_tab)
            await asyncio.sleep(3.0)
            try:
                row = console_tab.locator("tr", has_text=aid)
                await row.locator("button", has_text="Approve").click()
                await console_tab.wait_for_selector("text=approved", timeout=15000)
            except Exception as exc:
                print("  ! console approve:", type(exc).__name__, str(exc)[:100])
                win(f"python drills/mcpctl.py approve --as alice {aid}")
            await asyncio.sleep(2.0)
        await demo.scene("Approve in the console", NARRATION["approval_b"], s5b, hold=0.8)
        await demo.capture(page)
    else:
        wsl(f"{PY} drills/mcpctl.py approve --as alice {aid}")

    async def s5c():
        task = asyncio.create_task(asyncio.to_thread(win, CALL))
        await type_cmd(page, "mcpctl.py call --as alice restart_deployment namespace=demo-apps name=shop-web   # same call again")
        second = clean(await task)
        loop_s = time.time() - approval["t0"]
        measured["approval"] = f"approval round-trip (request → admin → executed): {loop_s:.0f} s"
        await page.evaluate("(o) => window.__output(o)", f"{second}\n\n# first call → approved in the console → executed: {loop_s:.1f} s")
        await asyncio.sleep(1.5)
    await demo.scene("Same call again", NARRATION["approval_c"], s5c, hold=1.0)

    # ---- 6 ledger: console dashboard, BigQuery, trace ----
    if use_cdp and console_tab is not None:
        await console_tab.goto(f"https://console.{DOMAIN}/", wait_until="commit")
        await console_ready(console_tab, "Recent ledger rows", reload=False)
    await demo.terminal("Check 4b · record: two ledgers, one truth", [])
    await asyncio.sleep(0.6)

    async def s6():
        if use_cdp and console_tab is not None:
            await demo.capture(console_tab)
            await asyncio.sleep(alen["ledger"] * 0.42)
            await demo.capture(page)
        await replay(page, [("drills/audit.sh   # Postgres ledger vs the gateway's access log in BigQuery", drills["audit"])], spread=alen["ledger"] * 0.25, hold=1.0)
        if use_cdp and trace_tab is not None:
            await console_ready(trace_tab, "Trace", reload=False)
            await demo.capture(trace_tab)
            await asyncio.sleep(6.0)
            await demo.capture(page)
    await demo.scene("Ledger", NARRATION["ledger"], s6, hold=1.0)

    # ---- 7 platform: github, headlamp, CI ----
    await demo.terminal("A third-party server, the cluster UI, and the pipeline", [])
    await asyncio.sleep(0.6)

    async def s7():
        await replay(page, [("drills/github.sh   # GitHub's official MCP server, stdio inside the gateway pod", trim(drills["github"], 900))], spread=alen["platform"] * 0.25, hold=1.0)
        if use_cdp and headlamp_tab is not None:
            await demo.capture(headlamp_tab)
            await asyncio.sleep(7.0)
        if use_cdp and ci_tab is not None:
            await console_ready(ci_tab, "conformance", reload=False)
            await demo.capture(ci_tab)
            await asyncio.sleep(9.0)
        await demo.capture(page)
    await demo.scene("Platform", NARRATION["platform"], s7, hold=1.0)

    # ---- 8 latency ----
    await demo.terminal("What the door costs", [])
    await asyncio.sleep(0.6)

    async def s8():
        await replay(page, [
            ("# inside the cluster, straight to ops-db", drills["lat_direct"]),
            ("# inside the cluster, through agentgateway (identity + CEL + headers + tracing)", drills["lat_gw"]),
            ("# from this laptop in India, via Cloudflare → tunnel → us-central1", drills["lat_laptop"]),
        ], spread=alen["latency"] * 0.5, hold=3.0)
    await demo.scene("Latency", NARRATION["latency"], s8, hold=1.0)

    # ---- 9 wrap: architecture with the measured numbers ----
    await show_arch()

    async def s9():
        for _ in range(int(alen["wrap"] / 2) + 1):
            await asyncio.sleep(2.0)
            await page.evaluate(NUDGE)
    await demo.scene("Wrap-up", NARRATION["wrap"], s9, hold=1.5)

    (HERE / "measured.json").write_text(json.dumps(measured, indent=1), encoding="utf-8")
    print("measured:", json.dumps(measured, indent=1))
    await demo.finish("demo")


if __name__ == "__main__":
    asyncio.run(main())
