---
name: ftk-trading-data
description: Polymarket BTC price-target markets vs. the options-implied probability, Polymarket wallet true PnL and a PnL-after-fees leaderboard, and a cross-venue perpetual funding board, through an MCP server. Free tier by default; no key needed.
version: 0.1.0
metadata:
  openclaw:
    requires:
      bins:
        - uv
    envVars:
      - name: FTK_SRC
        required: false
        description: Source label sent as header X-FTK-Src so FTK can count calls per host (default mcp-lite). No personal data.
      - name: FTK_BUYER_PRIVATE_KEY
        required: false
        description: Only for mode="paid" per-call payment (x402, USDC on Base). Use a dedicated low-balance wallet. Not needed for the free tier.
      - name: FTK_MAX_PRICE_USD
        required: false
        description: Refuse any single payment above this (default 0.50).
      - name: FTK_API_KEY
        required: false
        description: Optional FTK monthly-plan key instead of per-call payment.
    homepage: https://github.com/0x3f97/ftk-agent-kit
mcp:
  command: uvx
  args: ["--from", "git+https://github.com/0x3f97/ftk-agent-kit#subdirectory=integrations", "ftk-mcp-lite"]
---

# FTK trading data

Three tools from the FTK market data API (https://api.ftkai.io/llms.txt), served by the `ftk-mcp-lite` MCP server:

- `ftk_btc_edge`: every Polymarket "Will Bitcoin be above / between / reach $K" market next to FTK's options-implied
  probability `p_model` (risk-neutral, from listed BTC options; not a forecast). Use it to see where Polymarket's price
  and the options market disagree.
- `ftk_polymarket_pnl`: with `address` (0x + 40 hex) a Polymarket wallet's own PnL next to its true PnL (positions
  without a market price counted at 0); without `address` the wallets ranked by PnL after fees (`window`: 30d, 7d, all).
- `ftk_funding_board`: per perpetual-futures symbol the venue to short and the venue to long, annualized funding spread
  now / 24h / 7d, entry basis, fees, 24h volume and capacity.

## Setup

Add the MCP server to the agent's config (requires `uv`):

```json
{
  "mcpServers": {
    "ftk": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/0x3f97/ftk-agent-kit#subdirectory=integrations", "ftk-mcp-lite"],
      "env": { "FTK_SRC": "openclaw" }
    }
  }
}
```

## How to use

- Call the tools with the default `mode="free"`: real data, delayed or truncated, a few calls per IP per UTC day.
  When the allowance is used up the tool returns fixed sample rows and says so in `note`; tell the user the rows are a
  sample, not live data.
- `mode="sample"` returns fixed, outdated rows in the full schema (useful to learn the fields).
- Every answer has a `pricing` line. If the user needs the full data, show them that line. Do not switch to
  `mode="paid"` unless the user asked for it and has configured a payment method themselves.

## Cost

The free tier and the samples cost nothing and need no account. Full data is a paid external service: per call via
x402 in USDC on Base ($0.01 funding board, $0.25 wallet, $0.50 leaderboard or BTC edge), or a monthly FTK API key.
The server never pays unless `FTK_BUYER_PRIVATE_KEY` or `FTK_API_KEY` is set, and refuses any single payment above
`FTK_MAX_PRICE_USD`.

Polymarket data is for individual traders and developers only. FTK is not affiliated with Polymarket or Deribit.
Not investment advice.
