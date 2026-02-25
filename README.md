# Polymarket Auto Redeemer

A lightweight, automated Python script to continuously check and automatically redeem resolved Polymarket positions using Polymarket's gasless relayers.

## Features
- **Hands-free**: Runs continuously on a loop and automatically redeems positions as soon as they resolve and become redeemable.
- **Gasless**: Utilizes Polymarket's native gasless API (`PolymarketGaslessWeb3Client`) to sign and relay transactions without spending your own MATIC/POL for gas.
- **Robust RPC**: Uses a hardcoded, highly available Polygon RPC endpoint (`https://polygon-bor-rpc.publicnode.com`) to avoid common connection drops.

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

## Architecture & How It Works

1. **Initialization Flow**: On startup, the script instantiates a `PatchedGaslessClient`. This client is a subclass of `PolymarketGaslessWeb3Client` modified slightly to inject a reliable Polygon RPC rather than relying on defaults, to avoid connection timeouts for long-running processes.
2. **Scanning for Positions**: On each cycle, the script fetches your open positions from the Polymarket Data API (`https://data-api.polymarket.com/positions`), filtering for positions that are marked `redeemable` and have a `currentValue` greater than 0.
3. **Execution**: For each redeemable position found, the script generates a payload and signs it with your `POLY_PRIVATE_KEY` using the gasless relayer infrastructure. 
4. **Retry Loop**: If Polymarket rate limits the request (HTTP 429), the script employs an exponential backoff retry mechanism (up to 5 attempts) to guarantee exactly-once delivery.
5. **Sleep**: After processing all current positions, the script sleeps for the given interval and repeats.

## Note for Non-Proxy Wallet Users

By default, Polymarket accounts created via email/social logins or funded via an interface typically use a **Proxy Wallet** (Safe/Gnosis proxy) to hold funds and interact with the exchange. 

This script is natively configured to work for these proxy setups, deriving your proxy address from the Factory contract securely on-chain.

**If you are strictly using a standard Externally Owned Account (EOA) (i.e., you do not use a Polymarket Proxy Wallet and hold assets directly on your main address):**
You will need to slightly modify `auto_redeem.py`. 

Open `auto_redeem.py`, locate the `PatchedGaslessClient` class constructor (`__init__`), and change:
```python
self.address = self.get_poly_proxy_address()
```
To:
```python
self.address = self.account.address
```
This ensures the client signs and attributes redemptions directly to your EOA rather than attempting to route through a non-existent proxy contract.
