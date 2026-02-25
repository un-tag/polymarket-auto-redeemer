"""Auto-redeem resolved Polymarket positions on a configurable interval.

Usage: python auto_redeem.py <interval>
  interval format: 0d0h0m0s (each component optional, at least one required)
  examples: 5m  1h30m  2d12h  45s  1d0h5m0s
"""

import sys
import os
import re
import time
from datetime import datetime

import requests
from dotenv import load_dotenv
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware
from polymarket_apis import PolymarketGaslessWeb3Client
from polymarket_apis.types.clob_types import ApiCreds

load_dotenv()


# ── Interval parsing ────────────────────────────────────────────────

def parse_interval(s: str) -> int:
    """Parse a duration string like '1d2h30m10s' into total seconds."""
    pattern = re.fullmatch(
        r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", s.strip().lower()
    )
    if not pattern or not any(pattern.groups()):
        raise SystemExit(
            f"Invalid interval '{s}'. Use format like 5m, 1h30m, 2d12h, 45s"
        )
    d, h, m, sec = (int(g) if g else 0 for g in pattern.groups())
    total = d * 86400 + h * 3600 + m * 60 + sec
    if total <= 0:
        raise SystemExit("Interval must be greater than 0")
    return total


def format_interval(seconds: int) -> str:
    """Format seconds into a human-readable duration."""
    parts = []
    if seconds >= 86400:
        parts.append(f"{seconds // 86400}d")
        seconds %= 86400
    if seconds >= 3600:
        parts.append(f"{seconds // 3600}h")
        seconds %= 3600
    if seconds >= 60:
        parts.append(f"{seconds // 60}m")
        seconds %= 60
    if seconds > 0 or not parts:
        parts.append(f"{seconds}s")
    return "".join(parts)


# ── Validate args and env ───────────────────────────────────────────

if len(sys.argv) < 2:
    raise SystemExit("Usage: python auto_redeem.py <interval>\n  e.g. python auto_redeem.py 5m")

interval_seconds = parse_interval(sys.argv[1])

private_key = os.getenv("POLY_PRIVATE_KEY")
funder = os.getenv("POLY_FUNDER_ADDRESS")
if not private_key or not funder:
    raise SystemExit("POLY_PRIVATE_KEY and POLY_FUNDER_ADDRESS must be set in .env")

for var in ("POLY_BUILDER_API_KEY", "POLY_BUILDER_SECRET", "POLY_BUILDER_PASSPHRASE"):
    if not os.getenv(var):
        raise SystemExit(f"{var} must be set in .env")


# ── Patched gasless client (working RPC) ────────────────────────────

class PatchedGaslessClient(PolymarketGaslessWeb3Client):
    def __init__(self, private_key, signature_type, chain_id):
        import httpx
        from polymarket_apis.clients.web3_client import (
            _load_abi,
            get_contract_config,
            Signer,
        )

        self.client = httpx.Client(http2=True, timeout=30.0)

        RPC = "https://polygon-bor-rpc.publicnode.com"
        self.w3 = Web3(Web3.HTTPProvider(RPC))
        self.w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)

        self.account = self.w3.eth.account.from_key(private_key)
        self.signature_type = signature_type
        self.config = get_contract_config(chain_id, neg_risk=False)
        self.neg_risk_config = get_contract_config(chain_id, neg_risk=True)
        self.chain_id = chain_id

        self.usdc_address = Web3.to_checksum_address(self.config.collateral)
        self.conditional_tokens_address = Web3.to_checksum_address(
            self.config.conditional_tokens
        )
        self.conditional_tokens = self.w3.eth.contract(
            address=self.conditional_tokens_address,
            abi=_load_abi("ConditionalTokens"),
        )
        self.exchange_address = Web3.to_checksum_address(self.config.exchange)
        self.exchange = self.w3.eth.contract(
            address=self.exchange_address, abi=_load_abi("CTFExchange")
        )
        self.neg_risk_adapter_address = Web3.to_checksum_address(
            "0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296"
        )
        self.neg_risk_adapter = self.w3.eth.contract(
            address=self.neg_risk_adapter_address,
            abi=_load_abi("NegRiskAdapter"),
        )
        self.proxy_factory_address = Web3.to_checksum_address(
            "0xaB45c5A4B0c941a2F231C04C3f49182e1A254052"
        )
        self.proxy_factory = self.w3.eth.contract(
            address=self.proxy_factory_address,
            abi=_load_abi("ProxyWalletFactory"),
        )

        self.address = self.get_poly_proxy_address()

        self.signer = Signer(private_key=private_key, chain_id=chain_id)
        self.relay_url = "https://relayer-v2.polymarket.com"
        self.relay_hub = "0xD216153c06E857cD7f72665E0aF1d7D82172F494"
        self.relay_address = "0x7db63fe6d62eb73fb01f8009416f4c2bb4fbda6a"
        self.builder_creds = ApiCreds(
            key=os.getenv("POLY_BUILDER_API_KEY"),
            secret=os.getenv("POLY_BUILDER_SECRET"),
            passphrase=os.getenv("POLY_BUILDER_PASSPHRASE"),
        )


# ── Find redeemable positions ──────────────────────────────────────

def find_redeemable() -> list[dict]:
    """Fetch all redeemable positions with value > 0 from the Data API."""
    all_positions = []
    offset = 0
    limit = 100

    while True:
        resp = requests.get(
            "https://data-api.polymarket.com/positions",
            params={"user": funder, "offset": offset, "limit": limit},
        )
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        all_positions.extend(batch)
        if len(batch) < limit:
            break
        offset += limit

    return [
        p for p in all_positions
        if p.get("redeemable") and float(p.get("currentValue", 0)) > 0
    ]


# ── Redeem a single position ───────────────────────────────────────

def redeem(client: PatchedGaslessClient, position: dict) -> bool:
    """Attempt to redeem a single position. Returns True on success."""
    condition_id = position["conditionId"]
    title = position.get("title", "?")
    outcome = position.get("outcome", "?")
    size = float(position.get("size", 0))
    value = float(position.get("currentValue", 0))
    neg_risk = position.get("negRisk", False)
    outcome_index = int(position.get("outcomeIndex", 0))

    print(f"  Redeeming: {title}")
    print(f"    Outcome: {outcome} | Size: {size} | Value: ${value:.2f} | Neg risk: {neg_risk}")

    amounts = [0, 0]
    amounts[outcome_index] = size

    for attempt in range(5):
        try:
            result = client.redeem_position(
                condition_id=condition_id,
                amounts=amounts,
                neg_risk=neg_risk,
            )
            print(f"    Redeemed! Result: {result}")
            return True
        except Exception as e:
            if "429" in str(e) and attempt < 4:
                wait = 2 ** attempt
                print(f"    Rate limited, retrying in {wait}s...")
                time.sleep(wait)
            else:
                print(f"    Failed: {e}")
                return False
    return False


# ── Main loop ───────────────────────────────────────────────────────

def main():
    print(f"Initializing client...")
    client = PatchedGaslessClient(
        private_key=private_key,
        signature_type=1,
        chain_id=137,
    )
    print(f"EOA:   {client.account.address}")
    print(f"Proxy: {client.address}")
    print(f"Interval: {format_interval(interval_seconds)}")
    print()

    redeemed_ids: set[str] = set()
    cycle = 0

    while True:
        cycle += 1
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{now}] Cycle {cycle}: scanning for redeemable positions...")

        try:
            positions = find_redeemable()
        except Exception as e:
            print(f"  Error fetching positions: {e}")
            print(f"  Sleeping {format_interval(interval_seconds)}...")
            time.sleep(interval_seconds)
            continue

        # Filter out already-redeemed this session
        new_positions = [p for p in positions if p["conditionId"] not in redeemed_ids]

        if not new_positions:
            print(f"  No new redeemable positions found.")
        else:
            print(f"  Found {len(new_positions)} redeemable position(s).")
            for pos in new_positions:
                success = redeem(client, pos)
                if success:
                    redeemed_ids.add(pos["conditionId"])

        print(f"  Sleeping {format_interval(interval_seconds)}...\n")
        time.sleep(interval_seconds)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nStopped by user.")
        sys.exit(0)
