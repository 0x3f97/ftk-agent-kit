"""FTK MCP lite: three FTK data tools for trading-agent hosts, free by default.

Built on the FTK agent kit (`ftk-mcp`, https://github.com/0x3f97/ftk-agent-kit): the HTTP, x402 payment and price-cap
logic is the kit's `free_get` / `paid_get`; this module only narrows the surface to three tools, makes the free tier the
default and tags every request with its source.

Tools (each returns a `pricing` line: the price of the full data and how to pay):
  ftk_btc_edge       Polymarket BTC price-target markets vs. the options-implied probability (edge after fees).
  ftk_polymarket_pnl Polymarket wallet true PnL (with `address`) or the PnL-after-fees leaderboard (without).
  ftk_funding_board  Cross-venue perpetual funding board: best short/long venue pair per symbol.

mode (every tool):
  free    (default) the API's free tier, `?free=1`: real data, delayed or truncated, a few calls per IP per UTC day.
          When today's allowance is used up the tool falls back to the fixed sample and says so. Never pays.
  sample  `/v1/sample/*`: fixed, outdated rows in exactly the paid schema. Never pays.
  paid    the full live endpoint. Pays only if FTK_BUYER_PRIVATE_KEY (x402, USDC on Base, capped by FTK_MAX_PRICE_USD)
          or FTK_API_KEY (monthly plan) is set; otherwise returns the 402 price quote and pays nothing.

Environment:
  FTK_SRC                source tag sent as header X-FTK-Src on every request (e.g. vibe, condor); default mcp-lite.
                         Lower-case letters, digits, "_", "-", ".", at most 32 characters.
  FTK_API_BASE, FTK_BUYER_PRIVATE_KEY, FTK_MAX_PRICE_USD, FTK_EXPECTED_PAY_TO, FTK_API_KEY: as in ftk-mcp.

Polymarket data: for individual traders and developers only. FTK is not affiliated with Polymarket or Deribit.
"""
from __future__ import annotations

import argparse
import os
import re
from typing import Any, Literal

import httpx
from ftk_mcp import server as kit
from mcp.server.fastmcp import FastMCP

from ftk_mcp_lite import __version__

SRC_HEADER = "X-FTK-Src"
DEFAULT_SRC = "mcp-lite"
_SRC_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")
DOCS_URL = "https://api.ftkai.io/llms.txt"
MONTHLY = "monthly key $29 per 30 days for the first 10 subscribers, then $49 (set FTK_API_KEY)"
TRANSPORT: httpx.BaseTransport | None = None  # tests inject an httpx.MockTransport here

# endpoint -> (paid path, sample name, price USD per call, what the paid call adds over the free tier)
ENDPOINTS = {
    "btc-edge": ("/v1/polymarket/btc-edge", "polymarket-btc-edge", "0.50",
                 "every open market with fill costs for 400/1500/5000 USDC and edge after fees"),
    "pm-wallet": ("/v1/polymarket/wallet", "polymarket-wallet", "0.25",
                  "strategy label and PnL split (realized/unrealized/fees/rebates, all/30d/7d)"),
    "pm-leaderboard": ("/v1/polymarket/leaderboard", "polymarket-leaderboard", "0.50",
                       "up to 200 rows with capital, label and max_capital filters"),
    "funding": ("/v1/funding", "funding", "0.01", "every symbol, live (about 1 min old)"),
}
FREE_NAMES = {"btc-edge": "polymarket-btc-edge", "pm-wallet": "polymarket-wallet",
              "pm-leaderboard": "polymarket-leaderboard", "funding": "funding"}

mcp = FastMCP("ftk", instructions=(
    "FTK data that trading hosts do not have: Polymarket BTC markets vs. options-implied probability, Polymarket wallet "
    "true PnL and leaderboard, cross-venue funding board. Free tier by default; every answer has a `pricing` line."))


def source() -> str:
    v = os.environ.get("FTK_SRC", "").strip().lower()
    if not v:
        return DEFAULT_SRC
    return v if _SRC_RE.match(v) else "other"


def _client() -> httpx.Client:
    """One HTTP client per tool call; every request it sends (free, sample, 402, paid retry) carries the source tag."""
    return httpx.Client(timeout=kit.TIMEOUT, transport=TRANSPORT,
                        headers={SRC_HEADER: source(), "User-Agent": f"ftk-mcp-lite/{__version__} (src={source()})"})


def pricing_line(endpoint: str) -> str:
    _, _, price, adds = ENDPOINTS[endpoint]
    return (f"Full data ({adds}): ${price} per call via x402 (USDC on Base, no account; set FTK_BUYER_PRIVATE_KEY and "
            f"mode='paid') or {MONTHLY}. Details: {DOCS_URL}")


def _sample(endpoint: str, params: dict | None, http: httpx.Client) -> dict[str, Any]:
    r = http.get(f"{kit._base()}/v1/sample/{ENDPOINTS[endpoint][1]}", params=params)
    out: dict[str, Any] = {"status": r.status_code, "paid": False, **kit._freshness(r)}
    if r.status_code == 200:
        out["rows"] = r.json()
    else:
        out["error"] = r.text[:500]
    return out


def fetch(endpoint: str, mode: str, params: dict, free_params: dict | None = None, sample_params: dict | None = None) -> dict[str, Any]:
    """Run one call in the requested mode and add `mode`, `source` and the `pricing` line."""
    with _client() as http:
        if mode == "paid":
            out = kit.paid_get(ENDPOINTS[endpoint][0], params, http=http)
            if out.get("status") == 402 and not out.get("paid") and "set FTK_BUYER_PRIVATE_KEY" in (out.get("error") or ""):
                out["error"] = ("payment required and nothing was paid: set FTK_BUYER_PRIVATE_KEY (x402) or FTK_API_KEY "
                                "(monthly key) in this server's env, or call again with mode='free' or mode='sample'")
        elif mode == "sample":
            out = _sample(endpoint, sample_params, http)
            out["note"] = "fixed, outdated sample rows in the paid schema (not live, not your query)"
        else:
            out = kit.free_get(FREE_NAMES[endpoint], free_params if free_params is not None else params, http=http)
            if out["status"] == 402:  # today's free allowance is used up: show the fixed sample instead of nothing
                quote = out.get("quote")
                out = _sample(endpoint, sample_params, http)
                out["note"] = ("free allowance for today used up (resets 00:00 UTC); these are the FIXED sample rows, "
                               "not live data and not your query")
                mode = "sample"
                if quote:
                    out["quote"] = quote
        out = {"mode": mode, "source": source(), **out}
        out["pricing"] = pricing_line(endpoint)
        return out


Mode = Literal["free", "sample", "paid"]


@mcp.tool()
def ftk_btc_edge(mode: Mode = "free", tier: Literal[400, 1500, 5000] = 400, min_edge: float = 0.0, kind: str | None = None,
                 min_hours: float = 6.0) -> dict:
    """Polymarket BTC price-target markets vs. FTK's options-implied probability (p_model, risk-neutral, not a forecast).
    mode=free (default): the 5 nearest-expiry markets with p_model and Polymarket bid/ask/mid, no fill costs or edge
    (20 free calls per IP per UTC day). mode=sample: fixed, outdated rows. mode=paid ($0.50): every open market with the
    cost to buy 400/1500/5000 USDC of YES/NO including fees and edge after fees; tier picks the size for edge/sorting,
    min_edge in probability units (0.02 = 2 cents; -1 = all), kind: terminal_above, terminal_range, touch_up, touch_down.
    Not affiliated with Polymarket or Deribit."""
    params: dict[str, Any] = {"tier": int(tier), "min_edge": max(-1.0, min(float(min_edge), 1.0)), "min_hours": max(0.0, float(min_hours))}
    if kind:
        if kind not in kit.BTC_EDGE_KINDS:
            return {"status": 422, "error": f"kind must be one of {', '.join(kit.BTC_EDGE_KINDS)}", "pricing": pricing_line("btc-edge")}
        params["kind"] = kind
    return fetch("btc-edge", mode, params, free_params={k: v for k, v in params.items() if k != "min_edge"})


@mcp.tool()
def ftk_polymarket_pnl(address: str | None = None, mode: Mode = "free", window: Literal["all", "30d", "7d"] = "30d",
                       limit: int = 10, max_capital: float | None = None, label: str | None = None) -> dict:
    """Polymarket true PnL. With `address` (0x + 40 hex): that wallet's Polymarket-reported PnL next to the true PnL
    (positions with no market price, mostly NegRisk placeholders, counted at 0). Without `address`: wallets ranked by
    PnL after fees over `window` (all uses true PnL). mode=free (default): wallet headline numbers for cached wallets
    (10/day) or the top 10 rows (10/day). mode=sample: one fixed wallet / an old board. mode=paid: wallet $0.25 (adds
    strategy label and PnL split), leaderboard $0.50 (up to 200 rows, max_capital and label filters). Individual traders
    and developers only; not affiliated with Polymarket."""
    if address:
        a = address.strip()
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", a):
            return {"status": 422, "error": "address must be 0x followed by 40 hex characters", "pricing": pricing_line("pm-wallet")}
        out = fetch("pm-wallet", mode, {"address": a})
        if out["mode"] == "sample":
            out["note"] = out.get("note", "") + "; the sample is one fixed example wallet, not the address you asked for"
        return out
    params: dict[str, Any] = {"window": window, "limit": max(1, min(int(limit), 200))}
    if max_capital is not None:
        params["max_capital"] = max_capital
    if label:
        params["label"] = label
    return fetch("pm-leaderboard", mode, params, free_params={**params, "limit": min(params["limit"], 10)})


@mcp.tool()
def ftk_funding_board(mode: Mode = "free", min_vol: float = 1_000_000, limit: int = 20) -> dict:
    """Cross-venue perpetual funding board: per symbol the best venue pair to short/long, annualized funding spread
    now/24h/7d, entry basis, fees, 24h volume and capacity. mode=free (default): top 20 rows from a snapshot at least
    15 minutes old (100 calls per IP per UTC day). mode=sample: fixed illustrative rows (placeholder symbols). mode=paid
    ($0.01): every symbol, live (about 1 minute old). min_vol: minimum 24h USD volume."""
    params = kit._params(min_vol, limit)
    return fetch("funding", mode, params, free_params=kit._params(min_vol, min(int(limit), 20)), sample_params=params)


CALLS = {"btc-edge": lambda: ftk_btc_edge(), "leaderboard": lambda: ftk_polymarket_pnl(limit=5),
         "funding": lambda: ftk_funding_board(limit=5)}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="ftk-mcp-lite", description=__doc__.splitlines()[0])
    ap.add_argument("--src", help="source tag (overrides FTK_SRC), e.g. vibe or condor")
    ap.add_argument("--transport", choices=("stdio", "streamable-http", "sse"), default="stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9300)
    ap.add_argument("--call", choices=sorted(CALLS), help="call one tool once (free tier), print the JSON and exit; no MCP host needed")
    args = ap.parse_args(argv)
    if args.src:
        os.environ["FTK_SRC"] = args.src
    if args.call:
        import json

        print(json.dumps(CALLS[args.call](), indent=2))
        return
    if args.transport != "stdio":
        mcp.settings.host, mcp.settings.port = args.host, args.port
    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
