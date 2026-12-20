"""
Bursa daily dashboard  ->  docs/data.json  (read by docs/index.html)

Part 1  Market regime (WEEKLY): KLCI, FBM100, FBM Small Cap
        Weekly EMA20 > weekly EMA50  = BULL, otherwise BEAR
Part 2  Malaysian stocks (DAILY), no limit on number:
        Golden cross  : daily EMA20 crossed above EMA50 today
        Bottom fishing: daily RSI(14) crossed back above 30 today, price still below EMA50

Data: TradingView public scanner (free, no key). KLCI falls back to Yahoo Finance.
"""
import json, datetime as dt
import requests

MYT = dt.timezone(dt.timedelta(hours=8))
HEADERS = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}
SCAN_MY = "https://scanner.tradingview.com/malaysia/scan"
SCAN_GLOBAL = "https://scanner.tradingview.com/global/scan"

# ---------------- settings you can change ----------------
INDICES = [
    {"name": "FBM KLCI",      "tv": "FTSEMYX:FBMKLCI", "yahoo": "^KLSE"},
    {"name": "FBM 100",       "tv": "FTSEMYX:FBMT100", "yahoo": None},
    {"name": "FBM Small Cap", "tv": "FTSEMYX:FBMSCAP", "yahoo": None},
]
MIN_PRICE = 0.10          # RM, skip penny counters below this
MIN_AVG_VOL = 50_000      # 30-day average volume (shares). 0 = no filter
RSI_LEVEL = 30            # bottom fishing: RSI crosses back above this
# ---------------------------------------------------------

STOCK_COLS = ["name", "description", "close", "change", "volume",
              "average_volume_30d_calc", "EMA20", "EMA50", "RSI",
              "market_cap_basic", "sector"]


def scan(url, body):
    r = requests.post(url, headers=HEADERS, data=json.dumps(body), timeout=60)
    r.raise_for_status()
    return r.json()


def base_filters():
    f = [
        {"left": "type", "operation": "equal", "right": "stock"},
        {"left": "is_primary", "operation": "equal", "right": True},
        {"left": "close", "operation": "egreater", "right": MIN_PRICE},
    ]
    if MIN_AVG_VOL:
        f.append({"left": "average_volume_30d_calc", "operation": "egreater", "right": MIN_AVG_VOL})
    return f


def stock_scan(extra_filters):
    body = {
        "markets": ["malaysia"],
        "symbols": {"query": {"types": []}, "tickers": []},
        "options": {"lang": "en"},
        "columns": STOCK_COLS,
        "filter": base_filters() + extra_filters,
        "sort": {"sortBy": "market_cap_basic", "sortOrder": "desc"},
        "range": [0, 5000],          # effectively no limit
    }
    out = []
    for row in scan(SCAN_MY, body).get("data", []):
        d = dict(zip(STOCK_COLS, row["d"]))
        out.append({
            "symbol": row["s"],                       # e.g. MYX:MAYBANK
            "code": d["name"],
            "company": d["description"],
            "sector": d.get("sector"),
            "close": rnd(d["close"], 3),
            "chg_pct": rnd(d["change"], 2),
            "volume": d["volume"],
            "vol_ratio": rnd(d["volume"] / d["average_volume_30d_calc"], 2)
                         if d.get("average_volume_30d_calc") else None,
            "ema20": rnd(d["EMA20"], 3),
            "ema50": rnd(d["EMA50"], 3),
            "rsi": rnd(d["RSI"], 1),
            "mcap_m": rnd(d["market_cap_basic"] / 1e6, 0) if d.get("market_cap_basic") else None,
        })
    return out


def rnd(x, n):
    return None if x is None else round(float(x), n)


def regime_from(close, e20, e50, source):
    return {
        "close": rnd(close, 2), "ema20_w": rnd(e20, 2), "ema50_w": rnd(e50, 2),
        "gap_pct": rnd((e20 / e50 - 1) * 100, 2),
        "state": "BULL" if e20 > e50 else "BEAR", "source": source,
    }


def index_regimes():
    cols = ["close", "EMA20|1W", "EMA50|1W"]
    tv = {}
    for url in (SCAN_GLOBAL, SCAN_MY):
        try:
            body = {"symbols": {"tickers": [i["tv"] for i in INDICES], "query": {"types": []}},
                    "columns": cols}
            for row in scan(url, body).get("data", []):
                if None not in row["d"]:
                    tv[row["s"]] = row["d"]
            if len(tv) == len(INDICES):
                break
        except Exception as e:
            print("index scan failed on", url, e)

    results = []
    for idx in INDICES:
        r = None
        if idx["tv"] in tv:
            r = regime_from(*tv[idx["tv"]], "TradingView")
        elif idx["yahoo"]:
            r = yahoo_weekly(idx["yahoo"])
        results.append({"name": idx["name"], **(r or {"state": "N/A"})})
    return results


def yahoo_weekly(ticker):
    try:
        import yfinance as yf
        c = yf.download(ticker, period="5y", interval="1wk", auto_adjust=True,
                        progress=False)["Close"].squeeze().dropna()
        e20 = c.ewm(span=20, adjust=False).mean().iloc[-1]
        e50 = c.ewm(span=50, adjust=False).mean().iloc[-1]
        return regime_from(c.iloc[-1], e20, e50, "Yahoo")
    except Exception as e:
        print("yahoo fallback failed", ticker, e)
        return None


def main():
    now = dt.datetime.now(MYT)
    data = {
        "updated": now.strftime("%Y-%m-%d %H:%M MYT"),
        "indices": index_regimes(),
        "golden_cross": stock_scan([
            {"left": "EMA20", "operation": "crosses_above", "right": "EMA50"},
        ]),
        "bottom_fishing": stock_scan([
            {"left": "RSI", "operation": "crosses_above", "right": RSI_LEVEL},
            {"left": "close", "operation": "less", "right": "EMA50"},
        ]),
        "settings": {"min_price": MIN_PRICE, "min_avg_vol": MIN_AVG_VOL, "rsi_level": RSI_LEVEL},
    }

    # keep a 60-day log of counts + names
    try:
        with open("docs/data.json") as f:
            hist = json.load(f).get("history", [])
    except (FileNotFoundError, json.JSONDecodeError):
        hist = []
    today = now.strftime("%Y-%m-%d")
    hist = [h for h in hist if h["date"] != today]
    hist.insert(0, {
        "date": today,
        "regime": {i["name"]: i["state"] for i in data["indices"]},
        "golden_cross": [s["code"] for s in data["golden_cross"]],
        "bottom_fishing": [s["code"] for s in data["bottom_fishing"]],
    })
    data["history"] = hist[:60]

    with open("docs/data.json", "w") as f:
        json.dump(data, f, indent=1)
    print("indices:", [(i["name"], i["state"]) for i in data["indices"]])
    print("golden cross:", len(data["golden_cross"]), "| bottom fishing:", len(data["bottom_fishing"]))


if __name__ == "__main__":
    main()
