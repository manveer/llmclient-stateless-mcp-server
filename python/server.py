"""HTTP example with demo bearer auth, shared retry keys and explicit stored state.

The static verifier is for a private development test, not an OAuth login flow.
Use a real issuer and verifier before exposing the server to other users.
"""

import json
import os
import secrets
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AnyHttpUrl, BaseModel
from starlette.responses import JSONResponse

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import (
    AcceptedElicitation,
    Elicit,
    ElicitationResult,
    RequestStateSecurity,
    Resolve,
)
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from first_tool import lookup_service

RESOURCE = os.environ.get("PUBLIC_MCP_URL", "http://127.0.0.1:8000/mcp")
TOKEN = os.environ["MCP_DEMO_TOKEN"]
STATE_KEY = bytes.fromhex(os.environ["MCP_STATE_KEY"])
DB_PATH = Path(os.environ.get("CHECK_DB", "/tmp/service-checks.sqlite3"))
INSTANCE_ID = os.environ.get("INSTANCE_ID", "local")


class DemoTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        # An environment-provided token makes this repeatable without committing credentials.
        if secrets.compare_digest(token, TOKEN):
            return AccessToken(
                token=token, client_id="demo-client", subject="demo-user",
                scopes=["service:read"], resource=RESOURCE,
            )
        other = os.environ.get("MCP_DEMO_OTHER_TOKEN")
        if other and secrets.compare_digest(token, other):
            return AccessToken(
                token=token, client_id="demo-client", subject="other-user",
                scopes=["service:read"], resource=RESOURCE,
            )
        return None


mcp = MCPServer(
    "Service checks", version="1.0.0",
    token_verifier=DemoTokenVerifier(),
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(os.environ.get("OAUTH_ISSUER", "https://auth.example.com")),
        resource_server_url=AnyHttpUrl(RESOURCE),
        required_scopes=["service:read"],
        validate_token_resource=True,
    ),
    request_state_security=RequestStateSecurity(keys=[STATE_KEY]),
)
mcp.tool()(lookup_service)


class EnvironmentChoice(BaseModel):
    environment: Literal["staging", "production"]


async def ask_environment() -> Elicit[EnvironmentChoice]:
    return Elicit("Which environment should be checked?", EnvironmentChoice)


@mcp.tool()
async def lookup_with_input(
    service: str,
    choice: Annotated[ElicitationResult[EnvironmentChoice], Resolve(ask_environment)],
) -> dict[str, str]:
    """Read service status after the user chooses staging or production."""
    if not isinstance(choice, AcceptedElicitation):
        raise ToolError("No environment selected; no check was performed.")
    return lookup_service(service, choice.data.environment)


def owner() -> str:
    token = get_access_token()
    if token is None or token.subject is None:
        raise ToolError("Authenticated user identity required.")
    return token.subject


@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(DB_PATH)
    try:
        with connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS checks "
                "(check_id TEXT PRIMARY KEY, owner TEXT NOT NULL, payload TEXT NOT NULL)"
            )
            yield connection
    finally:
        connection.close()


@mcp.tool()
def save_check(
    service: str, environment: Literal["staging", "production"] = "production"
) -> dict[str, str]:
    """Save a service-status snapshot and return its explicit handle."""
    principal = owner()
    payload = lookup_service(service, environment)
    check_id = str(uuid.uuid4())
    with database() as connection:
        connection.execute("INSERT INTO checks VALUES (?, ?, ?)", (check_id, principal, json.dumps(payload)))
    return {"check_id": check_id}


@mcp.tool()
def get_check(check_id: str) -> dict[str, str]:
    """Read a saved snapshot owned by the authenticated user."""
    principal = owner()
    with database() as connection:
        row = connection.execute(
            "SELECT payload FROM checks WHERE check_id = ? AND owner = ?", (check_id, principal)
        ).fetchone()
    if row is None:
        raise ToolError("Check not found for this user.")
    return json.loads(row[0])


# Python v2 selects the July handler from MCP-Protocol-Version automatically.
# stateless_http=True only makes the legacy (2025) leg sessionless as well.
http_app = mcp.streamable_http_app(
    stateless_http=os.environ.get("LEGACY_STATELESS", "1") == "1",
    json_response=os.environ.get("JSON_RESPONSE", "1") == "1",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=os.environ.get("ALLOWED_HOSTS", "127.0.0.1:*,localhost:*").split(","),
        allowed_origins=os.environ.get("ALLOWED_ORIGINS", "http://127.0.0.1:*,http://localhost:*").split(","),
    ),
)


async def health(request):
    return JSONResponse({"status": "ok", "instance": INSTANCE_ID})


http_app.add_route("/healthz", health, methods=["GET"])


class InstanceHeader:
    """Expose which worker answered, while preserving ASGI streaming and lifespan."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def with_header(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"x-instance-id", INSTANCE_ID.encode()))
            await send(message)

        await self.app(scope, receive, with_header)


app = InstanceHeader(http_app)
