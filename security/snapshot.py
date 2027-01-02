"""List only the trusted guide fixture over stdio, without calling any tools."""
import asyncio
import json
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters


async def main():
    server = Path(__file__).resolve().parents[1] / "python" / "first_tool.py"
    params = StdioServerParameters(command=sys.executable, args=["-B", str(server)])
    async with Client(params) as client:
        page = await client.list_tools()
        if getattr(page, "next_cursor", None) is not None:
            raise ValueError("expected a single page from the one-tool fixture")
        tools = [tool.model_dump(by_alias=True, exclude_none=True) for tool in page.tools]
        if [tool["name"] for tool in tools] != ["lookup_service"]:
            raise ValueError("unexpected fixture tool list")
        print(json.dumps({"tools": tools}, indent=2, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
