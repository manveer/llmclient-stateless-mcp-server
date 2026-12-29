"""Two-worker MRTR fixture. All project and identity data is synthetic.

The bearer verifier and HTTP Basic browser login are loopback test fixtures,
not production OAuth implementations. Use established identity libraries in a
real deployment. HMAC authenticates continuation data, not human approval.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

from mcp import types
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

VERSION = "2026-07-28"
BASE = os.environ.get("ELICITATION_BASE", "http://127.0.0.1:18100")
DB = Path(os.environ["ELICITATION_DB"])
KEY = bytes.fromhex(os.environ["MCP_STATE_KEY"])
TTL = int(os.environ.get("ELICITATION_TTL", "120"))
WORKER = os.environ.get("INSTANCE_ID", "local")
MCP_TOKENS = {os.environ["MCP_ALICE_TOKEN"]: "alice", os.environ["MCP_BOB_TOKEN"]: "bob"}
BROWSER_PASSWORDS = {"alice": os.environ["BROWSER_ALICE_PASSWORD"], "bob": os.environ["BROWSER_BOB_PASSWORD"]}
PROVIDER_PASSWORDS = {"alice": os.environ["PROVIDER_ALICE_PASSWORD"], "bob": os.environ["PROVIDER_BOB_PASSWORD"]}
CALLBACK = BASE + "/callback"
PROJECTS = [("atlas-web", "Atlas web"), ("atlas-mobile", "Atlas mobile"), ("atlas-api", "Atlas API")]
ERROR = "Invalid, expired or mismatched requestState; start archive_project again."


@contextmanager
def database():
    connection = sqlite3.connect(DB, timeout=15)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def initialize():
    with database() as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, archived INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS permissions(subject TEXT, project_id TEXT, can_archive INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(subject, project_id));
        CREATE TABLE IF NOT EXISTS continuations(nonce TEXT PRIMARY KEY, subject TEXT NOT NULL, status TEXT NOT NULL, outcome TEXT);
        CREATE TABLE IF NOT EXISTS archive_events(project_id TEXT NOT NULL, flow TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS connections(flow TEXT PRIMARY KEY, subject TEXT NOT NULL, expires INTEGER NOT NULL, completed INTEGER NOT NULL DEFAULT 0, provider_subject TEXT);
        CREATE TABLE IF NOT EXISTS oauth_states(state_hash TEXT PRIMARY KEY, flow TEXT NOT NULL, subject TEXT NOT NULL, verifier TEXT NOT NULL, expires INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS provider_codes(code_hash TEXT PRIMARY KEY, subject TEXT NOT NULL, challenge TEXT NOT NULL, redirect_uri TEXT NOT NULL, expires INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0);
        """)
        for project_id, name in PROJECTS:
            db.execute("INSERT OR IGNORE INTO projects(id,name) VALUES (?,?)", (project_id, name))
            db.execute("INSERT OR IGNORE INTO permissions VALUES ('alice',?,1)", (project_id,))
        db.commit()


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def encode(payload: dict) -> str:
    body = b64(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    return body + "." + b64(hmac.digest(KEY, body.encode(), "sha256"))


def decode(token: str, subject: str, method: str, name: str, arguments: dict) -> dict:
    try:
        if not isinstance(token, str) or len(token) > 8192:
            raise ValueError
        body, signature = token.split(".")
        expected = b64(hmac.digest(KEY, body.encode(), "sha256"))
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if (payload["subject"] != subject or payload["method"] != method or payload["tool"] != name
                or payload["args"] != digest(arguments) or payload["exp"] <= int(time.time())
                or payload["iat"] > int(time.time()) + 5 or payload["exp"] - payload["iat"] > TTL):
            raise ValueError
        return payload
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise ValueError(ERROR) from None


def new_state(subject: str, name: str, args: dict, stage: str, prior: dict | None = None, connection=None, **data) -> dict:
    now = int(time.time())
    payload = {"v": 1, "subject": subject, "method": "tools/call", "tool": name, "args": digest(args),
               "iat": prior["iat"] if prior else now, "exp": prior["exp"] if prior else now + TTL,
               "flow": prior["flow"] if prior else secrets.token_urlsafe(18), "stage": stage,
               "nonce": secrets.token_urlsafe(18), **data}
    if connection is not None:
        connection.execute("INSERT INTO continuations VALUES (?,?,'pending',NULL)", (payload["nonce"], subject))
    else:
        with database() as db:
            db.execute("INSERT INTO continuations VALUES (?,?,'pending',NULL)", (payload["nonce"], subject))
            db.commit()
    return payload


def complete(value: dict, error: bool = False):
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(value))], structuredContent=value, isError=error)


def fail(message: str):
    return complete({"error": message}, True)


def form_supported(ctx) -> bool:
    caps = (ctx.meta or {}).get("io.modelcontextprotocol/clientCapabilities", {})
    elicitation = caps.get("elicitation")
    return isinstance(elicitation, dict) and (not elicitation or isinstance(elicitation.get("form"), dict))


def url_supported(ctx) -> bool:
    caps = (ctx.meta or {}).get("io.modelcontextprotocol/clientCapabilities", {})
    elicitation = caps.get("elicitation")
    return isinstance(elicitation, dict) and isinstance(elicitation.get("url"), dict)


def ask(payload: dict, message: str, schema: dict):
    return types.InputRequiredResult(requestState=encode(payload), inputRequests={payload["stage"]: types.ElicitRequest(
        params=types.ElicitRequestFormParams(mode="form", message=message, requestedSchema=schema))})


def prompt(payload: dict):
    if payload["stage"] == "choose_project":
        return ask(payload, "Three projects match Atlas. Which should be archived?", {"type": "object", "properties": {
            "project_id": {"type": "string", "oneOf": [{"const": x["id"], "title": x["name"]} for x in payload["matches"]]}}, "required": ["project_id"], "additionalProperties": False})
    return ask(payload, f"Archive {payload['project_name']} ({payload['project_id']}) at version {payload['version']}? This removes it from the active project list.", {
        "type": "object", "properties": {"confirm": {"type": "boolean", "title": "Archive this project"}},
        "required": ["confirm"], "additionalProperties": False})


def outcome_result(outcome: dict, duplicate=False):
    if "next_payload" in outcome:
        return prompt(outcome["next_payload"])
    return complete({**outcome, **({"duplicate": True} if duplicate else {})})


def consume_without_write(payload: dict, outcome: dict):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM continuations WHERE nonce=? AND subject=?", (payload["nonce"], payload["subject"])).fetchone()
        if row is None:
            raise ValueError(ERROR)
        if row["status"] == "consumed":
            return json.loads(row["outcome"]), False
        db.execute("UPDATE continuations SET status='consumed',outcome=? WHERE nonce=? AND status='pending'", (json.dumps(outcome), payload["nonce"]))
        db.commit()
        return outcome, True


def subject() -> str:
    token = get_access_token()
    if token is None or token.subject is None:
        raise ValueError("Authenticated subject required.")
    return token.subject


def project(db, project_id, principal):
    return db.execute("SELECT p.* FROM projects p JOIN permissions a ON p.id=a.project_id WHERE p.id=? AND a.subject=? AND a.can_archive=1", (project_id, principal)).fetchone()


def archive(principal: str, args: dict, params, can_form: bool):
    if set(args) - {"query", "project_id", "confirm"} or not isinstance(args.get("query"), str) or not args["query"].strip():
        return fail("Pass query as a nonempty string; optional project_id is a string and confirm is a boolean.")
    if "project_id" in args and not isinstance(args["project_id"], str) or "confirm" in args and type(args["confirm"]) is not bool:
        return fail("project_id must be a string and confirm must be a boolean.")
    explicit = not can_form
    if not params.request_state:
        with database() as db:
            rows = db.execute("SELECT p.* FROM projects p JOIN permissions a ON p.id=a.project_id WHERE a.subject=? AND a.can_archive=1 AND p.archived=0 AND lower(p.name) LIKE ? ORDER BY p.id", (principal, "%" + args["query"].lower() + "%")).fetchall()
        if not rows:
            return fail("No matching project available for this user.")
        matches = [{"id": r["id"], "name": r["name"], "version": r["version"]} for r in rows]
        if explicit:
            chosen = next((r for r in matches if r["id"] == args.get("project_id")), None)
            if not chosen or "confirm" not in args:
                return fail("This client cannot show a form. Pass project_id from " + ", ".join(r["id"] for r in matches) + " and pass confirm=true to request a preview. Then retry unchanged arguments with the returned requestState; the first request never archives.")
            payload = new_state(principal, "archive_project", args, "confirm_archive", project_id=chosen["id"], project_name=chosen["name"], version=chosen["version"], explicit=True)
            return complete({"status": "confirmation_required", "preview": f"Archive {chosen['name']} at version {chosen['version']}",
                             "instruction": "Retry the same arguments with requestState. Pass confirm=true in the initial preview request and retry to express intent; this is not proof of human review.", "requestState": encode(payload)})
        return prompt(new_state(principal, "archive_project", args, "choose_project", matches=matches))
    payload = decode(params.request_state, principal, "tools/call", "archive_project", args)
    if payload["stage"] not in {"choose_project", "confirm_archive"}:
        return fail(ERROR)
    if explicit and not payload.get("explicit"):
        return fail("This retry requires form capability. Restart with explicit project_id and confirm arguments to request a preview.")
    with database() as db:
        prior = db.execute("SELECT * FROM continuations WHERE nonce=? AND subject=?", (payload["nonce"], principal)).fetchone()
    if prior is None:
        return fail(ERROR)
    if prior["status"] == "consumed":
        return outcome_result(json.loads(prior["outcome"]), duplicate=True)
    responses = params.input_responses or {}
    if payload.get("explicit"):
        action, content = "accept", {"confirm": args.get("confirm")}
    else:
        response = responses.get(payload["stage"])
        if response is None:
            return prompt(payload)
        if not isinstance(response, types.ElicitResult):
            return fail("Expected an elicitation answer; no project changed.")
        action, content = response.action, response.content
    if action in {"decline", "cancel"}:
        outcome = {"status": action, "archived": False}
        stored, _ = consume_without_write(payload, outcome)
        return outcome_result(stored)
    if content is None or content == {}:
        return prompt(payload) if not payload.get("explicit") else fail("Pass confirm=true or confirm=false in the initial preview arguments, then retry unchanged.")
    if not isinstance(content, dict):
        return fail("Accepted answer must contain the requested fields; no project changed.")
    if payload["stage"] == "choose_project":
        if set(content) != {"project_id"} or content["project_id"] not in [r["id"] for r in payload["matches"]]:
            return fail("Choose one of the offered project_id values; no project changed.")
        with database() as db:
            row = project(db, content["project_id"], principal)
            if row is None or row["archived"]:
                return fail("Project is unavailable or authorization changed; request a fresh preview.")
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM continuations WHERE nonce=? AND subject=?", (payload["nonce"], principal)).fetchone()
            if prior is None:
                return fail(ERROR)
            if prior["status"] == "consumed":
                return outcome_result(json.loads(prior["outcome"]), duplicate=True)
            next_payload = new_state(principal, "archive_project", args, "confirm_archive", payload, connection=db,
                                     project_id=row["id"], project_name=row["name"], version=row["version"])
            db.execute("UPDATE continuations SET status='consumed',outcome=? WHERE nonce=?", (json.dumps({"next_payload": next_payload}), payload["nonce"]))
            db.commit()
        return prompt(next_payload)
    if set(content) != {"confirm"} or type(content["confirm"]) is not bool:
        return fail("Pass confirm as a boolean; no project changed.")
    if not content["confirm"]:
        stored, _ = consume_without_write(payload, {"status": "not_confirmed", "archived": False})
        return outcome_result(stored)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        continuation = db.execute("SELECT * FROM continuations WHERE nonce=? AND subject=?", (payload["nonce"], principal)).fetchone()
        if continuation is None:
            return fail(ERROR)
        if continuation["status"] == "consumed":
            outcome = json.loads(continuation["outcome"])
            db.commit()
            return complete({**outcome, "duplicate": True})
        if payload["exp"] <= int(time.time()):
            return fail(ERROR)
        row = project(db, payload["project_id"], principal)
        if row is None or row["archived"] or row["version"] != payload["version"]:
            return fail("Project changed or authorization changed; request a fresh preview.")
        db.execute("UPDATE projects SET archived=1,version=version+1 WHERE id=? AND version=?", (row["id"], row["version"]))
        db.execute("INSERT INTO archive_events VALUES (?,?)", (row["id"], payload["flow"]))
        outcome = {"status": "archived", "project_id": row["id"], "archived": True}
        db.execute("UPDATE continuations SET status='consumed',outcome=? WHERE nonce=?", (json.dumps(outcome), payload["nonce"]))
        db.commit()
    return complete(outcome)


def connect(principal: str, args: dict, params, can_url: bool):
    if args:
        return fail("connect_account accepts no arguments.")
    if not can_url:
        return fail("This client did not declare URL elicitation. Open the account settings in a trusted browser and connect the account there; no connection created.")
    if params.request_state:
        payload = decode(params.request_state, principal, "tools/call", "connect_account", args)
        if payload["stage"] != "connect_account":
            return fail(ERROR)
        response = (params.input_responses or {}).get("connect_account")
        if response is not None and not isinstance(response, types.ElicitResult):
            return fail("Expected a URL elicitation answer.")
        if response is not None and response.action in {"decline", "cancel"}:
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute("SELECT * FROM connections WHERE flow=? AND subject=?", (payload["flow"], principal)).fetchone()
                if current and current["completed"] == 1:
                    return complete({"status": "connected", "provider_subject": current["provider_subject"]})
                db.execute("UPDATE connections SET completed=-1 WHERE flow=? AND subject=? AND completed=0", (payload["flow"], principal))
                db.commit()
            return complete({"status": response.action, "connected": False})
        with database() as db:
            row = db.execute("SELECT * FROM connections WHERE flow=? AND subject=? AND expires>?", (payload["flow"], principal, int(time.time()))).fetchone()
        if row and row["completed"] == -1:
            return complete({"status": "cancelled", "connected": False})
        if row and row["completed"] == 1:
            return complete({"status": "connected", "provider_subject": row["provider_subject"]})
        # accept is only permission to open the link; provider completion is checked in storage.
    else:
        payload = new_state(principal, "connect_account", args, "connect_account")
        with database() as db:
            db.execute("INSERT INTO connections(flow,subject,expires) VALUES (?,?,?)", (payload["flow"], principal, payload["exp"]))
            db.commit()
    url = BASE + "/connect?" + urlencode({"flow": payload["flow"]})
    return types.InputRequiredResult(requestState=encode(payload), inputRequests={"connect_account": types.ElicitRequest(
        params=types.ElicitRequestURLParams(mode="url", message="Connect the local fixture account in the browser. Opening this link does not finish sign-in.", url=url))})


class DemoVerifier(TokenVerifier):
    async def verify_token(self, token):
        for candidate, principal in MCP_TOKENS.items():
            if secrets.compare_digest(candidate, token):
                return AccessToken(token=token, client_id="local-fixture", subject=principal, scopes=["projects:archive"], resource=BASE + "/mcp")
        return None


TOOLS = [types.Tool(name="archive_project", description="Preview and archive one authorized fixture project after selection and confirmation.", inputSchema={
    "type": "object", "properties": {"query": {"type": "string"}, "project_id": {"type": "string"}, "confirm": {"type": "boolean"}}, "required": ["query"], "additionalProperties": False}),
    types.Tool(name="connect_account", description="Connect a local fixture provider account through URL elicitation.", inputSchema={"type": "object", "properties": {}, "additionalProperties": False})]


async def list_tools(ctx, params):
    return types.ListToolsResult(tools=TOOLS)


async def call_tool(ctx, params):
    try:
        if ctx.protocol_version != VERSION:
            return fail("Interactive fixture requires 2026-07-28 MRTR. Use the original guide's legacy configuration for 2025 server-initiated elicitation.")
        principal = subject()
        if params.name == "archive_project":
            return archive(principal, params.arguments or {}, params, form_supported(ctx))
        if params.name == "connect_account":
            return connect(principal, params.arguments or {}, params, url_supported(ctx))
        return fail("Unknown tool.")
    except ValueError as exc:
        return fail(str(exc))


def basic_identity(request, passwords):
    try:
        scheme, encoded = request.headers.get("authorization", "").split(" ", 1)
        if scheme.lower() != "basic":
            return None
        user, password = base64.b64decode(encoded, validate=True).decode().split(":", 1)
        if user in passwords and secrets.compare_digest(passwords[user], password):
            return user
    except (ValueError, UnicodeError):
        pass
    return None


def browser_required(realm):
    return JSONResponse({"error": "Independent browser sign-in required."}, status_code=401, headers={"WWW-Authenticate": f'Basic realm="{realm}"'})


async def connect_browser(request):
    principal = basic_identity(request, BROWSER_PASSWORDS)
    if principal is None:
        return browser_required("MCP fixture application")
    with database() as db:
        connection = db.execute("SELECT * FROM connections WHERE flow=? AND subject=? AND completed=0 AND expires>?", (request.query_params.get("flow", ""), principal, int(time.time()))).fetchone()
    if connection is None:
        return JSONResponse({"error": "Connection request not valid for this signed-in user."}, status_code=403)
    payload = {"flow": connection["flow"], "exp": connection["expires"]}
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with database() as db:
        row = db.execute("SELECT * FROM connections WHERE flow=? AND subject=? AND completed=0 AND expires>?", (payload["flow"], principal, int(time.time()))).fetchone()
        if row is None:
            return JSONResponse({"error": "Connection request unavailable."}, status_code=403)
        db.execute("INSERT INTO oauth_states VALUES (?,?,?,?,?,0)", (digest(state), payload["flow"], principal, verifier, payload["exp"]))
        db.commit()
    return RedirectResponse(BASE + "/fixture-provider/authorize?" + urlencode({"client_id": "fixture-client", "redirect_uri": CALLBACK,
        "state": state, "code_challenge": b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256", "response_type": "code"}), status_code=302)


async def provider_authorize(request):
    principal = basic_identity(request, PROVIDER_PASSWORDS)
    if principal is None:
        return browser_required("Local fixture provider")
    query = request.query_params
    if query.get("client_id") != "fixture-client" or query.get("redirect_uri") != CALLBACK or query.get("code_challenge_method") != "S256" or not query.get("code_challenge") or query.get("response_type") != "code":
        return JSONResponse({"error": "Invalid authorization request."}, status_code=400)
    code = secrets.token_urlsafe(32)
    with database() as db:
        db.execute("INSERT INTO provider_codes VALUES (?,?,?,?,?,0)", (digest(code), principal, query["code_challenge"], CALLBACK, int(time.time()) + TTL))
        db.commit()
    return RedirectResponse(CALLBACK + "?" + urlencode({"code": code, "state": query.get("state", "")}), status_code=302)


def exchange_code(db, code, verifier):
    row = db.execute("SELECT * FROM provider_codes WHERE code_hash=? AND used=0 AND expires>? AND redirect_uri=?", (digest(code), int(time.time()), CALLBACK)).fetchone()
    if row is None or not hmac.compare_digest(row["challenge"], b64(hashlib.sha256(verifier.encode()).digest())):
        raise ValueError("Provider code verification failed.")
    db.execute("UPDATE provider_codes SET used=1 WHERE code_hash=?", (digest(code),))
    return row["subject"]


async def callback(request):
    principal = basic_identity(request, BROWSER_PASSWORDS)
    if principal is None:
        return browser_required("MCP fixture application")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        oauth = db.execute("SELECT * FROM oauth_states WHERE state_hash=? AND used=0 AND expires>? AND subject=?", (digest(request.query_params.get("state", "")), int(time.time()), principal)).fetchone()
        if oauth is None:
            return JSONResponse({"error": "Callback not valid for this signed-in user."}, status_code=403)
        try:
            # Local fixture executes the provider's code verification in the same database transaction.
            # A real provider requires an HTTPS token endpoint and established OAuth client library.
            provider_subject = exchange_code(db, request.query_params.get("code", ""), oauth["verifier"])
        except ValueError:
            return JSONResponse({"error": "Authorization code invalid or already used."}, status_code=403)
        if provider_subject != principal:
            return JSONResponse({"error": "Fixture provider identity did not match the application user."}, status_code=403)
        updated = db.execute("UPDATE connections SET completed=1,provider_subject=? WHERE flow=? AND subject=? AND completed=0 AND expires>?", (provider_subject, oauth["flow"], principal, int(time.time())))
        if updated.rowcount != 1:
            return JSONResponse({"error": "Connection request unavailable."}, status_code=403)
        db.execute("UPDATE oauth_states SET used=1 WHERE state_hash=?", (digest(request.query_params["state"]),))
        db.commit()
    return JSONResponse({"status": "connected", "subject": principal})


async def health(request):
    return JSONResponse({"status": "ok", "instance": WORKER})


initialize()
server = Server("Project archive MRTR fixture", version="1.0.0", on_list_tools=list_tools, on_call_tool=call_tool)
http_app = server.streamable_http_app(stateless_http=True, json_response=True, token_verifier=DemoVerifier(),
    auth=AuthSettings(issuer_url=AnyHttpUrl(BASE), resource_server_url=AnyHttpUrl(BASE + "/mcp"), required_scopes=["projects:archive"], validate_token_resource=True),
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["127.0.0.1:*", "localhost:*"], allowed_origins=["http://127.0.0.1:*", "http://localhost:*"]),
    custom_starlette_routes=[Route("/healthz", health), Route("/connect", connect_browser), Route("/fixture-provider/authorize", provider_authorize), Route("/callback", callback)])


class WorkerHeader:
    def __init__(self, app): self.app = app
    async def __call__(self, scope, receive, send):
        async def send_with_header(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"x-instance-id", WORKER.encode()))
            await send(message)
        await self.app(scope, receive, send_with_header)


app = WorkerHeader(http_app)
