# FTK MCP lite: Polymarket edge, wallet PnL and funding data for Vibe-Trading and Condor

An MCP server with three data tools that trading-agent hosts such as
[Vibe-Trading](https://github.com/HKUDS/Vibe-Trading) and [Condor](https://github.com/hummingbot/condor) do not have
built in. The data comes from the [FTK market data API](https://api.ftkai.io/llms.txt):

| tool | what it returns | free by default | full data |
|---|---|---|---|
| `ftk_btc_edge` | Polymarket BTC price-target markets next to the options-implied probability (`p_model`) | 5 nearest markets, `p_model` and bid/ask/mid, 20 calls/day | every open market, fill cost for 400/1500/5000 USDC, edge after fees: $0.50/call |
| `ftk_polymarket_pnl` | a Polymarket wallet's true PnL (`address=0x...`), or the PnL-after-fees leaderboard (no address) | wallet headline PnL (cached wallets), top 10 rows; 10 calls/day each | strategy breakdown $0.25/call; up to 200 rows with filters $0.50/call |
| `ftk_funding_board` | cross-venue perpetual funding board: best short/long venue pair per symbol, annualized spread now/24h/7d, basis, fees, capacity | top 20 rows, at least 15 min old, 100 calls/day | every symbol, about 1 min old: $0.01/call |

- **Free by default.** Every tool takes `mode`: `free` (default, the API's `?free=1` tier: real data, delayed or
  truncated, a daily allowance per IP), `sample` (fixed old rows in the full schema) or `paid`. When today's free
  allowance is used up, `free` returns the fixed sample and says so. Free and sample calls never pay.
- **Every answer has a `pricing` line** with the price of the full data and the two ways to pay: per call with
  [x402](https://x402.org) (USDC on Base, no account) or a monthly API key ($29 per 30 days for the first 10
  subscribers, then $49).
- **No raw market data.** Only these three derived datasets; no order books, quotes or option prices.
- Built on the [FTK agent kit](https://github.com/0x3f97/ftk-agent-kit) (`ftk-mcp`), which does the HTTP calls, the
  x402 payment and the per-call price cap. MIT licence.

Polymarket data is for individual traders and developers only. FTK is not affiliated with Polymarket or Deribit.
Nothing here is investment advice.

## Quick start (about 3 minutes)

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/). Nothing to sign up for, no key needed.

**1. Install and call a tool once from the shell** (free tier):

```sh
git clone https://github.com/0x3f97/ftk-agent-kit && cd ftk-agent-kit/integrations
uv sync
uv run ftk-mcp-lite --call btc-edge        # or: --call leaderboard, --call funding
```

You get JSON with `"mode": "free"`, `"status": 200`, `free_remaining_today`, the rows, and the `pricing` line.

**2a. Add it to Vibe-Trading.** Put this in `~/.vibe-trading/agent.json` (merge it with any servers you already
have) and replace `/path/to/ftk-mcp-lite` with the absolute path of this directory
([`vibe-trading/agent.json`](vibe-trading/agent.json)):

```json
{
  "mcpServers": {
    "ftk": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/ftk-mcp-lite", "ftk-mcp-lite"],
      "env": { "FTK_SRC": "vibe" },
      "toolTimeout": 60,
      "enabledTools": ["ftk_btc_edge", "ftk_polymarket_pnl", "ftk_funding_board"]
    }
  }
}
```

The agent sees the tools as `mcp_ftk_ftk_btc_edge`, `mcp_ftk_ftk_polymarket_pnl` and `mcp_ftk_ftk_funding_board`:

```sh
vibe-trading run "Use mcp_ftk_ftk_btc_edge and compare Polymarket's price with p_model for the nearest BTC markets"
```

Vibe-Trading can also reach the server over Streamable HTTP: start it with
`uv run ftk-mcp-lite --transport streamable-http --port 9300` and use
`{"type": "streamableHttp", "url": "http://127.0.0.1:9300/mcp"}` as the server entry (set `FTK_SRC=vibe` in the
environment of the process you start).

**2b. Add it to Condor.** Add the `ftk` entry to `mcpServers` in Condor's `.mcp.json` at the root of your Condor
checkout ([`condor/mcp.json`](condor/mcp.json)); keep the entries that are already there:

```json
{
  "mcpServers": {
    "ftk": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--directory", "/path/to/ftk-mcp-lite", "ftk-mcp-lite"],
      "env": { "FTK_SRC": "condor" }
    }
  }
}
```

Condor's ACP agents (Claude Code, Gemini CLI, ...) read `.mcp.json` from the Condor directory. Restart the agent
session after editing. With a newer MCP client (Condor ships `mcp` 2.x) the server's log may show one
`Failed to validate request ... server/discover` message at start-up: the client then falls back to the standard
`initialize` handshake and everything works.

**3. Any other MCP client** (Claude Desktop, Claude Code, Cursor, ...) uses the same stdio command:

```sh
claude mcp add ftk -e FTK_SRC=claude -- uv run --directory "$PWD" ftk-mcp-lite
```

## Full data (optional)

`mode="paid"` calls the full live endpoint. Without credentials it pays nothing and returns the 402 price quote.
To pay, set one of these in the server's `env` block (the host starts the server, so a shell `export` does not reach it):

| variable | meaning |
|---|---|
| `FTK_BUYER_PRIVATE_KEY` | key of a **dedicated, low-balance** wallet with a little USDC on Base; the server signs an x402 payment per call |
| `FTK_MAX_PRICE_USD` | refuse any single payment above this (default `0.50`, enough for every tool) |
| `FTK_EXPECTED_PAY_TO` | optional: refuse to pay any other recipient |
| `FTK_API_KEY` | monthly-plan key instead of per-call payment (see [llms.txt](https://api.ftkai.io/llms.txt), "Monthly plan") |

Errors (4xx/5xx, including a stale snapshot) are not charged. Details: <https://api.ftkai.io/llms.txt>.

## Source tag

Every request carries the header `X-FTK-Src` (from `FTK_SRC` or `--src`; default `mcp-lite`), so FTK can count free
and paid calls per host. It contains only that short label (lower-case letters, digits, `_`, `-`, `.`, at most 32
characters); nothing about you, your wallet or your queries is added.

## Command line

```
ftk-mcp-lite [--src TAG] [--transport stdio|streamable-http|sse] [--host 127.0.0.1] [--port 9300] [--call TOOL]
```

## Test

```sh
uv sync
uv run pytest            # no network, no money: fake API responses and a local stand-in API
```

- `tests/test_tools.py`: tool inputs and outputs against fake API responses: free tier by default, fallback to the
  sample, sample mode, paid mode (quote only, monthly key, price cap), the source tag on every request, the pricing line,
  only three tools exposed.
- `tests/test_stdio.py`: starts the server over stdio as a host would and calls a tool against a local stand-in API.
- `tests/test_configs.py`: the two config snippets and the skill file.

`verify/` holds the scripts that mounted the server in real Vibe-Trading and Condor installs (no LLM key needed) and
their output (`verify/output/`).

## Files

| path | what |
|---|---|
| `src/ftk_mcp_lite/server.py` | the MCP server (one file) |
| `vibe-trading/agent.json`, `condor/mcp.json` | config snippets |
| `skill/ftk-trading-data/SKILL.md` | skill file for skill registries (ClawHub, OpenSpace) |
| `verify/` | mount checks for Vibe-Trading and Condor, with output |
| `tests/` | tests |
| `LICENSE` | MIT |
