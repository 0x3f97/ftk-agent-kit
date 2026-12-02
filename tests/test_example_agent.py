"""The example agent runs end to end against the local stand-in API: dry run (quote only) and a paid run."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_facilitator import FakeFacilitator  # noqa: E402
from local_api import LocalServer, build_app  # noqa: E402

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "btc_edge_agent.py"


@pytest.fixture
def local():
    fac = FakeFacilitator()
    with LocalServer(build_app(fac)) as srv:
        yield srv, fac


def run_example(base, extra_env, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("FTK_")}
    env.update({"FTK_API_BASE": base, **extra_env})
    return subprocess.run([sys.executable, str(EXAMPLE), *args], env=env, capture_output=True, text=True, timeout=60)


def test_dry_run_prints_quote_and_pays_nothing(local):
    srv, fac = local
    p = run_example(srv.base, {})
    assert p.returncode == 0, p.stderr
    assert "schema check (free sample)" in p.stdout and "price: 0.5 USDC on eip155:8453" in p.stdout
    assert fac.verified == [] and fac.settled == []


def test_paid_run_prints_markets_above_min_edge(local):
    from eth_account import Account

    srv, fac = local
    buyer = Account.create()
    p = run_example(srv.base, {"FTK_BUYER_PRIVATE_KEY": buyer.key.hex()}, "--min-edge", "0.02")
    assert p.returncode == 0, p.stderr
    assert "paid 0.5 USDC, settlement 0x" in p.stdout
    assert "+0.030  YES" in p.stdout and "Will Bitcoin reach $150,000" in p.stdout
    assert "dip to $40,000" not in p.stdout  # edge -0.01 is below --min-edge
    assert fac.settled == [buyer.address]
