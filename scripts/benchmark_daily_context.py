"""Measure excerpt tokens against full reads for three EDITH-X questions."""

import asyncio
from pathlib import Path
import re
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import tiktoken


WORKSPACE = Path(__file__).resolve().parents[1]
CASES = [
    ("Learning state", "restore_learning_state restore saved skills", "apprentice", "def _restore_learning_state"),
    ("Budget downshift", "evaluate_budget budget soft cap downshift", "edith_x/modules/gateway", "def evaluate_budget"),
    ("Cache key", "_hash_query cache user private", "edith_x/modules/optimization", "def _hash_query"),
]


async def main() -> None:
    encoding = tiktoken.get_encoding("o200k_base")
    parameters = StdioServerParameters(command=sys.executable, args=[
        str(WORKSPACE / "edith_x/interfaces/mcp/daily_context.py"),
        "--root", str(WORKSPACE), "serve",
    ])
    async with stdio_client(parameters) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        tools = await session.list_tools()
        assert [tool.name for tool in tools.tools] == ["find_context"]
        for label, query, scope, expected in CASES:
            result = await session.call_tool("find_context", {
                "query": query, "scope": scope, "max_chars": 2800,
            })
            assert not result.isError, result
            assert len(result.content) == 1 and result.structuredContent is None
            excerpt = result.content[0].text
            assert expected in excerpt, f"{label}: missing {expected}"
            files = [line for line in excerpt.splitlines() if re.fullmatch(r"[\w./-]+\.py", line)]
            original = "\n".join((WORKSPACE / path).read_text(encoding="utf-8") for path in files)
            before = len(encoding.encode_ordinary(original))
            after = len(encoding.encode_ordinary(excerpt))
            print(f"{label}: {before:,} -> {after:,} tokens ({1 - after / before:.1%} reduction)")
        denied = await session.call_tool("find_context", {"query": "rules", "workspace": ".."})
        assert denied.isError, "Workspace boundary did not hold"


if __name__ == "__main__":
    asyncio.run(main())
