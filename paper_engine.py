import calendar
import csv
import json
import math
import os
import time
import warnings
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf

warnings.filterwarnings("ignore")

# =====================================================================
# PAPER TRADING CONFIGURATION
# =====================================================================
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

STARTING_CAPITAL = 200000.0   # ₹2,00,000 virtual capital
RISK_PER_TRADE_PCT = 0.02     # 2% risk per trade
CAP_PER_TRADE_PCT = 0.20      # 20% max capital per trade
ATR_MULTIPLIER = 3.0          # 3x ATR trailing stop
MAX_POSITIONS = 10

PORTFOLIO_FILE = "paper_portfolio.json"
TRADE_HISTORY_FILE = "trade_history.csv"
DAILY_EQUITY_FILE = "daily_equity.csv"
MONTHLY_PERF_FILE = "monthly_performance.csv"

IST = ZoneInfo("Asia/Kolkata")

TRADE_HEADERS = [
    "Stock", "Buy Date", "Buy Price", "Quantity", "Total Invested",
    "Sell Date", "Sell Price", "PnL %", "Rupee Profit", "Exit Reason"
]
EQUITY_HEADERS = [
    "Date", "Portfolio Value", "Cash", "Invested Value",
    "Unrealized PnL", "Open Positions", "Nifty Close"
]
MONTHLY_HEADERS = [
    "Month", "Starting Value", "Ending Value", "Monthly Return %",
    "Realized PnL", "Unrealized PnL", "Stocks Bought", "Stocks Sold",
    "Win Rate %", "Open Positions"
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


def ensure_csv_file(filepath: str, headers: list[str]) -> None:
    if not os.path.exists(filepath):
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(headers)


def load_portfolio() -> dict:
    if os.path.exists(PORTFOLIO_FILE):
        with open(PORTFOLIO_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("starting_capital", STARTING_CAPITAL)
            return data
    return {
        "starting_capital": STARTING_CAPITAL,
        "cash": STARTING_CAPITAL,
        "positions": {},
    }


def save_portfolio(portfolio: dict) -> None:
    with open(PORTFOLIO_FILE, "w", encoding="utf-8") as f:
        json.dump(portfolio, f, indent=4)


def log_closed_trade(
    ticker: str,
    pos: dict,
    sell_date: str,
    sell_price: float,
    pnl_pct: float,
    rupee_profit: float,
    exit_reason: str = "ATR STOP HIT",
) -> None:
    ensure_csv_file(TRADE_HISTORY_FILE, TRADE_HEADERS)
    with open(TRADE_HISTORY_FILE, "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow([
            ticker,
            pos["buy_date"],
            round(pos["buy_price"], 2),
            pos["qty"],
            round(pos["total_invested"], 2),
            sell_date,
            round(sell_price, 2),
            round(pnl_pct, 2),
            round(rupee_profit, 2),
            exit_reason,
        ])


def upsert_csv_row(filepath: str, headers: list[str], key_col: int, new_row: list) -> None:
    """Appends a row or replaces today's/this month's row if the script is run twice."""
    ensure_csv_file(filepath, headers)
    rows = []
    replaced = False
    with open(filepath, "r", newline="", encoding="utf-8") as f:
        reader = list(csv.reader(f))
        if reader:
            rows.append(reader[0])
            for row in reader[1:]:
                if row and row[key_col] == str(new_row[key_col]):
                    rows.append(new_row)
                    replaced = True
                else:
                    rows.append(row)
        else:
            rows.append(headers)
    if not replaced:
        rows.append(new_row)
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def is_last_working_day_of_month(dt: datetime) -> bool:
    """Returns True if dt is the last Monday-Friday of its calendar month."""
    last_day = calendar.monthrange(dt.year, dt.month)[1]
    last_weekday = last_day
    while datetime(dt.year, dt.month, last_weekday).weekday() >= 5:
        last_weekday -= 1
    return dt.day == last_weekday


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


def get_month_starting_value(current_month: str, default_val: float) -> float:
    """Uses the previous month's ending value from monthly_performance.csv, or starting capital."""
    if not os.path.exists(MONTHLY_PERF_FILE):
        return default_val
    with open(MONTHLY_PERF_FILE, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    prev_rows = [r for r in rows if r["Month"] < current_month]
    if prev_rows:
        return float(prev_rows[-1]["Ending Value"])
    return default_val


def send_monthly_report(
    now_ist: datetime,
    portfolio: dict,
    positions: dict,
    total_portfolio_value: float,
    total_unrealized_pnl: float,
) -> None:
    month_key = now_ist.strftime("%Y-%m")
    month_label = now_ist.strftime("%B %Y")

    closed_trades = []
    if os.path.exists(TRADE_HISTORY_FILE):
        with open(TRADE_HISTORY_FILE, "r", encoding="utf-8") as f:
            closed_trades = list(csv.DictReader(f))

    # All stocks bought this month (still open + already closed)
    bought_this_month = []
    for ticker, pos in positions.items():
        if pos["buy_date"].startswith(month_key):
            bought_this_month.append(
                f"• `{ticker}`: {pos['qty']} @ ₹{pos['buy_price']:.2f} ({pos['buy_date']})"
            )
    for trade in closed_trades:
        if trade["Buy Date"].startswith(month_key):
            bought_this_month.append(
                f"• `{trade['Stock']}`: {trade['Quantity']} @ ₹{float(trade['Buy Price']):.2f} ({trade['Buy Date']})"
            )

    # All stocks sold this month
    sold_this_month = [t for t in closed_trades if t["Sell Date"].startswith(month_key)]
    realized_pnl = sum(float(t["Rupee Profit"]) for t in sold_this_month)
    wins = sum(1 for t in sold_this_month if float(t["Rupee Profit"]) > 0)
    win_rate = (wins / len(sold_this_month) * 100) if sold_this_month else 0.0

    start_val = get_month_starting_value(month_key, float(portfolio["starting_capital"]))
    monthly_return_pct = ((total_portfolio_value - start_val) / start_val) * 100 if start_val else 0.0

    # Save to monthly_performance.csv for 1M / 6M history tracking
    upsert_csv_row(
        MONTHLY_PERF_FILE,
        MONTHLY_HEADERS,
        key_col=0,
        new_row=[
            month_key,
            round(start_val, 2),
            round(total_portfolio_value, 2),
            round(monthly_return_pct, 2),
            round(realized_pnl, 2),
            round(total_unrealized_pnl, 2),
            len(bought_this_month),
            len(sold_this_month),
            round(win_rate, 1),
            len(positions),
        ],
    )

    # Format Telegram Monthly Report
    lines = [
        f"📅 *MONTHLY REPORT — {month_label}*",
        f"Portfolio Value: *₹{total_portfolio_value:,.2f}* ({monthly_return_pct:+.2f}% this month)",
        f"Realized P&L (Closed): *₹{realized_pnl:+,.2f}*",
        f"Unrealized P&L (Open): *₹{total_unrealized_pnl:+,.2f}*",
        f"Win Rate (Month): {win_rate:.1f}% ({wins}/{len(sold_this_month)} trades)",
        "",
        f"🟢 *Bought in {month_label} ({len(bought_this_month)}):*",
    ]
    if bought_this_month:
        lines.extend(bought_this_month)
    else:
        lines.append("• None")

    lines.append("")
    lines.append(f"🔴 *Sold in {month_label} ({len(sold_this_month)}):*")
    if sold_this_month:
        for t in sold_this_month:
            pnl_r = float(t["Rupee Profit"])
            pnl_p = float(t["PnL %"])
            icon = "✅" if pnl_r >= 0 else "❌"
            lines.append(
                f"• {icon} `{t['Stock']}`: ₹{float(t['Buy Price']):.2f} → ₹{float(t['Sell Price']):.2f} | "
                f"₹{pnl_r:+,.2f} ({pnl_p:+.1f}%)"
            )
    else:
        lines.append("• None")

    lines.append("")
    lines.append(f"📂 *Open Positions at Month-End ({len(positions)}/{MAX_POSITIONS}):*")
    if positions:
        for ticker, pos in positions.items():
            cmp_price = pos.get("last_price", pos["buy_price"])
            unr = (cmp_price - pos["buy_price"]) * pos["qty"]
            unr_pct = ((cmp_price - pos["buy_price"]) / pos["buy_price"]) * 100
            icon = "🟢" if unr >= 0 else "🔴"
            lines.append(
                f"• {icon} `{ticker}`: ₹{pos['buy_price']:.2f} → ₹{cmp_price:.2f} | "
                f"₹{unr:+,.2f} ({unr_pct:+.1f}%)"
            )
    else:
        lines.append("• None")

    send_telegram_alert("\n".join(lines))


def run_paper_scan() -> None:
    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")

    send_telegram_alert(
        f"🟢 *PAPER ENGINE ONLINE ({today_str}):* Scanning {len(TICKERS)} mid-cap stocks..."
    )

    ensure_csv_file(TRADE_HISTORY_FILE, TRADE_HEADERS)
    ensure_csv_file(DAILY_EQUITY_FILE, EQUITY_HEADERS)
    ensure_csv_file(MONTHLY_PERF_FILE, MONTHLY_HEADERS)

    portfolio = load_portfolio()
    positions = portfolio["positions"]
    cash = float(portfolio["cash"])

    # -----------------------------------------------------------------
    # 1. MANAGE EXISTING PAPER POSITIONS (EXITS, TSL & UNREALIZED P&L)
    # -----------------------------------------------------------------
    to_remove = []
    invested_market_value = 0.0

    for ticker, pos in list(positions.items()):
        df = fetch_stock_df(f"{ticker}.NS")
        if df.empty:
            cmp_price = pos.get("last_price", pos["buy_price"])
            invested_market_value += pos["qty"] * cmp_price
            continue

        row = df.iloc[-1]
        close = round(float(row["Close"]), 2)
        atr = float(row["ATR_14"])

        if close <= pos["tsl_level"]:
            proceeds = pos["qty"] * close
            pnl = proceeds - pos["total_invested"]
            pnl_pct = (pnl / pos["total_invested"]) * 100
            cash += proceeds
            to_remove.append(ticker)

            log_closed_trade(ticker, pos, today_str, close, pnl_pct, pnl, "ATR STOP HIT")

            send_telegram_alert(
                f"🔴 *PAPER SELL (TSL HIT)*\n"
                f"Stock: `{ticker}.NS`\n"
                f"Exit Price: ₹{close:.2f} | Qty: {pos['qty']}\n"
                f"Realized P&L: ₹{pnl:+,.2f} ({pnl_pct:+.1f}%)"
            )
        else:
            pos["last_price"] = close
            invested_market_value += pos["qty"] * close
            new_tsl = round(close - (ATR_MULTIPLIER * atr), 2)
            if new_tsl > pos["tsl_level"]:
                old_tsl = pos["tsl_level"]
                pos["tsl_level"] = new_tsl
                pos["highest_price"] = max(pos["highest_price"], close)
                send_telegram_alert(
                    f"🔼 *PAPER TSL TRAILED*\n"
                    f"Stock: `{ticker}.NS` | Price: ₹{close:.2f}\n"
                    f"TSL moved: ₹{old_tsl:.2f} → ₹{pos['tsl_level']:.2f}"
                )
        time.sleep(0.3)

    for ticker in to_remove:
        del positions[ticker]

    portfolio_value = cash + invested_market_value

    # -----------------------------------------------------------------
    # 2. CHECK MARKET SHIELD (NIFTY > 200 EMA) & SCAN NEW BREAKOUTS
    # -----------------------------------------------------------------
    bullish, nifty_close, nifty_ema = check_market_shield()
    buys_today = 0

    if not bullish:
        send_telegram_alert(
            f"🛡️ *MARKET SHIELD ACTIVE*\n"
            f"Nifty ({nifty_close:.1f}) is below 200 EMA ({nifty_ema:.1f}).\n"
            f"Skipping new buys today."
        )
    else:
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

        for sig in signals:
            if len(positions) >= MAX_POSITIONS or cash <= 0:
                break
            ticker = sig["ticker"]
            row = sig["row"]
            close = round(float(row["Close"]), 2)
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
                    "buy_date": today_str,
                    "buy_price": close,
                    "last_price": close,
                    "qty": final_qty,
                    "total_invested": round(total_cost, 2),
                    "tsl_level": initial_tsl,
                    "highest_price": close,
                }
                buys_today += 1
                send_telegram_alert(
                    f"🚨 *PAPER BUY SIGNAL*\n"
                    f"Stock: `{ticker}.NS`\n"
                    f"Price: ₹{close:.2f} | Vol Surge: {sig['vol_ratio']:.1f}x\n"
                    f"Paper Qty: {final_qty} (₹{total_cost:,.2f})\n"
                    f"Initial 3x ATR TSL: ₹{initial_tsl:.2f}"
                )

    # -----------------------------------------------------------------
    # 3. RECALCULATE TOTALS, SAVE STATE & SEND DAILY UNREALIZED P&L
    # -----------------------------------------------------------------
    total_invested_cost = 0.0
    total_current_value = 0.0
    pos_lines = []

    for ticker, pos in positions.items():
        cmp_price = pos.get("last_price", pos["buy_price"])
        curr_val = pos["qty"] * cmp_price
        unr_pnl = curr_val - pos["total_invested"]
        unr_pct = (unr_pnl / pos["total_invested"]) * 100 if pos["total_invested"] else 0.0

        total_invested_cost += pos["total_invested"]
        total_current_value += curr_val

        icon = "🟢" if unr_pnl >= 0 else "🔴"
        pos_lines.append(
            f"{icon} `{ticker}` ({pos['qty']} qty): ₹{pos['buy_price']:.2f} → ₹{cmp_price:.2f} | "
            f"*₹{unr_pnl:+,.2f} ({unr_pct:+.1f}%)* | TSL: ₹{pos['tsl_level']:.2f}"
        )

    total_unrealized_pnl = total_current_value - total_invested_cost
    total_unrealized_pct = (
        (total_unrealized_pnl / total_invested_cost) * 100 if total_invested_cost else 0.0
    )
    total_portfolio_value = cash + total_current_value
    start_cap = float(portfolio["starting_capital"])
    overall_return_pct = ((total_portfolio_value - start_cap) / start_cap) * 100

    portfolio["cash"] = round(cash, 2)
    save_portfolio(portfolio)

    # Log daily snapshot to daily_equity.csv
    upsert_csv_row(
        DAILY_EQUITY_FILE,
        EQUITY_HEADERS,
        key_col=0,
        new_row=[
            today_str,
            round(total_portfolio_value, 2),
            round(cash, 2),
            round(total_current_value, 2),
            round(total_unrealized_pnl, 2),
            len(positions),
            round(nifty_close, 2),
        ],
    )

    # Send Daily Portfolio & Per-Stock Unrealized P&L Summary
    scan_note = (
        f"🚨 {buys_today} new breakout(s) added today."
        if buys_today > 0
        else "💤 No new breakouts today."
    )
    summary_lines = [
        f"📊 *DAILY PORTFOLIO SUMMARY ({today_str})*",
        scan_note,
        "",
        f"💼 Portfolio Value: *₹{total_portfolio_value:,.2f}* ({overall_return_pct:+.2f}% overall)",
        f"💵 Cash: ₹{cash:,.2f} | Invested: ₹{total_current_value:,.2f}",
        f"📈 Unrealized P&L: *₹{total_unrealized_pnl:+,.2f} ({total_unrealized_pct:+.1f}%)*",
        f"📂 Open Positions: {len(positions)}/{MAX_POSITIONS}",
    ]
    if pos_lines:
        summary_lines.append("")
        summary_lines.extend(pos_lines)

    send_telegram_alert("\n".join(summary_lines))

    # -----------------------------------------------------------------
    # 4. LAST WORKING DAY OF MONTH -> MONTHLY REPORT
    # -----------------------------------------------------------------
    if is_last_working_day_of_month(now_ist):
        send_monthly_report(
            now_ist, portfolio, positions, total_portfolio_value, total_unrealized_pnl
        )


if __name__ == "__main__":
    run_paper_scan()
