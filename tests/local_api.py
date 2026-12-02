"""A small stand-in for the FTK API, for tests only.

Same paths and prices as the real /v1 endpoints, guarded by the real x402 FastAPI middleware
(`x402.http.middleware.fastapi.payment_middleware` + `ExactEvmServerScheme`), with the offline
FakeFacilitator instead of a network facilitator. Rows are canned. Served by uvicorn on 127.0.0.1.
"""

import socket
import threading
import time

PAY_TO = "0x00000000000000000000000000000000000000F7"
NETWORK = "eip155:8453"

PRICES = {  # path -> USD per call, as on api.ftkai.io
    "/v1/funding": "0.01",
    "/v1/spreads": "0.01",
    "/v1/polymarket/wallet": "0.25",
    "/v1/polymarket/leaderboard": "0.50",
    "/v1/polymarket/btc-edge": "0.50",
}

ROWS = {
    "/v1/funding": [{"sym": "SAMPLEA", "short": "venue_x", "long": "venue_y", "apr_now": 0.12}],
    "/v1/spreads": [{"sym": "SAMPLEA", "bid_venue": "venue_x", "ask_venue": "venue_y", "net_bp": 3.1}],
    "/v1/polymarket/wallet": {"address": None, "pnl": 1234.5, "true_pnl": 1100.0, "label": "directional"},
    "/v1/polymarket/leaderboard": {"rows": [{"rank": 1, "address": "0x" + "ab" * 20, "pnl_after_fees": 5000.0}]},
    "/v1/polymarket/btc-edge": {"tier": 400, "rows": [
        {"question": "Will Bitcoin reach $150,000 by December 31, 2026?", "kind": "touch_up", "hours_to_end": 700.0,
         "p_model": 0.21, "pm_ask": 0.17, "side": "YES", "edge": 0.03},
        {"question": "Will Bitcoin dip to $40,000 by December 31, 2026?", "kind": "touch_down", "hours_to_end": 700.0,
         "p_model": 0.05, "pm_ask": 0.06, "side": "NO", "edge": -0.01}]},
}


def build_app(facilitator):
    from fastapi import FastAPI, Request
    from x402.http import PaymentOption
    from x402.http.middleware.fastapi import payment_middleware
    from x402.http.types import RouteConfig
    from x402.mechanisms.evm.exact import ExactEvmServerScheme
    from x402.server import x402ResourceServer

    server = x402ResourceServer(facilitator)
    server.register(NETWORK, ExactEvmServerScheme())
    routes = {f"GET {p}": RouteConfig(accepts=PaymentOption(scheme="exact", pay_to=PAY_TO, price=f"${usd}", network=NETWORK),
                                       resource=f"http://localhost{p}", mime_type="application/json", description=p)
              for p, usd in PRICES.items()}
    middleware = payment_middleware(routes, server, sync_facilitator_on_start=False)
    server.initialize()

    app = FastAPI()
    app.state.calls = []

    @app.middleware("http")
    async def x402(request: Request, call_next):
        return await middleware(request, call_next)

    def handler(path):
        async def h(request: Request):
            app.state.calls.append((path, dict(request.query_params)))
            rows = ROWS[path]
            if path == "/v1/polymarket/wallet":
                rows = {**rows, "address": request.query_params.get("address")}
            from fastapi.responses import JSONResponse
            return JSONResponse(rows, headers={"x-ftk-as-of": str(int(time.time())), "x-ftk-age-seconds": "1"})
        return h

    for p in PRICES:
        app.add_api_route(p, handler(p), methods=["GET"])

    @app.get("/v1/sample/{endpoint}")
    async def sample(endpoint: str):
        from fastapi.responses import JSONResponse
        path = {"funding": "/v1/funding", "spreads": "/v1/spreads", "polymarket-btc-edge": "/v1/polymarket/btc-edge",
                "polymarket-leaderboard": "/v1/polymarket/leaderboard"}.get(endpoint)
        if path is None:
            return JSONResponse({"error": "unknown sample"}, status_code=404)
        return JSONResponse(ROWS[path], headers={"x-ftk-sample": "fixed"})

    @app.get("/llms.txt")
    async def llms():
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse("# FTK Market Data API (local stand-in)\n")

    return app


class LocalServer:
    """Run an ASGI app with uvicorn in a background thread on a free loopback port."""

    def __init__(self, app):
        import uvicorn
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning", lifespan="on"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        deadline = time.time() + 20
        while not self.server.started:
            if time.time() > deadline or not self.thread.is_alive():
                raise RuntimeError("local API did not start")
            time.sleep(0.05)
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=10)
