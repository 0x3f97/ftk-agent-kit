"""Example agent: find Polymarket BTC markets that are mispriced against the options market.

It starts the ftk-mcp server over stdio, exactly as Claude Desktop / Claude Code would, and calls its tools:

  1. ftk_sample  (free)  - check the response schema before spending anything
  2. ftk_pm_btc_edge     - $0.50 via x402, paid by the MCP server from FTK_BUYER_PRIVATE_KEY
  3. prints the markets whose edge after fees is at least --min-edge, best first

Without FTK_BUYER_PRIVATE_KEY nothing is signed: step 2 prints the price quote instead.

    uv run python examples/btc_edge_agent.py                    # dry run: sample + quote
    FTK_BUYER_PRIVATE_KEY=0x... uv run python examples/btc_edge_agent.py --min-edge 0.02 --tier 1500

A positive edge is a gap between two prices, not a promise of profit. Not investment advice.
"""
import argparse
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _data(result) -> dict:
    return result.structuredContent or json.loads(result.content[0].text)


def _rows(payload) -> list[dict]:
    return payload.get("rows", []) if isinstance(payload, dict) else payload or []


async def run(tier: int, min_edge: float, top: int) -> int:
    server = StdioServerParameters(command=sys.executable, args=["-m", "ftk_mcp.server"], env=dict(os.environ))
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            sample = _data(await session.call_tool("ftk_sample", {"endpoint": "polymarket-btc-edge"}))
            fields = sorted(_rows(sample["rows"])[0]) if _rows(sample["rows"]) else []
            print(f"schema check (free sample): {len(fields)} fields per market, e.g. {', '.join(fields[:6])}")

            live = _data(await session.call_tool("ftk_pm_btc_edge", {"tier": tier, "min_edge": min_edge}))
            if live["status"] == 402:
                q = live.get("quote", {})
                print(f"not paid: {live.get('error')}\nprice: {q.get('price_usdc')} USDC on {q.get('network')} to {q.get('payTo')}")
                return 0
            if live["status"] != 200:
                print(f"error {live['status']}: {live.get('error')} (not charged)")
                return 1
            print(f"paid {live['quote']['price_usdc']} USDC, settlement {live.get('transaction')}, data age {live.get('age_seconds')} s")
            rows = sorted((r for r in _rows(live["rows"]) if (r.get("edge") or 0) >= min_edge), key=lambda r: r.get("edge") or 0, reverse=True)[:top]
            if not rows:
                print(f"no market with edge >= {min_edge} at the {tier} USDC tier")
            for r in rows:
                print(f"{r.get('edge', 0):+.3f}  {r.get('side', '?'):3}  model {r.get('p_model')}  ask {r.get('pm_ask')}  {r.get('question')}")
            return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tier", type=int, choices=(400, 1500, 5000), default=400, help="USDC size used to price the fill")
    ap.add_argument("--min-edge", type=float, default=0.02, help="minimum edge after fees, probability units (0.02 = 2 cents)")
    ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args()
    return asyncio.run(run(a.tier, a.min_edge, a.top))


if __name__ == "__main__":
    raise SystemExit(main())
