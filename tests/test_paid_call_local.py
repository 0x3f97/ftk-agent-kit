"""End to end: the MCP server (stdio) pays a local API through the real x402 middleware.

The buyer key is generated here, in memory, for this test only. The facilitator is local and
offline (tests/fake_facilitator.py): it checks the EIP-3009 signature and never touches a chain.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_facilitator import FakeFacilitator  # noqa: E402
from local_api import PAY_TO, LocalServer, build_app  # noqa: E402

pytest.importorskip("uvicorn")
pytest.importorskip("fastapi")


def call_tools(base: str, env: dict, calls: list[tuple[str, dict]]) -> list[dict]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "ftk_mcp.server"],
                                       env={"FTK_API_BASE": base, "PATH": os.environ.get("PATH", ""), **env})
        out = []
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for name, args in calls:
                    r = await session.call_tool(name, args)
                    out.append(r.structuredContent or json.loads(r.content[0].text))
        return out

    return asyncio.run(run())


@pytest.fixture
def local():
    fac = FakeFacilitator()
    app = build_app(fac)
    with LocalServer(app) as srv:
        yield srv, fac, app


@pytest.fixture
def buyer():
    from eth_account import Account
    return Account.create()  # throwaway test key, never written to disk


def test_mcp_server_pays_local_api_for_each_endpoint(local, buyer):
    srv, fac, app = local
    wallet = "0x" + "cd" * 20
    results = call_tools(srv.base, {"FTK_BUYER_PRIVATE_KEY": buyer.key.hex(), "FTK_MAX_PRICE_USD": "0.50",
                                    "FTK_EXPECTED_PAY_TO": PAY_TO},
                         [("ftk_funding", {"limit": 1}),
                          ("ftk_pm_wallet", {"address": wallet}),
                          ("ftk_pm_leaderboard", {"window": "7d", "limit": 1}),
                          ("ftk_pm_btc_edge", {"tier": 1500, "min_edge": 0.02})])
    funding, wal, board, edge = results
    for r in results:
        assert r["status"] == 200 and r["paid"] is True and r["transaction"].startswith("0x"), r
    assert [r["quote"]["price_usdc"] for r in results] == [0.01, 0.25, 0.5, 0.5]
    assert funding["rows"][0]["sym"] == "SAMPLEA" and wal["rows"]["address"] == wallet
    assert board["rows"]["rows"][0]["rank"] == 1 and edge["rows"]["rows"][0]["edge"] == 0.03
    assert funding["age_seconds"] == "1"
    # four real signatures from the generated key, verified and settled once each
    assert fac.verified == [buyer.address] * 4 and fac.settled == [buyer.address] * 4 and fac.rejected == []
    assert [p for p, _ in app.state.calls] == ["/v1/funding", "/v1/polymarket/wallet", "/v1/polymarket/leaderboard",
                                               "/v1/polymarket/btc-edge"]


def test_cap_and_pay_to_guards_sign_nothing(local, buyer):
    srv, fac, app = local
    capped, wrong_to = (call_tools(srv.base, {"FTK_BUYER_PRIVATE_KEY": buyer.key.hex(), **env}, [(tool, args)])[0]
                        for env, tool, args in ((({"FTK_MAX_PRICE_USD": "0.01"}), "ftk_pm_btc_edge", {}),
                                                ({"FTK_EXPECTED_PAY_TO": "0x" + "11" * 20}, "ftk_funding", {})))
    assert capped["status"] == 402 and capped["paid"] is False and "exceeds" in capped["error"]
    assert wrong_to["status"] == 402 and wrong_to["paid"] is False and "payTo" in wrong_to["error"]
    assert fac.verified == [] and fac.settled == [] and app.state.calls == []


def test_without_key_quote_only(local):
    srv, fac, app = local
    (r,) = call_tools(srv.base, {}, [("ftk_funding", {"limit": 1})])
    assert r["status"] == 402 and r["paid"] is False and r["quote"] == {
        "price_usdc": 0.01, "network": "eip155:8453", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": PAY_TO}
    assert fac.verified == [] and app.state.calls == []


def test_facilitator_rejects_a_forged_signature(local, buyer):
    """Sanity check of the fake facilitator itself: a signature by another key is refused, nothing settles."""
    import base64

    import httpx
    from eth_account import Account

    srv, fac, app = local
    other = Account.create()
    r = httpx.get(f"{srv.base}/v1/funding")
    header = r.headers["payment-required"]
    from x402 import x402ClientSync
    from x402.http import x402HTTPClientSync
    from x402.mechanisms.evm.exact.register import register_exact_evm_client
    client = x402ClientSync()
    register_exact_evm_client(client, other, networks="eip155:8453")
    headers, _ = x402HTTPClientSync(client).handle_402_response({"PAYMENT-REQUIRED": header}, b"", str(r.request.url))
    name = next(iter(headers))
    payload = json.loads(base64.b64decode(headers[name]))
    payload["payload"]["authorization"]["from"] = buyer.address  # claims to be the buyer, signed by `other`
    forged = base64.b64encode(json.dumps(payload).encode()).decode()
    bad = httpx.get(f"{srv.base}/v1/funding", headers={name: forged})
    assert bad.status_code == 402 and fac.settled == [] and app.state.calls == []
    assert fac.rejected == ["signature does not match authorization.from"]
