"""A local MCP server. The fixtures do not call a production service."""

from typing import Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

mcp = MCPServer("Service checks", version="1.0.0")


@mcp.tool()
def lookup_service(
    service: str, environment: Literal["staging", "production"] = "production"
) -> dict[str, str]:
    """Read the fixture status and runbook for payments or search."""
    if service not in {"payments", "search"}:
        raise ToolError("Unknown service. Choose payments or search.")
    return {
        "service": service,
        "environment": environment,
        "status": "degraded" if (service, environment) == ("payments", "production") else "operational",
        "runbook_url": f"https://example.com/runbooks/{service}",
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
