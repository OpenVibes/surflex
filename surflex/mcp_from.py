"""FastMCP with tools that take an argument called `from`, a word Python keeps for itself.

The function names it `from_`; the agent sees and sends `from`.
"""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

From = Annotated[str, Field(description="Start: a date (2026-12-25), a date-time, or words such as today, yesterday, "
                                        "last 7 days, last 24 hours, this week, last month. Words alone give both ends.")]
To = Annotated[str, Field(description="End, included: the same forms. A date means that whole day.")]
By = Annotated[str, Field(description="Which time counts: created (default) or updated.")]
RANGE_SENTENCE = "To see what happened, call `changes` with a time range such as `yesterday` or `last 7 days`."


class Server(FastMCP):
    async def list_tools(self) -> list[Any]:
        tools = await super().list_tools()
        for t in tools:
            props = t.inputSchema.get("properties", {})
            if "from_" in props:
                t.inputSchema = t.inputSchema | {"properties": {
                    ("from" if k == "from_" else k): (v | {"title": "From"} if k == "from_" else v) for k, v in props.items()}}
        return tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        return await super().call_tool(name, {("from_" if k == "from" else k): v for k, v in (arguments or {}).items()})
