import csv
import json
import math
import os
import time
import warnings
from datetime import datetime

import pandas as pd
import requests
import yfinance as yf

warnings.filterwarnings("ignore")

# =====================================================================
# PAPER TRADING CONFIGURATION
# =====================================================================
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

STARTING_CAPITAL = 100000.0   # ₹1,00,000 virtual capital
RISK_PER_TRADE_PCT = 0.02     # 2% risk per trade
CAP_PER_TRADE_PCT = 0.20      # 20% max capital per trade
ATR_MULTIPLIER = 3.0          # 3x ATR trailing stop
MAX_POSITIONS = 10
PORTFOLIO_FILE = "paper_portfolio.json"
TRADE_HISTORY_FILE = "trade_history.csv"

CSV_HEADERS = [
    "Stock", "Buy Date", "Buy Price", "Quantity", "Total Invested",
    "Sell Date", "Sell Price", "PnL %", "Rupee Profit", "Exit Reason"
]

# Full Midcap Universe (PEL, ZOMATO, and GMRINFRA excluded due to Yahoo 404/delisted errors)
TICKERS = [
    "ABFRL", "AUBANK", "AARTIIND", "ABCAPITAL", "ADANIPOWER", "APOLLOTYRE", "ASHOKLEY", "ASTRAL",
    "BALKRISIND", "BALRAMCHIN", "BANKBARODA", "BANKINDIA", "BATAINDIA", "BEL", "BHARATFORG", "BHEL",
    "BIOCON", "BOSCHLTD", "CANBK", "CHOLAFIN", "COFORGE", "CONCOR", "COROMANDEL", "CROMPTON",
    "CUMMINSIND", "DALBHARAT", "DEEPAKNTR", "DELHIVERY", "DEVYANI", "DIXON", "ESCORTS", "FEDERALBNK",
    "FORTIS", "GODREJIND", "GODREJPROP", "GUJGASLTD", "HAL", "HAPPSTMNDS", "HAVELLS",
    "HINDPETRO", "IDEA", "IDFCFIRSTB", "IGL", "INDHOTEL", "INDIAMART", "INDIGO", "IPCALAB", "IRCTC",
    "IRFC", "JINDALSTEL", "JUBLFOOD", "KALYANKJIL", "L&TFH", "LALPATHLAB", "LAURUSLABS", "LICHSGFIN",
    "LUPIN", "M&MFIN", "MACROTECH", "MANAPPURAM", "MARICO", "MAXHEALTH", "MAZDOCK", "METROPOLIS",
    "MFSL", "MGL", "MOTILALOFS", "MRF", "MUTHOOTFIN", "NATIONALUM", "NAUKRI", "NAVINFLUOR", "NHPC",
    "NMDC", "NYKAA", "OBEROIRLTY", "OFSS", "OIL", "PAGEIND", "PAYTM", "PERSISTENT",
    "PETRONET", "PFC", "PHOENIXLTD", "PIIND", "POLYCAB", "POONAWALLA", "PRESTIGE", "PVRINOX", "RADICO",
    "RECLTD", "RVNL", "SAIL", "SBICARD", "SHREECEM", "SHRIRAMFIN", "SIEMENS", "SONACOMS", "SRF",
    "SUNDARMFIN", "SUNTV", "SUPREMEIND", "SUZLON", "SYNGENE", "TATACHEM", "TATACOMM", "TATAELXSI",
    "TATAPOWER", "TRENT", "TVSMOTOR", "UBL", "UCOBANK", "ULTRACEMCO", "UNIONBANK", "UPL", "VOLTAS",
    "WHIRLPOOL", "YESBANK", "ZYDUSLIFE", "CDSL", "BSE", "MCX", "IEX", "CAMS",
    "UTIAMC", "ANGELONE", "KFINTECH", "APTUS", "AAVAS", "CANFINHOME", "CREDITACC",
    "EQUITASBNK", "UJJIVANSFB", "MAHABANK", "INDIANB", "IOB", "CENTRALBK", "PSB"
]


def send_telegram_alert(message: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram secrets missing. Skipping alert.")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "Markdown",
    }
    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.status_code != 200:
            print(f"Telegram API error {resp.status_code}: {resp.text}")
    except Exception as exc:
        print(f"Telegram send failed: {exc}")


def load_portfolio() -> dict:
    if os.path.exists(PORTFOLIO_FILE):
        with open(PORTFOLIO_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"cash": STARTING_CAPITAL, "positions": {}}


def save_portfolio(portfolio: dict) -> None:
    with open(PORTFOLIO_FILE, "w", encoding="utf-8") as f:
        json.dump(portfolio, f, indent=4)


def ensure_trade_history_csv() -> None:
    if not os.path.exists(TRADE_HISTORY_FILE):
        with open(TRADE_HISTORY_FILE, "w", line="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(CSV_HEADERS)


def log_closed_trade(
    ticker: str,
    pos: dict,
    sell_price: float,
    pnl_pct: float,
    rupee_profit: float,
    exit_reason: str = "ATR STOP HIT",
) -> None:
    ensure_trade_history_csv()
    with open(TRADE_HISTORY_FILE, "a", line="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            ticker,
            pos["buy_date"],
            round(pos["buy_price"], 2),
            pos["qty"],
            round(pos["total_invested"], 2),
            datetime.now().strftime("%Y-%m-%d"),
            round(sell_price, 2),
            round(pnl_pct, 2),
            round(rupee_profit, 2),
            exit_reason,
        ])


def fetch_stock_df(symbol: str, period: str = "60d") -> pd.DataFrame:
    df = yf.Ticker(symbol).history(period=period, interval="1d")
    if df.empty or len(df) < 25:
        return pd.DataFrame()

    df["20_Day_High"] = df["Close"].rolling(window=20).max().shift(1)
    df["20_Day_Avg_Vol"] = df["Volume"].rolling(window=20).mean().shift(1)
    df["9_EMA"] = df["Close"].ewm(span=9, adjust=False).mean()
    df["21_EMA"] = df["Close"].ewm(span=21, adjust=False).mean()

    high_low = df["High"] - df["Low"]
    high_prev = (df["High"] - df["Close"].shift(1)).abs()
    low_prev = (df["Low"] - df["Close"].shift(1)).abs()
    df["TR"] = pd.concat([high_low, high_prev, low_prev], axis=1).max(axis=1)
    df["ATR_14"] = df["TR"].rolling(window=14).mean()
    return df


def check_market_shield() -> tuple[bool, float, float]:
    nifty = yf.Ticker("^NSEI").history(period="1y", interval="1d")
    if nifty.empty or len(nifty) < 200:
        return False, 0.0, 0.0
    nifty["200_EMA"] = nifty["Close"].ewm(span=200, adjust=False).mean()
    close = float(nifty["Close"].iloc[-1])
    ema_200 = float(nifty["200_EMA"].iloc[-1])
    return close > ema_200, close, ema_200


def run_paper_scan() -> None:
    send_telegram_alert(
        f"🟢 *PAPER ENGINE ONLINE:* Scanning {len(TICKERS)} mid-cap stocks..."
    )
    ensure_trade_history_csv()
    portfolio = load_portfolio()
    positions = portfolio["positions"]
    cash = float(portfolio["cash"])

    # -----------------------------------------------------------------
    # 1. MANAGE EXISTING PAPER POSITIONS (EXITS & TRAILING STOP LOSS)
    # -----------------------------------------------------------------
    to_remove = []
    invested_value = 0.0

    for ticker, pos in list(positions.items()):
        df = fetch_stock_df(f"{ticker}.NS")
        if df.empty:
            invested_value += pos["qty"] * pos["buy_price"]
            continue

        row = df.iloc[-1]
        close = float(row["Close"])
        atr = float(row["ATR_14"])

        if close <= pos["tsl_level"]:
            proceeds = pos["qty"] * close
            pnl = proceeds - pos["total_invested"]
            pnl_pct = (pnl / pos["total_invested"]) * 100
            cash += proceeds
            to_remove.append(ticker)

            log_closed_trade(ticker, pos, close, pnl_pct, pnl, "ATR STOP HIT")

            send_telegram_alert(
                f"🔴 *PAPER SELL (TSL HIT)*\n"
                f"Stock: `{ticker}.NS`\n"
                f"Exit Price: ₹{close:.2f} | Qty: {pos['qty']}\n"
                f"P&L: ₹{pnl:+.2f} ({pnl_pct:+.1f}%)"
            )
        else:
            invested_value += pos["qty"] * close
            new_tsl = round(close - (ATR_MULTIPLIER * atr), 2)
            if new_tsl > pos["tsl_level"]:
                old_tsl = pos["tsl_level"]
                pos["tsl_level"] = round(new_tsl, 2)
                pos["highest_price"] = max(pos["highest_price"], round(close, 2))
                send_telegram_alert(
                    f"🔼 *PAPER TSL TRAILED*\n"
                    f"Stock: `{ticker}.NS` | Price: ₹{close:.2f}\n"
                    f"TSL moved: ₹{old_tsl:.2f} → ₹{pos['tsl_level']:.2f}"
                )
        time.sleep(0.3)

    for ticker in to_remove:
        del positions[ticker]

    portfolio_value = cash + invested_value

    # -----------------------------------------------------------------
    # 2. CHECK MARKET SHIELD (NIFTY > 200 EMA)
    # -----------------------------------------------------------------
    bullish, nifty_close, nifty_ema = check_market_shield()
    if not bullish:
        portfolio["cash"] = round(cash, 2)
        save_portfolio(portfolio)
        send_telegram_alert(
            f"🛡️ *MARKET SHIELD ACTIVE*\n"
            f"Nifty ({nifty_close:.1f}) is below 200 EMA ({nifty_ema:.1f}).\n"
            f"Skipping new buys today. Portfolio Value: ₹{portfolio_value:,.2f}"
        )
        return

    # -----------------------------------------------------------------
    # 3. SCAN FOR NEW BREAKOUTS
    # -----------------------------------------------------------------
    signals = []
    for ticker in TICKERS:
        if ticker in positions:
            continue
        try:
            df = fetch_stock_df(f"{ticker}.NS")
            if df.empty:
                continue
            row = df.iloc[-1]
            price_breakout = row["Close"] > row["20_Day_High"]
            volume_surge = row["Volume"] > (row["20_Day_Avg_Vol"] * 2)
            uptrend = row["9_EMA"] > row["21_EMA"]

            if price_breakout and volume_surge and uptrend:
                vol_ratio = float(row["Volume"] / row["20_Day_Avg_Vol"])
                signals.append({"ticker": ticker, "row": row, "vol_ratio": vol_ratio})
        except Exception:
            pass
        time.sleep(0.3)

    signals.sort(key=lambda x: x["vol_ratio"], reverse=True)
    buys_today = 0

    for sig in signals:
        if len(positions) >= MAX_POSITIONS or cash <= 0:
            break
        ticker = sig["ticker"]
        row = sig["row"]
        close = float(row["Close"])
        atr = float(row["ATR_14"])
        risk_per_share = ATR_MULTIPLIER * atr
        if risk_per_share <= 0:
            continue

        qty_risk = math.floor((portfolio_value * RISK_PER_TRADE_PCT) / risk_per_share)
        qty_cap = math.floor((portfolio_value * CAP_PER_TRADE_PCT) / close)
        final_qty = min(qty_risk, qty_cap)

        total_cost = final_qty * close
        if total_cost > cash:
            final_qty = math.floor(cash / close)
            total_cost = final_qty * close

        if final_qty > 0:
            cash -= total_cost
            initial_tsl = round(close - risk_per_share, 2)
            positions[ticker] = {
                "buy_date": datetime.now().strftime("%Y-%m-%d"),
                "buy_price": round(close, 2),
                "qty": final_qty,
                "total_invested": round(total_cost, 2),
                "tsl_level": initial_tsl,
                "highest_price": round(close, 2),
            }
            buys_today += 1
            send_telegram_alert(
                f"🚨 *PAPER BUY SIGNAL*\n"
                f"Stock: `{ticker}.NS`\n"
                f"Price: ₹{close:.2f} | Vol Surge: {sig['vol_ratio']:.1f}x\n"
                f"Paper Qty: {final_qty} (₹{total_cost:,.2f})\n"
                f"Initial 3x ATR TSL: ₹{initial_tsl:.2f}"
            )

    portfolio["cash"] = round(cash, 2)
    save_portfolio(portfolio)

    if buys_today == 0:
        send_telegram_alert(
            f"💤 *PAPER ENGINE:* Scan complete. No new breakouts today.\n"
            f"Open Positions: {len(positions)}/{MAX_POSITIONS} | Cash: ₹{cash:,.2f}"
        )


if __name__ == "__main__":
    run_paper_scan()
