import os
import asyncio
from datetime import datetime, timezone
from metaapi_cloud_sdk import MetaApi

# Safely loaded from cloud environment variables (never hardcoded!)
META_API_TOKEN = os.getenv("META_API_TOKEN", "").strip()
META_ACCOUNT_ID = os.getenv("META_ACCOUNT_ID", "").strip()
SYMBOL = os.getenv("TRADE_SYMBOL", "XAUUSD").strip()
LOT_SIZE = float(os.getenv("LOT_SIZE", "0.01"))
MAX_DAILY_LOSS = float(os.getenv("MAX_DAILY_LOSS", "20.0"))
SL_POINTS = float(os.getenv("SL_POINTS", "3.0"))   # $3.00 stop loss on Gold
TP_POINTS = float(os.getenv("TP_POINTS", "6.0"))   # $6.00 take profit (1:2 R:R)

def calculate_ema(prices, period):
    k = 2 / (period + 1)
    ema = prices[0]
    for price in prices[1:]:
        ema = price * k + ema * (1 - k)
    return ema

def calculate_rsi(prices, period=14):
    if len(prices) <= period:
        return 50.0
    gains, losses = [], []
    for i in range(-period, 0):
        diff = prices[i] - prices[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))

async def run_tywintrades_bot():
    if not META_API_TOKEN or not META_ACCOUNT_ID:
        print("ERROR: Missing META_API_TOKEN or META_ACCOUNT_ID environment variables.")
        return

    api = MetaApi(META_API_TOKEN)
    account = await api.metatrader_account_api.get_account(META_ACCOUNT_ID)

    if account.state != "DEPLOYED":
        print("Deploying HFM MT5 cloud bridge...")
        await account.deploy()

    print("Connecting to HFM Kenya MT5 server...")
    await account.wait_connected()
    connection = account.get_rpc_connection()
    await connection.connect()
    await connection.wait_synchronized()

    info = await connection.get_account_information()
    start_balance = info["balance"]
    print(f"CONNECTED | Account: {info['login']} | Server: {info['server']} | Balance: ${start_balance:.2f}")

    while True:
        try:
            now = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
            info = await connection.get_account_information()
            equity = info["equity"]

            # Daily Drawdown Kill-Switch
            if (start_balance - equity) >= MAX_DAILY_LOSS:
                print(f"[{now}] KILL-SWITCH TRIGGERED: Daily loss limit (${MAX_DAILY_LOSS}) reached. Bot stopped.")
                break

            positions = await connection.get_positions()
            open_on_symbol = [p for p in positions if p["symbol"] == SYMBOL]

            # Pull last 35 M15 candles from HFM
            candles = await account.get_historical_candles(SYMBOL, "15m", limit=35)
            if not candles or len(candles) < 25:
                print(f"[{now}] Waiting for sufficient {SYMBOL} candles...")
                await asyncio.sleep(60)
                continue

            closes = [c["close"] for c in candles]
            price = closes[-1]
            ema_fast = calculate_ema(closes[-9:], 9)
            ema_slow = calculate_ema(closes[-21:], 21)
            rsi = calculate_rsi(closes, 14)

            print(f"[{now}] {SYMBOL}: {price:.2f} | EMA9: {ema_fast:.2f} | EMA21: {ema_slow:.2f} | RSI: {rsi:.1f} | Open: {len(open_on_symbol)}")

            # Only open a trade if no position is currently open on SYMBOL
            if len(open_on_symbol) == 0:
                if ema_fast > ema_slow and closes[-2] <= ema_slow and 50 < rsi < 70:
                    sl = round(price - SL_POINTS, 2)
                    tp = round(price + TP_POINTS, 2)
                    print(f"[{now}] BUY {SYMBOL} | Lot: {LOT_SIZE} | SL: {sl} | TP: {tp}")
                    await connection.create_market_buy_order(SYMBOL, LOT_SIZE, sl, tp, {"comment": "Tywintrades Auto"})

                elif ema_fast < ema_slow and closes[-2] >= ema_slow and 30 < rsi < 50:
                    sl = round(price + SL_POINTS, 2)
                    tp = round(price - TP_POINTS, 2)
                    print(f"[{now}] SELL {SYMBOL} | Lot: {LOT_SIZE} | SL: {sl} | TP: {tp}")
                    await connection.create_market_sell_order(SYMBOL, LOT_SIZE, sl, tp, {"comment": "Tywintrades Auto"})

        except Exception as err:
            print(f"Scan error: {err}")

        await asyncio.sleep(60)

if __name__ == "__main__":
    asyncio.run(run_tywintrades_bot())
