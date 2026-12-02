import asyncio
import base64
import json
import os
import sys

import httpx
import pytest

from ftk_mcp import server

OFFER = {"scheme": "exact", "network": "eip155:8453", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
         "amount": "10000", "payTo": "0xa89198990F10fAF56Ec9585c16dFd931973bFbd7", "maxTimeoutSeconds": 300}


def challenge(offer):
    body = {"x402Version": 2, "resource": {"url": "https://api.example.test/v1/funding"}, "accepts": [offer]}
    return base64.b64encode(json.dumps(body).encode()).decode()


def mock_client(offer, calls):
    def handler(request):
        calls.append(dict(request.headers))
        return httpx.Response(402, headers={"payment-required": challenge(offer)}, json={"error": "Payment required"})
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("FTK_API_BASE", "https://api.example.test")
    for k in ("FTK_BUYER_PRIVATE_KEY", "FTK_MAX_PRICE_USD", "FTK_EXPECTED_PAY_TO", "FTK_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(server, "_sign", lambda *a: pytest.fail("must not sign"))


def test_offer_checks(monkeypatch):
    monkeypatch.setenv("FTK_MAX_PRICE_USD", "0.01")
    assert server.check_offer(OFFER) is None
    assert "exceeds" in server.check_offer({**OFFER, "amount": "10001"})
    assert "not USDC" in server.check_offer({**OFFER, "asset": "0x0000000000000000000000000000000000000001"})
    assert "unsupported" in server.check_offer({**OFFER, "network": "eip155:1"})
    monkeypatch.setenv("FTK_EXPECTED_PAY_TO", "0x0000000000000000000000000000000000000002")
    assert "payTo" in server.check_offer(OFFER)


def test_without_key_returns_quote_and_does_not_pay():
    calls = []
    out = server.paid_get("/v1/funding", {"limit": 1}, http=mock_client(OFFER, calls))
    assert out["status"] == 402 and out["paid"] is False and out["quote"]["price_usdc"] == 0.01
    assert len(calls) == 1 and not any(k.lower() == "payment-signature" for k in calls[0])


def test_price_above_cap_is_refused_even_with_key(monkeypatch):
    monkeypatch.setenv("FTK_BUYER_PRIVATE_KEY", "placeholder-never-used")
    calls = []
    out = server.paid_get("/v1/funding", {"limit": 1}, http=mock_client({**OFFER, "amount": "500001"}, calls))
    assert out["paid"] is False and "refused" in out["error"] and len(calls) == 1


@pytest.mark.skipif(not os.environ.get("FTK_TEST_BASE"), reason="set FTK_TEST_BASE to a running FTK API (e.g. local server)")
def test_stdio_protocol_against_live_server():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "ftk_mcp.server"],
                                       env={"FTK_API_BASE": os.environ["FTK_TEST_BASE"], "PATH": os.environ.get("PATH", "")})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {t.name for t in (await session.list_tools()).tools}
                sample = await session.call_tool("ftk_sample", {"endpoint": "funding", "limit": 1})
                docs = await session.call_tool("ftk_docs", {})
                funding = await session.call_tool("ftk_funding", {"limit": 1})
                return tools, sample, docs, funding

    tools, sample, docs, funding = asyncio.run(run())
    assert tools == {"ftk_docs", "ftk_sample", "ftk_free", "ftk_funding", "ftk_spreads", "ftk_pm_wallet", "ftk_pm_leaderboard", "ftk_pm_btc_edge",
                     "ftk_pm_gpu_rental"}
    s = sample.structuredContent or json.loads(sample.content[0].text)
    assert s["sample"] == "fixed" and len(s["rows"]) == 1 and s["rows"][0]["sym"].startswith("SAMPLE")
    assert "FTK Market Data API" in docs.content[0].text
    f = funding.structuredContent or json.loads(funding.content[0].text)
    assert f["status"] == 402 and f["paid"] is False and f["quote"]["price_usdc"] == 0.01


def test_default_cap_covers_polymarket_prices():
    assert server._max_atomic() == 500_000
    assert server.check_offer({**OFFER, "amount": "500000"}) is None
    assert "exceeds" in server.check_offer({**OFFER, "amount": "500001"})


def test_pm_tools_quote_without_paying():
    calls = []
    http = mock_client({**OFFER, "amount": "250000"}, calls)
    out = server.paid_get("/v1/polymarket/wallet", {"address": "0x" + "ab" * 20}, http=http)
    assert out["status"] == 402 and out["paid"] is False and out["quote"]["price_usdc"] == 0.25
    assert not any(k.lower() == "payment-signature" for k in calls[0])


def test_api_key_is_sent_and_nothing_is_signed(monkeypatch):
    monkeypatch.setenv("FTK_API_KEY", "monthly-key")
    seen = []

    def handler(request):
        seen.append(request.headers.get("x-api-key"))
        return httpx.Response(200, json={"rows": []})
    out = server.paid_get("/v1/polymarket/leaderboard", {"window": "7d"}, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert out["status"] == 200 and out["api_key"] is True and seen == ["monthly-key"]


def test_btc_edge_tool_quotes_without_paying_and_sends_params():
    seen = []

    def handler(request):
        seen.append((request.url.path, dict(request.url.params), dict(request.headers)))
        return httpx.Response(402, headers={"payment-required": challenge({**OFFER, "amount": "500000"})}, json={"error": "Payment required"})

    orig = httpx.Client
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(server.httpx, "Client", lambda **kw: orig(transport=httpx.MockTransport(handler)))
        out = server.ftk_pm_btc_edge(tier=1500, min_edge=0.02, kind="touch_down")
    assert out["status"] == 402 and out["paid"] is False and out["quote"]["price_usdc"] == 0.5
    path, params, headers = seen[0]
    assert path == "/v1/polymarket/btc-edge"
    assert params == {"tier": "1500", "min_edge": "0.02", "kind": "touch_down", "min_hours": "6.0"}
    assert not any(k.lower() == "payment-signature" for k in headers)


def test_btc_edge_tool_rejects_bad_kind_without_a_request(monkeypatch):
    monkeypatch.setattr(server, "paid_get", lambda *a, **k: pytest.fail("no request"))
    assert server.ftk_pm_btc_edge(kind="sideways")["status"] == 422


def test_btc_edge_sample_is_listed():
    import typing
    assert "polymarket-btc-edge" in typing.get_args(typing.get_type_hints(server.ftk_sample)["endpoint"])


def test_gpu_rental_tool_quotes_without_paying_and_sends_params():
    seen = []

    def handler(request):
        seen.append((request.url.path, dict(request.url.params), dict(request.headers)))
        return httpx.Response(402, headers={"payment-required": challenge({**OFFER, "amount": "250000"})}, json={"error": "Payment required"})

    orig = httpx.Client
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(server.httpx, "Client", lambda **kw: orig(transport=httpx.MockTransport(handler)))
        out = server.ftk_pm_gpu_rental(gpu="h100", family="avg", period="2026-12")
    assert out["status"] == 402 and out["paid"] is False and out["quote"]["price_usdc"] == 0.25
    path, params, headers = seen[0]
    assert path == "/v1/polymarket/gpu-rental" and params == {"gpu": "H100", "family": "avg", "period": "2026-12"}
    assert not any(k.lower() == "payment-signature" for k in headers)


def test_gpu_rental_tool_rejects_bad_params_and_names_no_settlement_index_fields(monkeypatch):
    monkeypatch.setattr(server, "paid_get", lambda *a, **k: pytest.fail("no request"))
    assert server.ftk_pm_gpu_rental(gpu="Z9")["status"] == 422
    assert server.ftk_pm_gpu_rental(period="2026-13")["status"] == 422
    doc = server.ftk_pm_gpu_rental.__doc__ if hasattr(server.ftk_pm_gpu_rental, "__doc__") else ""
    assert "ocpi" not in (doc or "").lower() and "model_p" not in (doc or "")


def test_free_tool_sends_free_flag_never_pays_and_quotes_when_exhausted(monkeypatch):
    monkeypatch.setenv("FTK_BUYER_PRIVATE_KEY", "placeholder-never-used")
    monkeypatch.setenv("FTK_API_KEY", "never-sent")
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(200, headers={"x-ftk-tier": "free", "x-ftk-free-remaining": "9"}, json={"rows": []})
        return httpx.Response(402, headers={"payment-required": challenge(OFFER), "x-ftk-free-remaining": "0"}, json={})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    ok = server.free_get("polymarket-leaderboard", {"window": "30d", "limit": 10}, http=http)
    assert ok["status"] == 200 and ok["free_tier"] and ok["free_remaining_today"] == 9 and ok["paid"] is False
    over = server.free_get("polymarket-leaderboard", {"window": "30d", "limit": 10}, http=http)
    assert over["status"] == 402 and over["paid"] is False and over["quote"]["price_usdc"] == 0.01
    for r in seen:
        assert r.url.params["free"] == "1"
        assert "payment-signature" not in r.headers and "x-api-key" not in r.headers
