"""Directory listing files (server.json for the official MCP registry, glama.json, smithery.yaml) match the package."""
import json
import re
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]


def _pyproject(key):
    return re.search(rf'^{key} = "([^"]+)"', (KIT / "pyproject.toml").read_text(), re.M).group(1)


def test_server_json_matches_package_and_readme():
    s = json.loads((KIT / "server.json").read_text())
    assert s["version"] == _pyproject("version")
    assert len(s["description"]) <= 100
    (pkg,) = s["packages"]
    assert pkg["registryType"] == "pypi" and pkg["identifier"] == _pyproject("name") and pkg["version"] == s["version"]
    assert pkg["transport"] == {"type": "stdio"}
    assert s["repository"]["url"] == "https://github.com/0x3f97/ftk-agent-kit"
    # the registry verifies PyPI ownership by this marker in the package README
    assert f"<!-- mcp-name: {s['name']} -->" in (KIT / "README.md").read_text()
    server = (KIT / "src/ftk_mcp/server.py").read_text()
    for v in pkg["environmentVariables"]:
        assert v["name"] in server, v["name"]


def test_glama_and_smithery_files():
    g = json.loads((KIT / "glama.json").read_text())
    assert g["$schema"] == "https://glama.ai/mcp/schemas/server.json" and g["maintainers"]
    y = (KIT / "smithery.yaml").read_text()
    assert "type: stdio" in y and '"ftk-mcp"' in y
