import json
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

# 115/12/03 資產重組後分帳庫存（57張過戶大哥 + 14張賣出變現 + 12張父親保留 = 原83張）
ALL_ETFS = [
    {"id": "0056.TW", "name": "元大高股息"},
    {"id": "00919.TW", "name": "群益台灣精選高息"},
    {"id": "00713.TW", "name": "元大台灣高息低波"},
    {"id": "00878.TW", "name": "國泰永續高股息"},
    {"id": "00918.TW", "name": "大華優利高填息30"},
]

BROTHER_HOLDINGS = [
    {"id": "0056.TW", "name": "元大高股息", "lots": 11},
    {"id": "00919.TW", "name": "群益台灣精選高息", "lots": 15},
    {"id": "00713.TW", "name": "元大台灣高息低波", "lots": 7},
    {"id": "00878.TW", "name": "國泰永續高股息", "lots": 14},
    {"id": "00918.TW", "name": "大華優利高填息30", "lots": 10},
]

FATHER_HOLDINGS = [
    {"id": "0056.TW", "name": "元大高股息", "lots": 9},
    {"id": "00713.TW", "name": "元大台灣高息低波", "lots": 3},
]

BROTHER_BASELINE_VALUE = 2093830  # 115/12/02 國稅局贈與核定總價額 (57張)
FATHER_BASELINE_VALUE = 611280    # 115/12/02 父親保留庫存基準市值 (12張)
BASELINE_VALUE = BROTHER_BASELINE_VALUE + FATHER_BASELINE_VALUE  # 2,705,110 (合計69張)

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def fetch_yahoo_chart(symbol, range_str="1mo"):
    """使用 Yahoo Finance Chart API（零外部套件依賴，本機與 GitHub Actions 皆可直接執行）"""
    enc = urllib.parse.quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{enc}?range={range_str}&interval=1d"
    req = urllib.request.Request(url, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    result = raw["chart"]["result"][0]
    meta = result.get("meta", {})
    timestamps = result.get("timestamp") or []
    quote = result["indicators"]["quote"][0]
    closes = quote.get("close") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    vols = quote.get("volume") or []

    tz_tw = timezone(timedelta(hours=8))
    rows = []
    seen_dates = {}
    for ts, c, h, l, v in zip(timestamps, closes, highs, lows, vols):
        if c is None:
            continue
        dt_str = datetime.fromtimestamp(ts, tz=tz_tw).strftime("%Y-%m-%d")
        row = {
            "date": dt_str,
            "close": float(c),
            "high": float(h) if h is not None else float(c),
            "low": float(l) if l is not None else float(c),
            "volume": float(v) if v is not None else 0.0,
        }
        if dt_str in seen_dates:
            rows[seen_dates[dt_str]] = row
        else:
            seen_dates[dt_str] = len(rows)
            rows.append(row)
    return rows, meta


def fetch_exact_prev_close(symbol):
    """透過 range=1d 取得精準的前一交易日收盤價，避免多日歷史 K 棒偶爾漏日前一天造成漲跌誤算"""
    try:
        _, meta = fetch_yahoo_chart(symbol, "1d")
        val = meta.get("chartPreviousClose") or meta.get("previousClose")
        return float(val) if val is not None else None
    except Exception:
        return None


def get_quote(symbol):
    try:
        rows, _ = fetch_yahoo_chart(symbol, "10d")
        if not rows:
            return None
        latest = rows[-1]
        prev_close = rows[-2]["close"] if len(rows) >= 2 else latest["close"]
        close = round(latest["close"], 2)
        change = round(close - prev_close, 2)
        change_pct = round((change / prev_close) * 100, 2) if prev_close else 0.0
        high = round(latest["high"], 2)
        low = round(latest["low"], 2)
        return {
            "close": close,
            "change": change,
            "change_pct": change_pct,
            "high": high,
            "low": low,
            "range": round(high - low, 2),
        }
    except Exception as e:
        print(f"抓取 {symbol} 失敗: {e}")
        return None


def build_account_summary(holdings, quotes, baseline_val):
    etfs = []
    total_val = 0
    total_lots = 0
    for item in holdings:
        q = quotes[item["id"]]
        market_val = int(round(q["close"] * item["lots"] * 1000))
        total_val += market_val
        total_lots += item["lots"]
        etfs.append({
            "id": item["id"],
            "name": item["name"],
            "lots": item["lots"],
            "close": q["close"],
            "change": q["change"],
            "change_pct": q["change_pct"],
            "market_val": market_val,
            "volume": q["volume"],
        })

    for etf in etfs:
        etf["weight"] = round((etf["market_val"] / total_val) * 100, 2) if total_val else 0.0

    diff = total_val - baseline_val
    diff_pct = round((diff / baseline_val) * 100, 2) if baseline_val else 0.0
    return {
        "total_lots": total_lots,
        "total_value": total_val,
        "baseline_value": baseline_val,
        "baseline_diff": diff,
        "baseline_diff_pct": diff_pct,
        "etfs": etfs,
    }


def fetch_stock_data():
    taiex_rows, _ = fetch_yahoo_chart("^TWII", "1mo")
    recent_taiex = taiex_rows[-6:]
    prev_trade_date = taiex_rows[-2]["date"] if len(taiex_rows) >= 2 else None

    histories = {}
    quotes = {}

    for item in ALL_ETFS:
        rows, _ = fetch_yahoo_chart(item["id"], "1mo")
        latest = rows[-1]
        has_prev_row = prev_trade_date and any(r["date"] == prev_trade_date for r in rows)
        if has_prev_row:
            prev_close = rows[-2]["close"] if len(rows) >= 2 else latest["close"]
        else:
            exact_prev = fetch_exact_prev_close(item["id"])
            prev_close = exact_prev if exact_prev is not None else (rows[-2]["close"] if len(rows) >= 2 else latest["close"])
            # 若 Yahoo 歷史日線剛好漏掉前一交易日，用 exact_prev 補上該日點位讓走勢圖更準確
            if prev_trade_date and exact_prev is not None:
                rows.append({
                    "date": prev_trade_date,
                    "close": exact_prev,
                    "high": exact_prev,
                    "low": exact_prev,
                    "volume": 0.0,
                })
                rows.sort(key=lambda r: r["date"])

        histories[item["id"]] = rows

        close_price = round(latest["close"], 2)
        change = round(close_price - prev_close, 2)
        change_pct = round((change / prev_close) * 100, 2) if prev_close else 0.0
        vol_lots = int(round(latest["volume"] / 1000))

        quotes[item["id"]] = {
            "close": close_price,
            "change": change,
            "change_pct": change_pct,
            "volume": vol_lots,
        }

    brother_data = build_account_summary(BROTHER_HOLDINGS, quotes, BROTHER_BASELINE_VALUE)
    father_data = build_account_summary(FATHER_HOLDINGS, quotes, FATHER_BASELINE_VALUE)

    brother_map = {h["id"]: h["lots"] for h in BROTHER_HOLDINGS}
    father_map = {h["id"]: h["lots"] for h in FATHER_HOLDINGS}

    total_value = brother_data["total_value"] + father_data["total_value"]
    total_lots = brother_data["total_lots"] + father_data["total_lots"]
    combined_etfs = []
    for item in ALL_ETFS:
        b_lots = brother_map.get(item["id"], 0)
        f_lots = father_map.get(item["id"], 0)
        lots = b_lots + f_lots
        q = quotes[item["id"]]
        market_val = int(round(q["close"] * lots * 1000))
        combined_etfs.append({
            "id": item["id"],
            "name": item["name"],
            "lots": lots,
            "lots_brother": b_lots,
            "lots_father": f_lots,
            "close": q["close"],
            "change": q["change"],
            "change_pct": q["change_pct"],
            "market_val": market_val,
            "volume": q["volume"],
            "weight": round((market_val / total_value) * 100, 2) if total_value else 0.0,
        })

    # 台灣加權指數 (^TWII) 與雙帳戶近一週累計報酬曲線
    chart_points = []
    base_taiex = recent_taiex[0]["close"]
    base_brother = 0.0
    base_father = 0.0
    base_combined = 0.0

    def calc_val_at(holdings, target_date):
        val = 0.0
        for item in holdings:
            rows = histories[item["id"]]
            matched = [r["close"] for r in rows if r["date"] <= target_date]
            c = matched[-1] if matched else rows[0]["close"]
            val += c * item["lots"] * 1000
        return val

    for idx, t_row in enumerate(recent_taiex):
        dt = t_row["date"]
        t_close = t_row["close"]
        b_val = calc_val_at(BROTHER_HOLDINGS, dt)
        f_val = calc_val_at(FATHER_HOLDINGS, dt)
        c_val = b_val + f_val

        if idx == 0:
            base_brother = b_val
            base_father = f_val
            base_combined = c_val

        chart_points.append({
            "date": dt[5:].replace("-", "/"),
            "lu": round(((c_val - base_combined) / base_combined) * 100, 2) if base_combined else 0.0,
            "brother": round(((b_val - base_brother) / base_brother) * 100, 2) if base_brother else 0.0,
            "father": round(((f_val - base_father) / base_father) * 100, 2) if base_father else 0.0,
            "taiex": round(((t_close - base_taiex) / base_taiex) * 100, 2) if base_taiex else 0.0,
        })

    latest_date_str = recent_taiex[-1]["date"].replace("-", "/")
    taiex_latest = taiex_rows[-1]
    taiex_prev = taiex_rows[-2]["close"]
    taiex_close = round(taiex_latest["close"], 2)
    taiex_diff = round(taiex_close - taiex_prev, 2)
    taiex_diff_pct = round((taiex_diff / taiex_prev) * 100, 2) if taiex_prev else 0.0
    taiex_high = round(taiex_latest["high"], 2)
    taiex_low = round(taiex_latest["low"], 2)

    macro = {
        "tsmc": get_quote("2330.TW"),
        "us10y": get_quote("^TNX"),
        "dxy": get_quote("DX-Y.NYB"),
        "usdtwd": get_quote("TWD=X"),
        "nasdaq": get_quote("^IXIC"),
        "sox": get_quote("^SOX"),
    }

    return {
        "trade_date": latest_date_str,
        "total_lots": total_lots,
        "total_value": total_value,
        "baseline_value": BASELINE_VALUE,
        "baseline_diff": total_value - BASELINE_VALUE,
        "baseline_diff_pct": round(((total_value - BASELINE_VALUE) / BASELINE_VALUE) * 100, 2),
        "brother": brother_data,
        "father": father_data,
        "taiex": {
            "close": taiex_close,
            "change": taiex_diff,
            "change_pct": taiex_diff_pct,
            "high": taiex_high,
            "low": taiex_low,
            "range": round(taiex_high - taiex_low, 2),
        },
        "macro": macro,
        "etfs": combined_etfs,
        "chart": chart_points,
    }


def fetch_yahoo_news():
    news_list = []
    try:
        query = urllib.parse.quote("site:tw.stock.yahoo.com 台股 OR ETF OR 高股息")
        url = f"https://news.google.com/rss/search?q={query}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
        req = urllib.request.Request(url, headers=HTTP_HEADERS)
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        for item in root.findall("./channel/item")[:5]:
            title = (item.findtext("title") or "").replace(" - Yahoo奇摩股市", "").replace(" - Yahoo", "")
            link = item.findtext("link") or "#"
            pub_date = item.findtext("pubDate") or ""
            news_list.append({"title": title, "link": link, "pubDate": pub_date})
    except Exception as e:
        print(f"抓取新聞失敗: {e}")
    return news_list


if __name__ == "__main__":
    tz_tw = timezone(timedelta(hours=8))
    now_tw = datetime.now(tz_tw).strftime("%Y年%m月%d日 %H:%M")

    output = fetch_stock_data()
    output["updated_at"] = now_tw
    output["news"] = fetch_yahoo_news()

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(
        f"更新完成！資料日期: {output['trade_date']}，"
        f"大哥(57張): ${output['brother']['total_value']:,}，"
        f"父親(12張): ${output['father']['total_value']:,}"
    )
