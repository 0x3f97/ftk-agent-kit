"""Tool inputs and outputs against fake API responses (httpx.MockTransport): free tier by default, sample fallback,
paid path (quote only, never signs), source tag on every request, the one-line pricing note. No network."""
import base64
import json

import httpx
import pytest

from ftk_mcp_lite import server

BASE = "https://api.example.test"
OFFER = {"scheme": "exact", "network": "eip155:8453", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
         "amount": "500000", "payTo": "0xa89198990F10fAF56Ec9585c16dFd931973bFbd7", "maxTimeoutSeconds": 300}
WALLET = "0x" + "ab" * 20


def challenge(amount="500000"):
    body = {"x402Version": 2, "resource": {"url": f"{BASE}/v1/x"}, "accepts": [{**OFFER, "amount": amount}]}
    return base64.b64encode(json.dumps(body).encode()).decode()


class FakeAPI:
    """Answers like api.ftkai.io: ?free=1 -> 200 free tier (until `free_left` runs out, then 402), /v1/sample/* -> 200,
    anything else -> 402 (or 200 with an x-api-key)."""

    def __init__(self, free_left=5):
        self.free_left = free_left
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, q = request.url.path, request.url.params
        if path.startswith("/v1/sample/"):
            return httpx.Response(200, json={"sample_of": path, "rows": [{"x": 1}]}, headers={"x-ftk-sample": "fixed"})
        if q.get("free") == "1":
            if self.free_left <= 0:
                return httpx.Response(402, headers={"payment-required": challenge()}, json={})
            self.free_left -= 1
            return httpx.Response(200, json={"free_of": path, "params": dict(q), "rows": [{"y": 2}]},
                                  headers={"x-ftk-tier": "free", "x-ftk-free-remaining": str(self.free_left),
                                           "x-ftk-as-of": "1796197810", "x-ftk-age-seconds": "900"})
        if request.headers.get("x-api-key"):
            return httpx.Response(200, json={"full_of": path, "params": dict(q)})
        if path == "/v1/polymarket/wallet" and q.get("address") == "0x" + "00" * 20:
            return httpx.Response(404, json={"error": "not cached"})
        return httpx.Response(402, headers={"payment-required": challenge("10000" if path == "/v1/funding" else "500000")}, json={})


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("FTK_API_BASE", BASE)
    for k in ("FTK_BUYER_PRIVATE_KEY", "FTK_MAX_PRICE_USD", "FTK_EXPECTED_PAY_TO", "FTK_API_KEY", "FTK_SRC"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(server.kit, "_sign", lambda *a: pytest.fail("must never sign in these tests"))
    fake = FakeAPI()
    monkeypatch.setattr(server, "TRANSPORT", httpx.MockTransport(fake))
    return fake


def assert_pricing(out, price):
    line = out["pricing"]
    assert "\n" not in line and f"${price} per call" in line and "x402" in line and "monthly key" in line
    assert "FTK_API_KEY" in line and "llms.txt" in line


# ------------------------------------------------------------ free by default

def test_btc_edge_default_is_free_tier_and_never_sends_min_edge(api):
    out = server.ftk_btc_edge(min_edge=0.05, tier=1500)
    assert out["mode"] == "free" and out["status"] == 200 and out["free_tier"] is True and out["paid"] is False
    assert out["free_remaining_today"] == 4 and out["as_of"] == "1796197810"
    (req,) = api.requests
    assert req.url.path == "/v1/polymarket/btc-edge"
    assert dict(req.url.params) == {"tier": "1500", "min_hours": "6.0", "free": "1"}  # min_edge would leak edge: not sent
    assert_pricing(out, "0.50")


def test_wallet_free_needs_valid_address(api):
    bad = server.ftk_polymarket_pnl(address="0x123")
    assert bad["status"] == 422 and api.requests == [] and "pricing" in bad
    out = server.ftk_polymarket_pnl(address=WALLET)
    (req,) = api.requests
    assert req.url.path == "/v1/polymarket/wallet" and dict(req.url.params) == {"address": WALLET, "free": "1"}
    assert out["mode"] == "free" and out["rows"]["free_of"] == "/v1/polymarket/wallet"
    assert_pricing(out, "0.25")


def test_leaderboard_free_caps_limit_at_10_and_passes_filters(api):
    out = server.ftk_polymarket_pnl(window="all", limit=50, max_capital=1000, label="directional")
    (req,) = api.requests
    assert req.url.path == "/v1/polymarket/leaderboard"
    assert dict(req.url.params) == {"window": "all", "limit": "10", "max_capital": "1000", "label": "directional", "free": "1"}
    assert_pricing(out, "0.50")


def test_funding_free_caps_limit_at_20(api):
    out = server.ftk_funding_board(limit=500, min_vol=5e6)
    (req,) = api.requests
    assert req.url.path == "/v1/funding" and dict(req.url.params) == {"min_vol": "5000000.0", "limit": "20", "free": "1"}
    assert out["status"] == 200
    assert_pricing(out, "0.01")


def test_bad_kind_is_rejected_without_a_request(api):
    out = server.ftk_btc_edge(kind="moon")
    assert out["status"] == 422 and api.requests == []


# ------------------------------------------------------------ allowance used up -> fixed sample, with the quote

def test_free_allowance_used_up_falls_back_to_sample(api):
    api.free_left = 0
    out = server.ftk_btc_edge()
    assert [r.url.path for r in api.requests] == ["/v1/polymarket/btc-edge", "/v1/sample/polymarket-btc-edge"]
    assert out["mode"] == "sample" and out["status"] == 200 and out["sample"] == "fixed"
    assert "used up" in out["note"] and out["quote"]["price_usdc"] == 0.5
    assert_pricing(out, "0.50")


def test_wallet_sample_says_it_is_not_the_requested_wallet(api):
    out = server.ftk_polymarket_pnl(address=WALLET, mode="sample")
    assert [r.url.path for r in api.requests] == ["/v1/sample/polymarket-wallet"]
    assert "not the address you asked for" in out["note"]


def test_sample_mode_for_each_tool(api):
    server.ftk_btc_edge(mode="sample")
    server.ftk_polymarket_pnl(mode="sample")
    server.ftk_funding_board(mode="sample", limit=5)
    assert [r.url.path for r in api.requests] == ["/v1/sample/polymarket-btc-edge", "/v1/sample/polymarket-leaderboard",
                                                  "/v1/sample/funding"]
    assert dict(api.requests[2].url.params) == {"min_vol": "1000000", "limit": "5"}


def test_paid_error_is_passed_through(api):
    out = server.ftk_polymarket_pnl(address="0x" + "00" * 20, mode="paid")
    assert out["status"] == 404 and "not cached" in out["error"]


# ------------------------------------------------------------ paid mode

def test_paid_without_credentials_returns_quote_and_pays_nothing(api):
    out = server.ftk_funding_board(mode="paid", limit=3)
    (req,) = api.requests
    assert "free" not in req.url.params and "payment-signature" not in req.headers
    assert out["status"] == 402 and out["paid"] is False and out["quote"]["price_usdc"] == 0.01
    assert "mode='free'" in out["error"] and "ftk_sample" not in out["error"]
    assert_pricing(out, "0.01")


def test_paid_with_monthly_key_sends_key_and_source(api, monkeypatch):
    monkeypatch.setenv("FTK_API_KEY", "k-123")
    monkeypatch.setenv("FTK_SRC", "condor")
    out = server.ftk_btc_edge(mode="paid", min_edge=0.02)
    (req,) = api.requests
    assert req.headers["x-api-key"] == "k-123" and req.headers["x-ftk-src"] == "condor"
    assert out["status"] == 200 and out["rows"]["params"]["min_edge"] == "0.02"


def test_price_cap_refuses_before_signing(api, monkeypatch):
    monkeypatch.setenv("FTK_BUYER_PRIVATE_KEY", "placeholder-never-used")
    monkeypatch.setenv("FTK_MAX_PRICE_USD", "0.10")
    out = server.ftk_btc_edge(mode="paid")
    assert out["paid"] is False and "refused" in out["error"] and len(api.requests) == 1


# ------------------------------------------------------------ source tag

@pytest.mark.parametrize("env_value,expected", [(None, "mcp-lite"), ("vibe", "vibe"), (" Condor ", "condor"),
                                                ("bad tag!", "other"), ("x" * 33, "other")])
def test_source_tag_on_every_request(api, monkeypatch, env_value, expected):
    if env_value is not None:
        monkeypatch.setenv("FTK_SRC", env_value)
    api.free_left = 0  # free -> 402 -> sample: two requests, both tagged
    out = server.ftk_funding_board()
    server.ftk_polymarket_pnl(mode="paid")
    assert len(api.requests) == 3
    assert all(r.headers["x-ftk-src"] == expected for r in api.requests)
    assert all(f"src={expected}" in r.headers["user-agent"] for r in api.requests)
    assert out["source"] == expected


def test_cli_src_flag_sets_env(monkeypatch):
    monkeypatch.setenv("FTK_SRC", "before")  # so monkeypatch restores it after main() overwrites it
    monkeypatch.setattr(server.mcp, "run", lambda transport: None)
    server.main(["--src", "vibe"])
    assert server.source() == "vibe"


# ------------------------------------------------------------ surface

def test_only_three_tools_are_exposed():
    import asyncio
    tools = asyncio.run(server.mcp.list_tools())
    assert sorted(t.name for t in tools) == ["ftk_btc_edge", "ftk_funding_board", "ftk_polymarket_pnl"]
    for t in tools:
        assert t.inputSchema["properties"]["mode"]["default"] == "free"


def test_cli_call_prints_one_free_answer(api, capsys, monkeypatch):
    monkeypatch.setenv("FTK_SRC", "before")  # restored after main() overwrites it
    server.main(["--call", "funding", "--src", "cli"])
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "free" and out["source"] == "cli" and "pricing" in out
    assert api.requests[0].headers["x-ftk-src"] == "cli"
