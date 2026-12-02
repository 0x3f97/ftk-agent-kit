"""MCP server for the FTK market data API.

Tools:
  ftk_docs     - the API description (llms.txt): prices, fields, freshness, what is not charged. Free.
  ftk_sample   - fixed sample rows with the exact paid schema. Free.
  ftk_free     - the free tier of any paid endpoint (?free=1): delayed or truncated data, a daily allowance per IP
                 (funding+spreads 100, bundle 30, wallet 10, leaderboard 10, btc-edge 20 per UTC day). Never pays:
                 past the allowance it returns the 402 price quote.
  ftk_funding  - live cross-venue funding opportunities. Paid per call via x402.
  ftk_spreads  - live cross-venue spreads. Paid per call via x402.
  ftk_pm_wallet      - Polymarket wallet true PnL + strategy breakdown ($0.25 per call).
  ftk_pm_leaderboard - Polymarket wallets ranked by PnL after fees, true-PnL corrected ($0.50 per call).
  ftk_pm_btc_edge    - Polymarket BTC price-target markets vs options-implied probability, edge after fees ($0.50 per call).
  ftk_pm_gpu_rental  - Polymarket GPU rental-price markets vs live public GPU rental prices ($0.25 per call).

Configuration (environment):
  FTK_API_BASE           API origin (default https://api.ftkai.io)
  FTK_BUYER_PRIVATE_KEY  EVM private key of a wallet holding USDC on Base. Optional:
                         without it, paid tools return the 402 price quote and do not pay.
  FTK_MAX_PRICE_USD      Refuse to pay more than this per call (default 0.50, enough for every tool; set 0.01 to
                         allow only the $0.01 market-data tables).
  FTK_EXPECTED_PAY_TO    Optional: refuse to pay any other recipient address.
  FTK_API_KEY            Optional monthly-plan key: sent as x-api-key, no x402 payment is signed.

Polymarket data: for individual traders and developers only (not funds, market makers, fintech companies or data
vendors). FTK is not affiliated with Polymarket or Deribit. See the Terms section of ftk_docs.
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP

DEFAULT_BASE = "https://api.ftkai.io"
DEFAULT_MAX_PRICE_USD = "0.50"
BASE_NETWORK = "eip155:8453"
BASE_USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
TIMEOUT = 30.0

mcp = FastMCP("ftk-market-data")


def _base() -> str:
    return os.environ.get("FTK_API_BASE", DEFAULT_BASE).rstrip("/")


def _params(min_vol: float, limit: int) -> dict:
    return {"min_vol": min_vol, "limit": max(1, min(int(limit), 500))}


def _freshness(r: httpx.Response) -> dict:
    return {k: r.headers.get(h) for k, h in (("as_of", "x-ftk-as-of"), ("age_seconds", "x-ftk-age-seconds"), ("sample", "x-ftk-sample"))
            if r.headers.get(h) is not None}


def _max_atomic() -> int:
    return int(round(float(os.environ.get("FTK_MAX_PRICE_USD", DEFAULT_MAX_PRICE_USD)) * 1_000_000))


def check_offer(offer: dict) -> str | None:
    """Return a reason to refuse paying this 402 offer, or None if it is acceptable."""
    if offer.get("scheme") != "exact" or offer.get("network") != BASE_NETWORK:
        return f"unsupported offer {offer.get('scheme')}/{offer.get('network')}"
    if str(offer.get("asset", "")).lower() != BASE_USDC:
        return f"asset {offer.get('asset')} is not USDC on Base"
    if int(offer.get("amount", 0)) > _max_atomic():
        return f"price {int(offer['amount']) / 1e6} USDC exceeds FTK_MAX_PRICE_USD={_max_atomic() / 1e6}"
    want = os.environ.get("FTK_EXPECTED_PAY_TO", "").strip().lower()
    if want and str(offer.get("payTo", "")).lower() != want:
        return f"payTo {offer.get('payTo')} differs from FTK_EXPECTED_PAY_TO"
    return None


def _quote(required: dict) -> dict:
    o = required["accepts"][0]
    return {"price_usdc": int(o["amount"]) / 1e6, "network": o["network"], "asset": o["asset"], "payTo": o["payTo"]}


def _sign(payment_required_header: str, url: str) -> dict:
    """Build the PAYMENT-SIGNATURE header with the configured wallet (x402 SDK)."""
    from eth_account import Account
    from x402 import x402ClientSync
    from x402.http import x402HTTPClientSync
    from x402.mechanisms.evm.exact.register import register_exact_evm_client

    client = x402ClientSync()
    register_exact_evm_client(client, Account.from_key(os.environ["FTK_BUYER_PRIVATE_KEY"]), networks=BASE_NETWORK)
    headers, _ = x402HTTPClientSync(client).handle_402_response({"PAYMENT-REQUIRED": payment_required_header}, b"", url)
    return headers


def paid_get(path: str, params: dict, http: httpx.Client | None = None) -> dict[str, Any]:
    """GET a paid endpoint: 402 -> check price -> sign -> retry. Never pays without a key."""
    own = http is None
    http = http or httpx.Client(timeout=TIMEOUT)
    try:
        url = f"{_base()}{path}"
        key = os.environ.get("FTK_API_KEY", "").strip()
        if key:  # monthly plan: the key replaces the x402 payment
            r = http.get(url, params=params, headers={"x-api-key": key})
            return {"status": r.status_code, "paid": False, "api_key": True, "rows": r.json() if r.status_code == 200 else None,
                    "error": None if r.status_code == 200 else r.text[:500], **_freshness(r)}
        r = http.get(url, params=params)
        if r.status_code != 402:
            return {"status": r.status_code, "rows": r.json() if r.status_code == 200 else None, "error": None if r.status_code == 200 else r.text[:500],
                    **_freshness(r)}
        header = r.headers.get("payment-required", "")
        required = json.loads(base64.b64decode(header))
        quote = _quote(required)
        reason = check_offer(required["accepts"][0])
        if reason:
            return {"status": 402, "paid": False, "error": f"refused to pay: {reason}", "quote": quote}
        if not os.environ.get("FTK_BUYER_PRIVATE_KEY"):
            return {"status": 402, "paid": False, "quote": quote,
                    "error": "payment required; set FTK_BUYER_PRIVATE_KEY (wallet with USDC on Base) to let this tool pay, or call ftk_sample for free data"}
        paid = http.get(url, params=params, headers=_sign(header, str(r.request.url)))
        out: dict[str, Any] = {"status": paid.status_code, "paid": False, "quote": quote, **_freshness(paid)}
        if paid.headers.get("payment-response"):
            settle = json.loads(base64.b64decode(paid.headers["payment-response"]))
            out["paid"] = bool(settle.get("success")) and paid.status_code == 200
            out["transaction"] = settle.get("transaction")
        if paid.status_code == 200:
            out["rows"] = paid.json()
        else:
            out["error"] = paid.text[:500]
        return out
    finally:
        if own:
            http.close()


@mcp.tool()
def ftk_docs() -> str:
    """Free. Full API description: prices per call, response fields, freshness, venues, rate limits and when calls are not charged."""
    with httpx.Client(timeout=TIMEOUT) as http:
        r = http.get(f"{_base()}/llms.txt")
        r.raise_for_status()
        return r.text


@mcp.tool()
def ftk_sample(endpoint: Literal["funding", "spreads", "bundle", "polymarket-wallet", "polymarket-leaderboard",
                                 "polymarket-btc-edge", "polymarket-gpu-rental"] = "funding",
               min_vol: float = 1_000_000, limit: int = 100) -> dict:
    """Free. funding/spreads: FIXED illustrative rows (placeholder symbols, invented numbers) with exactly the schema of
    the paid endpoint. bundle: BTC only, delayed. polymarket-wallet: one fixed named wallet from cache.
    polymarket-leaderboard: top 5 rows of a board at least 7 days old. polymarket-btc-edge: a FIXED, outdated
    cross-section of 5 markets (2026-12-01), never live. polymarket-gpu-rental: a FIXED, outdated cut of 5 markets
    (2026-12-01), never live. Check fields before paying."""
    params = _params(min_vol, limit) if endpoint in ("funding", "spreads") else None
    with httpx.Client(timeout=TIMEOUT) as http:
        r = http.get(f"{_base()}/v1/sample/{endpoint}", params=params)
        r.raise_for_status()
        return {"rows": r.json(), **_freshness(r)}


FREE_PATHS = {"funding": "/v1/funding", "spreads": "/v1/spreads", "bundle": "/v1/bundle",
              "polymarket-wallet": "/v1/polymarket/wallet", "polymarket-leaderboard": "/v1/polymarket/leaderboard",
              "polymarket-btc-edge": "/v1/polymarket/btc-edge"}


def free_get(endpoint: str, params: dict, http: httpx.Client | None = None) -> dict[str, Any]:
    """GET the free tier (?free=1). Never signs a payment and never sends FTK_API_KEY (a key gets the full data anyway)."""
    own = http is None
    http = http or httpx.Client(timeout=TIMEOUT)
    try:
        r = http.get(f"{_base()}{FREE_PATHS[endpoint]}", params={**params, "free": "1"})
        out: dict[str, Any] = {"status": r.status_code, "paid": False, "free_tier": r.headers.get("x-ftk-tier") == "free",
                               "free_remaining_today": int(r.headers["x-ftk-free-remaining"]) if r.headers.get("x-ftk-free-remaining") else None,
                               **_freshness(r)}
        if r.status_code == 200:
            out["rows"] = r.json()
        elif r.status_code == 402:
            out["error"] = "free allowance for today used up; the paid tool for this endpoint returns full live data"
            try:
                out["quote"] = _quote(json.loads(base64.b64decode(r.headers.get("payment-required", ""))))
            except Exception:  # noqa: broad-except
                pass
        else:
            out["error"] = r.text[:500]
        return out
    finally:
        if own:
            http.close()


@mcp.tool()
def ftk_free(endpoint: Literal["funding", "spreads", "bundle", "polymarket-wallet", "polymarket-leaderboard",
                               "polymarket-btc-edge"] = "funding",
             symbol: str | None = None, address: str | None = None, window: Literal["all", "30d", "7d"] = "30d",
             min_vol: float = 1_000_000, limit: int = 20) -> dict:
    """Free tier, never pays. Real data, reduced: funding/spreads top 20 rows from a snapshot >= 15 min old (100 calls per
    IP per UTC day, shared); bundle (needs symbol) any symbol, >= 15 min old, snapshot books, no spreads (30/day);
    polymarket-wallet (needs address) Polymarket PnL vs true PnL for cached wallets, no strategy breakdown (10/day);
    polymarket-leaderboard top 10 rows (10/day); polymarket-btc-edge the 5 nearest markets with p_model and prices,
    no fill costs or edge (20/day). Past the allowance: status 402 with the price quote; use the paid tool for full data."""
    if endpoint in ("funding", "spreads"):
        params: dict[str, Any] = _params(min_vol, min(int(limit), 20))
    elif endpoint == "bundle":
        if not symbol:
            return {"status": 422, "error": "symbol is required for bundle"}
        params = {"symbol": symbol}
    elif endpoint == "polymarket-wallet":
        if not address:
            return {"status": 422, "error": "address is required for polymarket-wallet"}
        params = {"address": address}
    elif endpoint == "polymarket-leaderboard":
        params = {"window": window, "limit": max(1, min(int(limit), 10))}
    else:
        params = {}
    return free_get(endpoint, params)


@mcp.tool()
def ftk_funding(min_vol: float = 1_000_000, limit: int = 100) -> dict:
    """Paid ($0.01 USDC per call on Base via x402, capped by FTK_MAX_PRICE_USD). Live cross-venue perp funding
    opportunities: best short/long venue pair per symbol, annualized spread now/24h/7d, entry basis, fees, volume,
    capacity. Snapshot ~1 min old (see age_seconds). Not charged on errors or stale data (HTTP 503)."""
    return paid_get("/v1/funding", _params(min_vol, limit))


@mcp.tool()
def ftk_spreads(min_vol: float = 1_000_000, limit: int = 100) -> dict:
    """Paid ($0.01 USDC per call on Base via x402, capped by FTK_MAX_PRICE_USD). Live cross-venue price spreads:
    highest-bid vs lowest-ask venue per symbol, gross and net of estimated taker fees (bp), plus funding carry."""
    return paid_get("/v1/spreads", _params(min_vol, limit))


@mcp.tool()
def ftk_pm_wallet(address: str) -> dict:
    """Paid ($0.25 USDC per call on Base via x402, capped by FTK_MAX_PRICE_USD; or FTK_API_KEY). One Polymarket wallet:
    Polymarket's own PnL next to the true PnL (positions with no market price, mostly NegRisk placeholders, counted at 0),
    plus strategy label and PnL split for wallets in FTK's scored set. Pay-per-call covers wallets in today's cache
    (the scored set); other wallets return a free 404. With FTK_API_KEY (monthly plan) an uncached wallet is queued:
    status 503 with Retry-After of about 2 minutes (not charged) - call again after that.
    For individual traders/developers only; FTK is not affiliated with Polymarket."""
    return paid_get("/v1/polymarket/wallet", {"address": address})


@mcp.tool()
def ftk_pm_leaderboard(window: Literal["all", "30d", "7d"] = "30d", max_capital: float | None = None, label: str | None = None,
                       limit: int = 50) -> dict:
    """Paid ($0.50 USDC per call on Base via x402, capped by FTK_MAX_PRICE_USD; or FTK_API_KEY). Polymarket wallets in
    FTK's scored set ranked by PnL after fees; window=all uses true PnL for split+convert wallets. max_capital (USDC)
    gives a small-capital board; label filters by strategy (negrisk_split_convert, merge_arb, latency_bot, market_maker,
    directional, other). The response states coverage, computed_at and a survivorship-bias note."""
    params = {"window": window, "limit": max(1, min(int(limit), 200))}
    if max_capital is not None:
        params["max_capital"] = max_capital
    if label:
        params["label"] = label
    return paid_get("/v1/polymarket/leaderboard", params)


BTC_EDGE_KINDS = ("terminal_above", "terminal_range", "touch_up", "touch_down")


@mcp.tool()
def ftk_pm_btc_edge(tier: Literal[400, 1500, 5000] = 400, min_edge: float = 0.0, kind: str | None = None,
                    min_hours: float = 6.0) -> dict:
    """Paid ($0.50 USDC per call on Base via x402, capped by FTK_MAX_PRICE_USD; or FTK_API_KEY). Every open Polymarket
    BTC price-target market with FTK's options-implied probability (p_model, risk-neutral, not a forecast), Polymarket
    bid/ask/mid, cost per share to buy 400/1500/5000 USDC of YES or NO including the taker fee, and edge after fees.
    tier picks the size used for edge/side/sorting; min_edge in probability units (0.02 = 2 cents; -1 = all markets);
    kind: terminal_above, terminal_range, touch_up or touch_down. Refreshed every 10 minutes; older than 20 minutes is a
    free 503 (not charged). Derived values only. For individual traders/developers; not affiliated with Polymarket or Deribit."""
    params: dict[str, Any] = {"tier": int(tier), "min_edge": max(-1.0, min(float(min_edge), 1.0)), "min_hours": max(0.0, float(min_hours))}
    if kind:
        if kind not in BTC_EDGE_KINDS:
            return {"status": 422, "error": f"kind must be one of {', '.join(BTC_EDGE_KINDS)}"}
        params["kind"] = kind
    return paid_get("/v1/polymarket/btc-edge", params)


GPU_RENTAL_GPUS = ("H100", "H200", "B200", "B300", "A100", "RTX 5090", "RTX 6000")


@mcp.tool()
def ftk_pm_gpu_rental(gpu: str | None = None, family: Literal["avg", "end", "hit"] | None = None, period: str | None = None) -> dict:
    """Paid ($0.25 USDC per call on Base via x402, capped by FTK_MAX_PRICE_USD; or FTK_API_KEY). Every open Polymarket GPU
    rental-price market (monthly average above $K, value on one day inside a bracket, reach / dip to $K) with bid/ask/mid,
    implied probability and days remaining; per event the market-implied median and mean; live public on-demand GPU rental
    list prices (GPU.ai, Akash, Lambda: min and median per GPU-hour) and the gap to the implied mean; FTK's own rental index
    and the model built on it. The full field list is in ftk_docs. gpu: H100, H200, B200, B300, A100, RTX 5090 or RTX 6000;
    family: avg, end or hit; period: YYYY-MM of the settlement window end. Refreshed every 5 minutes; older than 20 minutes
    is a free 503 (not charged). For individual traders/developers; not affiliated with Polymarket."""
    params: dict[str, Any] = {}
    if gpu:
        g = gpu.upper().replace("_", " ").replace("-", " ")
        if g not in GPU_RENTAL_GPUS:
            return {"status": 422, "error": f"gpu must be one of {', '.join(GPU_RENTAL_GPUS)}"}
        params["gpu"] = g
    if family:
        params["family"] = family
    if period:
        import re
        if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", period):
            return {"status": 422, "error": "period must be YYYY-MM"}
        params["period"] = period
    return paid_get("/v1/polymarket/gpu-rental", params)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
