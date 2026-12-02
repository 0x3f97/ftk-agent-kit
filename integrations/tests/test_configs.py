"""The config snippets in vibe-trading/ and condor/ and the skill file are valid and point at this server."""
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TOOLS = {"ftk_btc_edge", "ftk_polymarket_pnl", "ftk_funding_board"}


def test_vibe_trading_snippet():
    ftk = json.loads((ROOT / "vibe-trading" / "agent.json").read_text())["mcpServers"]["ftk"]
    assert ftk["command"] == "uv" and ftk["args"][-1] == "ftk-mcp-lite" and "/path/to/ftk-mcp-lite" in ftk["args"]
    assert ftk["env"] == {"FTK_SRC": "vibe"} and set(ftk["enabledTools"]) == TOOLS
    assert "type" not in ftk  # Vibe-Trading infers stdio when type is omitted


def test_condor_snippet():
    ftk = json.loads((ROOT / "condor" / "mcp.json").read_text())["mcpServers"]["ftk"]
    assert ftk["type"] == "stdio" and ftk["command"] == "uv" and ftk["args"][-1] == "ftk-mcp-lite"
    assert ftk["env"] == {"FTK_SRC": "condor"}


def test_no_secrets_in_snippets():
    for p in (ROOT / "vibe-trading" / "agent.json", ROOT / "condor" / "mcp.json"):
        text = p.read_text()
        assert "PRIVATE_KEY" not in text and "API_KEY" not in text


def test_skill_frontmatter():
    text = (ROOT / "skill" / "ftk-trading-data" / "SKILL.md").read_text()
    front = yaml.safe_load(text.split("---")[1])
    assert front["name"] == "ftk-trading-data" and front["description"] and front["version"]
    oc = front["metadata"]["openclaw"]
    assert oc["requires"]["bins"] == ["uv"]
    declared = {e["name"] for e in oc["envVars"]}
    assert {"FTK_SRC", "FTK_BUYER_PRIVATE_KEY", "FTK_API_KEY", "FTK_MAX_PRICE_USD"} <= declared
    assert all(e["required"] is False for e in oc["envVars"])  # free tier needs nothing
    assert not {"price", "pricing", "cost"} & set(front)  # ClawHub: no pricing metadata in frontmatter
    assert front["mcp"]["args"][-1] == "ftk-mcp-lite"
    for t in TOOLS:
        assert f"`{t}`" in text
