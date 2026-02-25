# Polymarket Auto Redeemer

A lightweight, automated Python script to continuously check and automatically redeem resolved Polymarket positions using Polymarket's gasless relayers.

## Setup

1. **Install Requirements**
   Ensure you have Python 3.9+ installed. Install the necessary dependencies:
   ```bash
   pip install requests python-dotenv web3 httpx polymarket-apis
   ```

2. **Environment Variables**
   Create a `.env` file in the root directory and populate it with your Polymarket credentials:
   ```env
   # Your wallet private key (used to sign messages)
   POLY_PRIVATE_KEY=your_private_key_here
   
   # Public address of your wallet
   POLY_FUNDER_ADDRESS=your_wallet_address_here
   
   # Polymarket API Credentials (CLOB API keys)
   POLY_BUILDER_API_KEY=your_api_key
   POLY_BUILDER_SECRET=your_api_secret
   POLY_BUILDER_PASSPHRASE=your_api_passphrase
   ```
   *Note: If you don't have CLOB API keys yet, you can generate them on Polymarket's settings page.*

## Usage

Run the script from your terminal, passing in the interval you want it to wait between checks:

```bash
python auto_redeem.py <interval>
```

**Interval Formatting:**
Use `d` for days, `h` for hours, `m` for minutes, and `s` for seconds. You can combine them:
- `python auto_redeem.py 5m` (Every 5 minutes)
- `python auto_redeem.py 1h30m` (Every 1.5 hours)
- `python auto_redeem.py 2d12h` (Every 2.5 days)

## How It Works

### Discovering Redeemable Positions

Each cycle, the script paginates through `GET https://data-api.polymarket.com/positions?user={POLY_FUNDER_ADDRESS}` in batches of 100. It filters for positions where `redeemable` is true and `currentValue > 0`. Positions already redeemed in the current session are skipped (tracked in-memory by `conditionId`; resets on restart).

### Redeeming Winnings

For each redeemable position, the script calls `client.redeem_position()` with the position's `conditionId`, token amounts, and `neg_risk` flag. This signs a redemption payload with your private key and submits it to Polymarket's gasless relayer at `relayer-v2.polymarket.com`, which executes the on-chain transaction and pays gas on your behalf. Neg-risk positions are routed through the `NegRiskAdapter` contract (`0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296`) instead of `ConditionalTokens`. If the relayer returns HTTP 429, the script retries with exponential backoff up to 5 times.

### PatchedGaslessClient

The script subclasses `PolymarketGaslessWeb3Client` to override the RPC endpoint. The default provider from `polymarket-apis` can drop connections on long-running processes, so `PatchedGaslessClient` hardcodes `https://polygon-bor-rpc.publicnode.com` instead.

## Wallet Compatibility

Polymarket uses three account/signature types depending on how you created your account. This script defaults to **Type 1 (Poly Proxy)**, which covers email and social login accounts.

| `signature_type` | Account Type | How You Signed Up |
|---|---|---|
| `1` | Poly Proxy | Email or social login (Google, etc.) |
| `2` | Gnosis Safe | Browser wallet (MetaMask, Rainbow, Coinbase Wallet, etc.) |
| `0` | EOA | Direct on-chain interaction (no proxy) |

### Type 1 — Email / Social Login (default)

No changes needed. The script works out of the box.

### Type 2 — Browser Wallet (MetaMask, etc.)

If you connected a browser wallet to Polymarket, you need to make two changes in `auto_redeem.py`:

1. In the `main()` function, change `signature_type=1` to `signature_type=2`:
   ```python
   client = PatchedGaslessClient(
       private_key=private_key,
       signature_type=2,
       chain_id=137,
   )
   ```

2. In the `PatchedGaslessClient.__init__` method, change:
   ```python
   self.address = self.get_poly_proxy_address()
   ```
   To:
   ```python
   self.address = self.get_safe_proxy_address()
   ```

### Type 0 — Direct EOA

Not supported. The gasless relayer requires a proxy contract (Type 1 or Type 2) to relay transactions through. Direct EOA accounts must pay their own gas and cannot use this script.
