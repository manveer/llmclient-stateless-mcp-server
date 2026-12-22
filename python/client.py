"""An actual SDK client; the callback stands in for a host's user-facing form."""

import os
import sys

import anyio
import httpx2
from mcp import Client
from mcp.client import ClientRequestContext
from mcp.types import ElicitRequestParams, ElicitResult


class BearerAuth(httpx2.Auth):
    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {os.environ['MCP_DEMO_TOKEN']}"
        yield request


async def answer(context: ClientRequestContext, params: ElicitRequestParams) -> ElicitResult:
    # A real host displays params.message and params.requested_schema to the user.
    return ElicitResult(action="accept", content={"environment": "staging"})


async def main():
    mode = "legacy" if "--legacy" in sys.argv else "auto"
    async with Client(
        os.environ.get("MCP_URL", "http://127.0.0.1:8000/mcp"),
        auth=BearerAuth(), mode=mode, elicitation_callback=answer,
    ) as client:
        result = await client.call_tool("lookup_with_input", {"service": "payments"})
        print(client.protocol_version, result.structured_content)


if __name__ == "__main__":
    anyio.run(main)
