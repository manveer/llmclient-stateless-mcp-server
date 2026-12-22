"""List the first tool's schema and call it through a local stdio client."""

import asyncio
import json
from pathlib import Path
import sys

from mcp import Client, StdioServerParameters


async def main():
    server = Path(__file__).with_name("first_tool.py")
    async with Client(StdioServerParameters(command=sys.executable, args=[str(server)])) as client:
        tools = await client.list_tools()
        print(json.dumps(tools.tools[0].model_dump(by_alias=True, exclude_none=True), indent=2))
        result = await client.call_tool("lookup_service", {"service": "payments"})
        print(json.dumps(result.structured_content, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
