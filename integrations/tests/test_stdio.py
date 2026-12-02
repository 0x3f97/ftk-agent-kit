"""End to end over stdio: the console script as an MCP host would start it (Vibe-Trading / Condor config), against a
local stand-in API on 127.0.0.1. Lists the three tools, calls one, and checks the source tag reached the API."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SEEN: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        SEEN.append({"path": self.path, "src": self.headers.get("x-ftk-src")})
        body = json.dumps({"rows": [{"sym": "AAA", "apr_now": 0.1}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("x-ftk-tier", "free")
        self.send_header("x-ftk-free-remaining", "99")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_stdio_roundtrip_with_source_tag():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    params = StdioServerParameters(command=sys.executable, args=["-m", "ftk_mcp_lite.server", "--src", "condor"],
                                   env={"FTK_API_BASE": f"http://127.0.0.1:{srv.server_port}"})

    async def run():
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            names = sorted(t.name for t in (await s.list_tools()).tools)
            res = await s.call_tool("ftk_funding_board", {"limit": 3})
            return names, json.loads(res.content[0].text)

    try:
        names, out = anyio.run(run)
    finally:
        srv.shutdown()
    assert names == ["ftk_btc_edge", "ftk_funding_board", "ftk_polymarket_pnl"]
    assert out["mode"] == "free" and out["source"] == "condor" and out["free_remaining_today"] == 99
    assert "$0.01 per call via x402" in out["pricing"]
    assert SEEN == [{"path": "/v1/funding?min_vol=1000000&limit=3&free=1", "src": "condor"}]
