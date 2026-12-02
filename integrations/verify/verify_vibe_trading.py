"""Mount ftk-mcp-lite in Vibe-Trading exactly as its agent does, without an LLM key, and call one free tool.

Run with the Python of a Vibe-Trading install (pip install vibe-trading-ai, or an editable checkout):

    VIBE_TRADING_HOME=$(mktemp -d) /path/to/vibe-venv/bin/python verify/verify_vibe_trading.py

Steps (all Vibe-Trading's own code): write $VIBE_TRADING_HOME/agent.json from vibe-trading/agent.json (the directory
placeholder replaced by this checkout), load it with src.config.loader.load_agent_config (the loader every CLI command
uses), build the tool wrappers with src.tools.mcp.build_mcp_tool_wrappers (what src.tools.build_registry does for each
configured server), list the tool names the agent would see and execute mcp_ftk_ftk_btc_edge once (free tier).
Never pays: no wallet key and no API key are passed.
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def main() -> None:
    home = Path(os.environ.get("VIBE_TRADING_HOME") or sys.exit("set VIBE_TRADING_HOME to an empty scratch directory"))
    home.mkdir(parents=True, exist_ok=True)
    cfg = json.loads((HERE / "vibe-trading" / "agent.json").read_text())
    args = cfg["mcpServers"]["ftk"]["args"]
    args[args.index("/path/to/ftk-mcp-lite")] = str(HERE)
    (home / "agent.json").write_text(json.dumps(cfg, indent=2))
    shown = (home / "agent.json").read_text().replace(str(HERE), "/path/to/ftk-mcp-lite")  # no local paths in the transcript
    print(f"# $VIBE_TRADING_HOME/agent.json (this checkout's path shown as /path/to/ftk-mcp-lite)\n{shown}")

    from src.config.loader import load_agent_config
    from src.tools.mcp import build_mcp_tool_wrappers, resolve_mcp_server_tool_name_segments

    agent_config = load_agent_config()
    names = resolve_mcp_server_tool_name_segments(agent_config.mcp_servers.keys())
    tools = build_mcp_tool_wrappers("ftk", agent_config.mcp_servers["ftk"], local_server_name=names["ftk"])
    print("# tools registered for the Vibe-Trading agent:", ", ".join(t.name for t in tools))
    tool = {t.name: t for t in tools}["mcp_ftk_ftk_btc_edge"]
    out = json.loads(tool.execute())
    print(f"# mcp_ftk_ftk_btc_edge() -> wrapper status {out['status']}; tool result (rows cut to 2, long text cut):")
    print(compact(json.loads(out["content"][0]["text"])))


def compact(result: dict) -> str:
    """The tool's JSON with the row list cut to 2 rows and long prose cut, for a readable transcript."""
    body = result.get("rows")
    if isinstance(body, dict) and isinstance(body.get("rows"), list):
        body["rows"] = body["rows"][:2] + ([f"... {len(body['rows']) - 2} more"] if len(body["rows"]) > 2 else [])
        for k in ("method", "data_note"):
            if isinstance(body.get(k), str) and len(body[k]) > 120:
                body[k] = body[k][:120] + "..."
    elif isinstance(body, list):
        result["rows"] = body[:2] + ([f"... {len(body) - 2} more"] if len(body) > 2 else [])
    return json.dumps(result, indent=2)


if __name__ == "__main__":
    main()
