import calendar
import csv
import json
import math
import os
import time
import warnings
from datetime import datetime, timedelta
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
CAP_PER_TRADE_PCT = 0.10      # 10% max capital per trade
ATR_MULTIPLIER = 3.0          # 3x ATR trailing stop
MAX_POSITIONS = 15            # Up to 15 concurrent slots

PORTFOLIO_FILE = "paper_portfolio.json"
TRADE_HISTORY_FILE = "trade_history.csv"
DAILY_EQUITY_FILE = "daily_equity.csv"
MONTHLY_PERF_FILE = "monthly_performance.csv"
README_FILE = "README.md"

IST = ZoneInfo("Asia/Kolkata")

TRADE_HEADERS = [
    "Stock", "Buy Date", "Buy Price", "Quantity", "Total Invested",
    "Sell Date", "Sell Price", "Days Held", "PnL %", "Rupee Profit", "Exit Reason"
]
EQUITY_HEADERS = [
    "Date", "Portfolio Value", "Cash", "Invested Value",
    "Unrealized PnL", "Open Positions", "Nifty Close"
]
MONTHLY_HEADERS = [
    "Month", "Starting Value", "Ending Value", "Monthly Return %",
    "Nifty Return %", "Alpha %", "Realized PnL", "Unrealized PnL",
    "Stocks Bought", "Stocks Sold", "Win Rate %", "Open Positions"
]

# Full Midcap Universe (PEL, ZOMATO, and GMRINFRA excluded due to Yahoo 404/delisted errors)
TICKERS = [
    "ABFRL", "AUBANK", "AARTIIND", "ABCAPITAL", "ADANIPOWER", "APOLLOTYRE", "ASHOKLEY", "ASTRAL",
    "BALKRISIND", "BALRAMCHIN", "BANKBARODA", "BANKINDIA", "BATAINDIA", "BEL", "BHARATFORG", "BHEL",
    "BIOCON", "BOSCHLTD", "CANBK", "CHOLAFIN", "COFORGE", "CONCOR", "COROMANDEL", "CROMPTON",
    "CUMMINSIND", "DALBHARAT", "DEEPAKNTR", "DELHIVERY", "DEVYANI", "DIXON", "ESCORTS", "FEDERALBNK",
    "FORTIS", "GODREJIND", "GODREJPROP", "GUJENERGY", "HAL", "HAPPSTMNDS", "HAVELLS",
    "HINDPETRO", "IDEA", "IDFCFIRSTB", "IGL", "INDHOTEL", "INDIAMART", "INDIGO", "IPCALAB", "IRCTC",
    "IRFC", "JINDALSTEL", "JUBLFOOD", "KALYANKJIL", "LTF", "LALPATHLAB", "LAURUSLABS", "LICHSGFIN",
    "LUPIN", "M&MFIN", "LODHA", "MANAPPURAM", "MARICO", "MAXHEALTH", "MAZDOCK", "METROPOLIS",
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
    """Sends Telegram messages and splits cleanly on line breaks if over 3,800 chars."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram secrets missing. Skipping alert.")
        return

    chunks = []
    current = ""
    for line in message.split("\n"):
        if len(current) + len(line) + 1 > 3800:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for chunk in chunks:
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "Markdown",
        }
        try:
            resp = requests.post(url, json=payload, timeout=15)
            if resp.status_code != 200:
                print(f"Telegram Markdown error {resp.status_code}: {resp.text}. Retrying plain text...")
                payload.pop("parse_mode", None)
                retry_resp = requests.post(url, json=payload, timeout=15)
                if retry_resp.status_code != 200:
                    print(f"Telegram plain-text retry error {retry_resp.status_code}: {retry_resp.text}")
        except Exception as exc:
            print(f"Telegram send failed: {exc}")
        if len(chunks) > 1:
            time.sleep(0.5)


def format_inr(
    amount: float,
    show_sign: bool = False,
    decimals: int = 2,
    symbol: str = "₹",
) -> str:
    """Formats a number in Indian numbering style (e.g., ₹2,00,494.92 or +₹1,891.72)."""
    rounded = round(amount, decimals)
    if rounded == 0:
        rounded = 0.0

    if rounded < 0:
        sign = "-"
    elif show_sign and rounded > 0:
        sign = "+"
    else:
        sign = ""

    formatted = f"{abs(rounded):.{decimals}f}"
    if "." in formatted:
        int_part, dec_part = formatted.split(".")
        dec_str = f".{dec_part}"
    else:
        int_part, dec_str = formatted, ""

    if len(int_part) > 3:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        int_part = ",".join(reversed(groups)) + "," + last3

    return f"{sign}{symbol}{int_part}{dec_str}"


def ensure_csv_file(filepath: str, headers: list[str]) -> None:
    if not os.path.exists(filepath):
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(headers)


def read_csv_dicts(filepath: str) -> list[dict]:
    if not os.path.exists(filepath):
        return []
    with open(filepath, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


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
    try:
        d1 = datetime.strptime(pos["buy_date"], "%Y-%m-%d")
        d2 = datetime.strptime(sell_date, "%Y-%m-%d")
        days_held = max((d2 - d1).days, 0)
    except Exception:
        days_held = 0

    with open(TRADE_HISTORY_FILE, "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow([
            ticker,
            pos["buy_date"],
            round(pos["buy_price"], 2),
            pos["qty"],
            round(pos["total_invested"], 2),
            sell_date,
            round(sell_price, 2),
            days_held,
            round(pnl_pct, 2),
            round(rupee_profit, 2),
            exit_reason,
        ])


def upsert_csv_row(filepath: str, headers: list[str], key_col: int, new_row: list) -> None:
    """Appends a row or replaces today's/this month's row if run twice on the same date."""
    ensure_csv_file(filepath, headers)
    rows = []
    replaced = False
    with open(filepath, "r", newline="", encoding="utf-8") as f:
        reader = list(csv.reader(f))
        if reader:
            rows.append(headers)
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


def get_previous_portfolio_value(today_str: str, default_val: float) -> float:
    """Gets the most recent portfolio value strictly before today for 1-day P&L."""
    equity_rows = read_csv_dicts(DAILY_EQUITY_FILE)
    prev_rows = [r for r in equity_rows if r["Date"] < today_str]
    if prev_rows:
        return float(prev_rows[-1]["Portfolio Value"])
    return default_val


def get_month_baselines(current_month: str, default_val: float, current_nifty: float) -> tuple[float, float]:
    """Finds starting portfolio value and starting Nifty close for the current month."""
    equity_rows = read_csv_dicts(DAILY_EQUITY_FILE)
    prev_rows = [r for r in equity_rows if r["Date"][:7] < current_month]
    if prev_rows:
        return float(prev_rows[-1]["Portfolio Value"]), float(prev_rows[-1]["Nifty Close"])

    month_rows = [r for r in equity_rows if r["Date"][:7] == current_month]
    if month_rows:
        return default_val, float(month_rows[0]["Nifty Close"])
    return default_val, current_nifty


def send_monthly_report(
    now_ist: datetime,
    portfolio: dict,
    positions: dict,
    total_portfolio_value: float,
    total_unrealized_pnl: float,
    nifty_close: float,
) -> None:
    month_key = now_ist.strftime("%Y-%m")
    month_label = now_ist.strftime("%B %Y")
    closed_trades = read_csv_dicts(TRADE_HISTORY_FILE)

    bought_lines = []
    for ticker, pos in positions.items():
        if pos["buy_date"].startswith(month_key):
            bought_lines.append(
                f"• `{ticker}`: {pos['qty']} qty @ ₹{pos['buy_price']:.2f} "
                f"(₹{pos['total_invested']:,.2f}) on {pos['buy_date']}"
            )
    for t in closed_trades:
        if t["Buy Date"].startswith(month_key):
            bought_lines.append(
                f"• `{t['Stock']}`: {t['Quantity']} qty @ ₹{float(t['Buy Price']):.2f} "
                f"(₹{float(t['Total Invested']):,.2f}) on {t['Buy Date']}"
            )

    sold_this_month = [t for t in closed_trades if t["Sell Date"].startswith(month_key)]
    realized_pnl = sum(float(t["Rupee Profit"]) for t in sold_this_month)
    wins = sum(1 for t in sold_this_month if float(t["Rupee Profit"]) > 0)
    win_rate = (wins / len(sold_this_month) * 100) if sold_this_month else 0.0

    start_val, start_nifty = get_month_baselines(
        month_key, float(portfolio["starting_capital"]), nifty_close
    )
    monthly_return_pct = ((total_portfolio_value - start_val) / start_val) * 100 if start_val else 0.0
    nifty_return_pct = ((nifty_close - start_nifty) / start_nifty) * 100 if start_nifty else 0.0
    alpha_pct = monthly_return_pct - nifty_return_pct

    upsert_csv_row(
        MONTHLY_PERF_FILE,
        MONTHLY_HEADERS,
        key_col=0,
        new_row=[
            month_key,
            round(start_val, 2),
            round(total_portfolio_value, 2),
            round(monthly_return_pct, 2),
            round(nifty_return_pct, 2),
            round(alpha_pct, 2),
            round(realized_pnl, 2),
            round(total_unrealized_pnl, 2),
            len(bought_lines),
            len(sold_this_month),
            round(win_rate, 1),
            len(positions),
        ],
    )

    lines = [
        f"📅 *MONTHLY STOCK-WISE REPORT — {month_label}*",
        f"Portfolio Value: *₹{total_portfolio_value:,.2f}* ({monthly_return_pct:+.2f}%)",
        f"Nifty 50: {nifty_return_pct:+.2f}% | Alpha: *{alpha_pct:+.2f}%*",
        f"Realized P&L (Closed): *₹{realized_pnl:+,.2f}*",
        f"Unrealized P&L (Open): *₹{total_unrealized_pnl:+,.2f}*",
        f"Win Rate: {win_rate:.1f}% ({wins}/{len(sold_this_month)} closed trades)",
        "",
        f"🟢 *Bought in {month_label} ({len(bought_lines)}):*",
    ]
    lines.extend(bought_lines if bought_lines else ["• None"])

    lines.append("")
    lines.append(f"🔴 *Sold in {month_label} — Realized P&L ({len(sold_this_month)}):*")
    if sold_this_month:
        for t in sold_this_month:
            pnl_r = float(t["Rupee Profit"])
            pnl_p = float(t["PnL %"])
            icon = "✅" if pnl_r >= 0 else "❌"
            lines.append(
                f"• {icon} `{t['Stock']}` ({t['Quantity']} qty): "
                f"₹{float(t['Buy Price']):.2f} → ₹{float(t['Sell Price']):.2f} | "
                f"*₹{pnl_r:+,.2f} ({pnl_p:+.1f}%)*"
            )
    else:
        lines.append("• None")

    lines.append("")
    lines.append(f"📂 *Open at Month-End — Unrealized P&L ({len(positions)}/{MAX_POSITIONS}):*")
    if positions:
        sorted_open = sorted(
            positions.items(),
            key=lambda kv: (kv[1].get("last_price", kv[1]["buy_price"]) - kv[1]["buy_price"]) / kv[1]["buy_price"],
            reverse=True,
        )
        for ticker, pos in sorted_open:
            cmp_price = pos.get("last_price", pos["buy_price"])
            unr = (cmp_price - pos["buy_price"]) * pos["qty"]
            unr_pct = ((cmp_price - pos["buy_price"]) / pos["buy_price"]) * 100
            icon = "🟢" if unr >= 0 else "🔴"
            lock = "🔒" if pos["tsl_level"] > pos["buy_price"] else ""
            lines.append(
                f"• {icon}{lock} `{ticker}` ({pos['qty']} qty): "
                f"₹{pos['buy_price']:.2f} → ₹{cmp_price:.2f} | "
                f"*₹{unr:+,.2f} ({unr_pct:+.1f}%)*"
            )
    else:
        lines.append("• None")

    send_telegram_alert("\n".join(lines))


def compute_trailing_period(
    equity_rows: list[dict],
    today_dt: datetime,
    days: int,
    current_val: float,
    current_nifty: float,
) -> tuple[str, str, str]:
    """Calculates Bot Return %, Nifty Return %, and Alpha % over the last N calendar days."""
    if not equity_rows:
        return "Building history", "—", "—"

    earliest_dt = datetime.strptime(equity_rows[0]["Date"], "%Y-%m-%d")
    cutoff_dt = today_dt - timedelta(days=days)
    if earliest_dt > cutoff_dt:
        return f"Pending (started {equity_rows[0]['Date']})", "—", "—"

    cutoff_str = cutoff_dt.strftime("%Y-%m-%d")
    eligible = [r for r in equity_rows if r["Date"] <= cutoff_str]
    base_row = eligible[-1] if eligible else equity_rows[0]

    base_val = float(base_row["Portfolio Value"])
    base_nifty = float(base_row["Nifty Close"])

    bot_ret = ((current_val - base_val) / base_val) * 100 if base_val else 0.0
    nifty_ret = ((current_nifty - base_nifty) / base_nifty) * 100 if base_nifty else 0.0
    alpha = bot_ret - nifty_ret
    return f"{bot_ret:+.2f}%", f"{nifty_ret:+.2f}%", f"{alpha:+.2f}%"


def generate_readme(
    today_str: str,
    now_ist: datetime,
    portfolio: dict,
    positions: dict,
    cash: float,
    total_invested_cost: float,
    total_current_value: float,
    total_unrealized_pnl: float,
    total_unrealized_pct: float,
    total_portfolio_value: float,
    nifty_close: float,
) -> None:
    """Rebuilds README.md as a live, shareable performance dashboard."""
    equity_rows = read_csv_dicts(DAILY_EQUITY_FILE)
    closed_trades = read_csv_dicts(TRADE_HISTORY_FILE)
    monthly_rows = read_csv_dicts(MONTHLY_PERF_FILE)

    start_cap = float(portfolio["starting_capital"])
    overall_ret = ((total_portfolio_value - start_cap) / start_cap) * 100

    if equity_rows:
        first_nifty = float(equity_rows[0]["Nifty Close"])
        overall_nifty = ((nifty_close - first_nifty) / first_nifty) * 100 if first_nifty else 0.0
        inception_date = equity_rows[0]["Date"]
    else:
        overall_nifty = 0.0
        inception_date = today_str
    overall_alpha = overall_ret - overall_nifty

    peak = start_cap
    max_dd = 0.0
    for r in equity_rows:
        val = float(r["Portfolio Value"])
        if val > peak:
            peak = val
        dd = ((val - peak) / peak) * 100 if peak else 0.0
        if dd < max_dd:
            max_dd = dd

    realized_pnl = sum(float(t["Rupee Profit"]) for t in closed_trades)
    wins = [float(t["Rupee Profit"]) for t in closed_trades if float(t["Rupee Profit"]) > 0]
    losses = [float(t["Rupee Profit"]) for t in closed_trades if float(t["Rupee Profit"]) < 0]
    win_rate = (len(wins) / len(closed_trades) * 100) if closed_trades else 0.0

    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    if gross_loss > 0:
        profit_factor = f"{gross_profit / gross_loss:.2f}"
    elif gross_profit > 0:
        profit_factor = "∞"
    else:
        profit_factor = "—"

    today_dt = datetime.strptime(today_str, "%Y-%m-%d")
    p1m = compute_trailing_period(equity_rows, today_dt, 30, total_portfolio_value, nifty_close)
    p3m = compute_trailing_period(equity_rows, today_dt, 90, total_portfolio_value, nifty_close)
    p6m = compute_trailing_period(equity_rows, today_dt, 180, total_portfolio_value, nifty_close)
    p12m = compute_trailing_period(equity_rows, today_dt, 365, total_portfolio_value, nifty_close)

    md = [
        "# Alpha Paper Trading Engine — Live Performance Scorecard",
        "",
        f"> **Last Updated:** {now_ist.strftime('%d %b %Y, %I:%M %p IST')} | "
        f"**Strategy:** Nifty Midcap Momentum Breakout (20D High + 2× Vol + 9/21 EMA + 3× ATR TSL + Nifty 200 EMA Shield | 2% Risk / 10% Cap / 15 Slots)",
        "",
        "## Headline Metrics",
        "",
        "| Metric | Value |",
        "| :--- | :--- |",
        f"| **Starting Capital** | ₹{start_cap:,.2f} (Inception: {inception_date}) |",
        f"| **Current Portfolio Value** | **₹{total_portfolio_value:,.2f}** ({overall_ret:+.2f}%) |",
        f"| **Cash / Holdings (Cost)** | ₹{cash:,.2f} / ₹{total_current_value:,.2f} (Cost: ₹{total_invested_cost:,.2f}) |",
        f"| **Unrealized P&L (Open)** | ₹{total_unrealized_pnl:+,.2f} ({total_unrealized_pct:+.2f}%) |",
        f"| **Realized P&L (Closed)** | ₹{realized_pnl:+,.2f} |",
        f"| **Max Drawdown** | {max_dd:.2f}% |",
        f"| **Win Rate / Profit Factor** | {win_rate:.1f}% ({len(wins)}/{len(closed_trades)} trades) / {profit_factor} |",
        f"| **Open Positions** | {len(positions)} / {MAX_POSITIONS} |",
        "",
        "## Trailing Performance (1M / 3M / 6M / 12M / Overall)",
        "",
        "| Period | Bot Return | Nifty 50 Return | Alpha (Bot − Nifty) |",
        "| :--- | :--- | :--- | :--- |",
        f"| **Last 1 Month** | {p1m[0]} | {p1m[1]} | {p1m[2]} |",
        f"| **Last 3 Months** | {p3m[0]} | {p3m[1]} | {p3m[2]} |",
        f"| **Last 6 Months** | {p6m[0]} | {p6m[1]} | {p6m[2]} |",
        f"| **Last 12 Months** | {p12m[0]} | {p12m[1]} | {p12m[2]} |",
        f"| **Overall (Since {inception_date})** | **{overall_ret:+.2f}%** | {overall_nifty:+.2f}% | **{overall_alpha:+.2f}%** |",
        "",
        "## Current Open Positions (Sorted by Unrealized P&L %)",
        "",
    ]

    if positions:
        md.extend([
            "| Stock | Buy Date | Qty | Buy Price | CMP | Unrealized P&L (₹) | Unrealized P&L (%) | Trailing SL (Buffer) |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        sorted_pos = sorted(
            positions.items(),
            key=lambda kv: (kv[1].get("last_price", kv[1]["buy_price"]) - kv[1]["buy_price"]) / kv[1]["buy_price"],
            reverse=True,
        )
        for ticker, pos in sorted_pos:
            cmp_price = pos.get("last_price", pos["buy_price"])
            unr = (cmp_price - pos["buy_price"]) * pos["qty"]
            unr_pct = ((cmp_price - pos["buy_price"]) / pos["buy_price"]) * 100
            tsl_buf = ((pos["tsl_level"] - cmp_price) / cmp_price) * 100 if cmp_price else 0.0
            lock = " 🔒" if pos["tsl_level"] > pos["buy_price"] else ""
            md.append(
                f"| **{ticker}**{lock} | {pos['buy_date']} | {pos['qty']} | "
                f"₹{pos['buy_price']:.2f} | ₹{cmp_price:.2f} | "
                f"₹{unr:+,.2f} | {unr_pct:+.2f}% | ₹{pos['tsl_level']:.2f} ({tsl_buf:.1f}%) |"
            )
    else:
        md.append("_No open positions currently._")

    md.extend(["", "## Monthly Performance History", ""])
    if monthly_rows:
        md.extend([
            "| Month | Start Value | End Value | Bot Return | Nifty Return | Alpha | Realized P&L | Unrealized P&L | Bought / Sold | Win Rate |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |",
        ])
        for r in reversed(monthly_rows):
            md.append(
                f"| {r['Month']} | ₹{float(r['Starting Value']):,.2f} | ₹{float(r['Ending Value']):,.2f} | "
                f"{float(r['Monthly Return %']):+.2f}% | {float(r.get('Nifty Return %', 0)):+.2f}% | "
                f"{float(r.get('Alpha %', 0)):+.2f}% | ₹{float(r['Realized PnL']):+,.2f} | "
                f"₹{float(r['Unrealized PnL']):+,.2f} | {r['Stocks Bought']} / {r['Stocks Sold']} | {r['Win Rate %']}% |"
            )
    else:
        md.append("_Monthly summary rows are recorded automatically on the last working day of each month._")

    md.extend(["", "## Recent Closed Trades (Last 15)", ""])
    if closed_trades:
        md.extend([
            "| Stock | Buy Date | Sell Date | Days Held | Qty | Buy Price | Sell Price | Realized P&L (₹) | Realized P&L (%) | Exit Reason |",
            "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
        ])
        for t in reversed(closed_trades[-15:]):
            md.append(
                f"| **{t['Stock']}** | {t['Buy Date']} | {t['Sell Date']} | {t.get('Days Held', '—')} | "
                f"{t['Quantity']} | ₹{float(t['Buy Price']):.2f} | ₹{float(t['Sell Price']):.2f} | "
                f"₹{float(t['Rupee Profit']):+,.2f} | {float(t['PnL %']):+.2f}% | {t['Exit Reason']} |"
            )
    else:
        md.append("_No closed trades yet._")

    md.extend([
        "",
        "## Full Raw Ledgers",
        f"* [Closed Trade History (`{TRADE_HISTORY_FILE}`)](./{TRADE_HISTORY_FILE})",
        f"* [Daily Equity Curve (`{DAILY_EQUITY_FILE}`)](./{DAILY_EQUITY_FILE})",
        f"* [Monthly Performance (`{MONTHLY_PERF_FILE}`)](./{MONTHLY_PERF_FILE})",
        f"* [Live Portfolio State (`{PORTFOLIO_FILE}`)](./{PORTFOLIO_FILE})",
        "",
    ])

    with open(README_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(md))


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
        try:
            df = fetch_stock_df(f"{ticker}.NS")
            if df.empty:
                cmp_price = pos.get("last_price", pos["buy_price"])
                invested_market_value += pos["qty"] * cmp_price
                send_telegram_alert(
                    f"⚠️ *DATA WARNING:* Could not fetch live price for `{ticker}.NS`. TSL check skipped today."
                )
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
                    f"Realized P&L: *₹{pnl:+,.2f} ({pnl_pct:+.1f}%)*"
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
        except Exception as exc:
            cmp_price = pos.get("last_price", pos["buy_price"])
            invested_market_value += pos["qty"] * cmp_price
            send_telegram_alert(
                f"⚠️ *POSITION CHECK ERROR (`{ticker}.NS`):* `{exc}`"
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
    scanned_ok = 0
    scan_failed = 0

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
                    scan_failed += 1
                    continue
                scanned_ok += 1
                row = df.iloc[-1]
                price_breakout = row["Close"] > row["20_Day_High"]
                volume_surge = row["Volume"] > (row["20_Day_Avg_Vol"] * 2)
                uptrend = row["9_EMA"] > row["21_EMA"]

                if price_breakout and volume_surge and uptrend:
                    vol_ratio = float(row["Volume"] / row["20_Day_Avg_Vol"])
                    signals.append({"ticker": ticker, "row": row, "vol_ratio": vol_ratio})
            except Exception:
                scan_failed += 1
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
    # 3. RECALCULATE TOTALS, SAVE STATE & SEND DAILY STOCK-WISE P&L
    # -----------------------------------------------------------------
    total_invested_cost = 0.0
    total_current_value = 0.0
    profitable_count = 0
    losing_count = 0
    pos_records = []

    for ticker, pos in positions.items():
        cmp_price = pos.get("last_price", pos["buy_price"])
        curr_val = pos["qty"] * cmp_price
        unr_pnl = curr_val - pos["total_invested"]
        unr_pct = (unr_pnl / pos["total_invested"]) * 100 if pos["total_invested"] else 0.0

        total_invested_cost += pos["total_invested"]
        total_current_value += curr_val

        if unr_pnl >= 0:
            icon = "🟢"
            profitable_count += 1
        else:
            icon = "🔴"
            losing_count += 1

        lock = "🔒" if pos["tsl_level"] > pos["buy_price"] else ""
        line = (
            f"{icon}{lock} {ticker}\n"
            f"{format_inr(pos['buy_price'])} → {format_inr(cmp_price)}\t"
            f"{unr_pct:+.1f}% | TSL - {format_inr(pos['tsl_level'])}"
        )
        pos_records.append((unr_pct, line))

    pos_records.sort(key=lambda x: x[0], reverse=True)
    pos_lines = [line for _, line in pos_records]

    total_unrealized_pnl = total_current_value - total_invested_cost
    total_unrealized_pct = (
        (total_unrealized_pnl / total_invested_cost) * 100 if total_invested_cost else 0.0
    )
    total_portfolio_value = cash + total_current_value
    start_cap = float(portfolio["starting_capital"])
    overall_return_pct = ((total_portfolio_value - start_cap) / start_cap) * 100

    prev_val = get_previous_portfolio_value(today_str, start_cap)
    todays_pnl = total_portfolio_value - prev_val

    closed_trades = read_csv_dicts(TRADE_HISTORY_FILE)
    total_realized_pnl = sum(float(t["Rupee Profit"]) for t in closed_trades)

    portfolio["cash"] = round(cash, 2)
    save_portfolio(portfolio)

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

    divider = "━━━━━━━━━━━━━━━"
    date_label = now_ist.strftime("%d %b %Y").upper()
    scan_note = (
        f"🚨 {buys_today} new breakout{'s' if buys_today != 1 else ''}"
        if buys_today > 0
        else "💤 No new breakouts"
    )
    shield_note = "🛡️ Shield ON" if bullish else "🛡️ Shield OFF"
    todays_pnl_pct = (todays_pnl / prev_val) * 100 if prev_val else 0.0
    today_icon = "🟢" if todays_pnl >= 0 else "🔴"

    summary_lines = [
        "📊 DAILY MARKET & PORTFOLIO",
        "",
        date_label,
        "",
        f"{scan_note} | {shield_note}",
        "",
        f"NIFTY 50: {format_inr(nifty_close, decimals=0, symbol='')}",
        "",
        divider,
        "",
        "💼 PORTFOLIO",
        format_inr(total_portfolio_value),
        f"{today_icon} {format_inr(todays_pnl, show_sign=True)} ({todays_pnl_pct:+.2f}%) Today",
        "",
        f"📦 Holdings: {format_inr(total_current_value)}",
        "",
        f"📈 Unrealized: {format_inr(total_unrealized_pnl, show_sign=True)} ({total_unrealized_pct:+.1f}%)",
        f"📉 Realized: {format_inr(total_realized_pnl, show_sign=True)}",
        "",
        f"📂 Open Positions: {len(positions)}",
    ]
    if pos_lines:
        summary_lines.extend([
            "",
            divider,
            "",
            "📋 OPEN POSITIONS",
            "",
        ])
        summary_lines.extend(pos_lines)
        summary_lines.extend([
            divider,
            f"🟢 {profitable_count} PROFITABLE | 🔴 {losing_count} LOSING",
        ])

    send_telegram_alert("\n".join(summary_lines))

    # -----------------------------------------------------------------
    # 4. LAST WORKING DAY OF MONTH -> MONTHLY REPORT
    # -----------------------------------------------------------------
    if is_last_working_day_of_month(now_ist):
        send_monthly_report(
            now_ist,
            portfolio,
            positions,
            total_portfolio_value,
            total_unrealized_pnl,
            nifty_close,
        )

    # -----------------------------------------------------------------
    # 5. UPDATE PUBLIC README.md LIVE SCORECARD
    # -----------------------------------------------------------------
    generate_readme(
        today_str,
        now_ist,
        portfolio,
        positions,
        cash,
        total_invested_cost,
        total_current_value,
        total_unrealized_pnl,
        total_unrealized_pct,
        total_portfolio_value,
        nifty_close,
    )

    if not bullish:
        scan_status = "Market Shield active (new buys skipped)."
        icon = "✅"
    elif scan_failed > 0:
        scan_status = f"Scanned {scanned_ok}/{scanned_ok + scan_failed} candidates ({scan_failed} failed/empty)."
        icon = "⚠️"
    else:
        scan_status = f"Scanned {scanned_ok}/{scanned_ok} candidates with 0 fetch errors."
        icon = "✅"

    send_telegram_alert(
        f"{icon} *SCAN COMPLETE ({today_str})*\n\n"
        f"{scan_status}"
    )

if __name__ == "__main__":
    try:
        run_paper_scan()
    except Exception as exc:
        send_telegram_alert(
            f"🚨 *CRITICAL BOT ERROR:* Scan aborted before completion.\n`{type(exc).__name__}: {exc}`"
        )
        raise
