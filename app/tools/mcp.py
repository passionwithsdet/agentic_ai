import os
import sys
from pathlib import Path

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from app.database import DATABASE_URL


def build_mcp_client(*, database_url: str | None = None) -> MultiServerMCPClient:
    project_root = str(Path(__file__).resolve().parents[2])
    child_env = {
        key: os.environ[key]
        for key in ("PATH", "PYTHONPATH", "VIRTUAL_ENV")
        if key in os.environ
    }
    child_env["DATABASE_URL"] = database_url or DATABASE_URL
    child_env["LOG_LEVEL"] = os.getenv("LOG_LEVEL", "INFO")
    return MultiServerMCPClient(
        {
            "commerce": {
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-m", "app.mcp_server"],
                "cwd": project_root,
                "env": child_env,
            }
        },
        tool_name_prefix=True,
    )


async def discover_mcp_tools(
    client: MultiServerMCPClient,
) -> list[BaseTool]:
    return await client.get_tools()
