"""A local, offline x402 facilitator for tests.

It does what a real facilitator checks before settling an `exact` EVM payment, minus the chain:
the EIP-3009 TransferWithAuthorization signature must recover to `authorization.from`, and the
recipient, amount, asset domain and validity window must match the payment requirements.
`settle` never touches a chain; it returns a fake transaction hash and records the payment.
"""
from __future__ import annotations

import time

from eth_account import Account
from eth_account.messages import encode_typed_data

EIP3009_TYPES = {
    "TransferWithAuthorization": [
        {"name": "from", "type": "address"},
        {"name": "to", "type": "address"},
        {"name": "value", "type": "uint256"},
        {"name": "validAfter", "type": "uint256"},
        {"name": "validBefore", "type": "uint256"},
        {"name": "nonce", "type": "bytes32"},
    ]
}


def check_authorization(payload: dict, requirements) -> str | None:
    """Return why this payment is invalid, or None if the signature and terms check out."""
    auth = payload.get("authorization") or {}
    try:
        chain_id = int(str(requirements.network).split(":")[1])
        extra = requirements.extra or {}
        msg = encode_typed_data(
            domain_data={"name": extra.get("name"), "version": extra.get("version"), "chainId": chain_id,
                         "verifyingContract": requirements.asset},
            message_types=EIP3009_TYPES,
            message_data={"from": auth["from"], "to": auth["to"], "value": int(auth["value"]),
                          "validAfter": int(auth["validAfter"]), "validBefore": int(auth["validBefore"]),
                          "nonce": bytes.fromhex(auth["nonce"].removeprefix("0x"))},
        )
        signer = Account.recover_message(msg, signature=payload["signature"])
    except Exception as e:  # noqa: BLE001
        return f"bad payload: {e!r}"
    if signer.lower() != auth["from"].lower():
        return "signature does not match authorization.from"
    if auth["to"].lower() != requirements.pay_to.lower():
        return "wrong recipient"
    if int(auth["value"]) != int(requirements.amount):
        return "wrong amount"
    now = int(time.time())
    if not int(auth["validAfter"]) <= now < int(auth["validBefore"]):
        return "outside validity window"
    return None


class FakeFacilitator:
    """Duck-typed facilitator client for x402ResourceServer (get_supported / verify / settle)."""

    def __init__(self, network: str = "eip155:8453"):
        self.network = network
        self.verified: list[str] = []
        self.rejected: list[str] = []
        self.settled: list[str] = []
        self._nonces: set[str] = set()

    def get_supported(self):
        from x402.schemas import SupportedKind, SupportedResponse
        return SupportedResponse(kinds=[SupportedKind(x402_version=2, scheme="exact", network=self.network)])

    async def verify(self, payload, requirements):
        from x402.schemas import VerifyResponse
        inner = payload.payload or {}
        reason = check_authorization(inner, requirements)
        if reason is None and inner["authorization"]["nonce"] in self._nonces:
            reason = "nonce already used"
        if reason:
            self.rejected.append(reason)
            return VerifyResponse(is_valid=False, invalid_reason=reason)
        payer = inner["authorization"]["from"]
        self.verified.append(payer)
        return VerifyResponse(is_valid=True, payer=payer)

    async def settle(self, payload, requirements):
        from x402.schemas import SettleResponse
        auth = (payload.payload or {})["authorization"]
        self._nonces.add(auth["nonce"])
        self.settled.append(auth["from"])
        return SettleResponse(success=True, transaction="0x" + f"{len(self.settled):064x}", network=requirements.network,
                              payer=auth["from"])
