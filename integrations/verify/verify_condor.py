"""Mount ftk-mcp-lite in a Condor checkout's .mcp.json and call one free tool, without an LLM key.

Run with the Python of a Condor install (uv sync in a Condor checkout):

    /path/to/condor/.venv/bin/python verify/verify_condor.py /path/to/condor

Steps: merge condor/mcp.json (the directory placeholder replaced by this checkout) into a COPY of the checkout's
.mcp.json (written to a scratch directory; the checkout is not modified), then start the "ftk" entry the way Condor's
pydantic-ai backend starts an MCP server (condor/acp/pydantic_ai_client.py, PydanticAIClient.start: the server config in
ACP form {"command", "args", "env": [{"name", "value"}]}, the parent env overlaid with the entry's env, then
pydantic_ai.mcp.MCPToolset(StdioTransport(..., keep_alive=False), init_timeout=30, include_instructions=True)).
ACP agents (Claude Code, Gemini CLI) that Condor runs in the checkout read the same .mcp.json themselves.
Lists the tools and calls ftk_funding_board once (free tier). Never pays: no wallet key and no API key are passed.
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def merged_mcp_json(condor_dir: Path) -> dict:
    base = json.loads((condor_dir / ".mcp.json").read_text())
    ours = json.loads((HERE / "condor" / "mcp.json").read_text())["mcpServers"]["ftk"]
    args = ours["args"]
    args[args.index("/path/to/ftk-mcp-lite")] = str(HERE)
    base["mcpServers"]["ftk"] = ours
    return base


async def run(entry: dict) -> None:
    from pydantic_ai.mcp import MCPToolset, StdioTransport

    # ACP form, as condor/runtime/toolsets.py builds it for its own servers
    srv_config = {"name": "ftk", "command": entry["command"], "args": entry["args"],
                  "env": [{"name": k, "value": v} for k, v in entry.get("env", {}).items()]}
    # from here on: the same steps as PydanticAIClient.start()
    args = [str(a) for a in srv_config.get("args", [])]
    env = {k: str(v) for k, v in os.environ.items()}
    for env_entry in srv_config.get("env", []):
        env[str(env_entry["name"])] = str(env_entry["value"])
    toolset = MCPToolset(StdioTransport(srv_config["command"], args, env=env, keep_alive=False), init_timeout=30,
                         include_instructions=True)
    async with toolset:
        tools = await toolset.list_tools()
        print("# tools Condor's agent would see from server 'ftk':", ", ".join(t.name for t in tools))
        res = await toolset.direct_call_tool("ftk_funding_board", {"limit": 3})
        print("# ftk_funding_board(limit=3) ->")
        print(json.dumps(res, indent=2) if not isinstance(res, str) else res)


def main() -> None:
    condor_dir = Path(sys.argv[1]).resolve()
    cfg = merged_mcp_json(condor_dir)
    out = Path(tempfile.mkdtemp(prefix="condor-mcp-")) / ".mcp.json"
    out.write_text(json.dumps(cfg, indent=2))
    shown = out.read_text().replace(str(HERE), "/path/to/ftk-mcp-lite")  # no local paths in the transcript
    print(f"# Condor's .mcp.json with the ftk entry merged in (a scratch copy; this checkout's path shown as /path/to/ftk-mcp-lite)\n{shown}")
    asyncio.run(run(cfg["mcpServers"]["ftk"]))


if __name__ == "__main__":
    main()
