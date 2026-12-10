import json
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
import yfinance as yf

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


def get_quote(symbol):
    try:
        hist = yf.Ticker(symbol).history(period="5d").dropna(subset=["Close"])
        if len(hist) == 0:
            return None
        latest = hist.iloc[-1]
        prev = hist.iloc[-2] if len(hist) >= 2 else latest
        close = round(float(latest["Close"]), 2)
        prev_close = float(prev["Close"])
        change = round(close - prev_close, 2)
        change_pct = round((change / prev_close) * 100, 2) if prev_close else 0.0
        high = round(float(latest["High"]), 2)
        low = round(float(latest["Low"]), 2)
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
    histories = {}
    quotes = {}

    for item in ALL_ETFS:
        ticker = yf.Ticker(item["id"])
        hist = ticker.history(period="15d").dropna(subset=["Close"])
        histories[item["id"]] = hist

        latest = hist.iloc[-1]
        prev = hist.iloc[-2] if len(hist) >= 2 else latest

        close_price = round(float(latest["Close"]), 2)
        prev_close = float(prev["Close"])
        change = round(close_price - prev_close, 2)
        change_pct = round((change / prev_close) * 100, 2) if prev_close else 0.0
        vol_lots = int(round(float(latest["Volume"]) / 1000))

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
    taiex_hist = yf.Ticker("^TWII").history(period="15d").dropna(subset=["Close"])
    recent_dates = taiex_hist.index[-6:]

    chart_points = []
    base_taiex = float(taiex_hist.loc[recent_dates[0], "Close"])
    base_brother = 0.0
    base_father = 0.0
    base_combined = 0.0

    def calc_val_at(holdings, dt):
        val = 0.0
        for item in holdings:
            h = histories[item["id"]]
            sub = h.loc[:dt]
            c = float(sub.iloc[-1]["Close"]) if len(sub) > 0 else float(h.iloc[0]["Close"])
            val += c * item["lots"] * 1000
        return val

    for idx, dt in enumerate(recent_dates):
        t_close = float(taiex_hist.loc[dt, "Close"])
        b_val = calc_val_at(BROTHER_HOLDINGS, dt)
        f_val = calc_val_at(FATHER_HOLDINGS, dt)
        c_val = b_val + f_val

        if idx == 0:
            base_brother = b_val
            base_father = f_val
            base_combined = c_val

        chart_points.append({
            "date": dt.strftime("%m/%d"),
            "lu": round(((c_val - base_combined) / base_combined) * 100, 2) if base_combined else 0.0,
            "brother": round(((b_val - base_brother) / base_brother) * 100, 2) if base_brother else 0.0,
            "father": round(((f_val - base_father) / base_father) * 100, 2) if base_father else 0.0,
            "taiex": round(((t_close - base_taiex) / base_taiex) * 100, 2) if base_taiex else 0.0,
        })

    latest_date_str = recent_dates[-1].strftime("%Y/%m/%d")
    taiex_latest_row = taiex_hist.iloc[-1]
    taiex_prev_row = taiex_hist.iloc[-2]
    taiex_close = round(float(taiex_latest_row["Close"]), 2)
    taiex_prev = float(taiex_prev_row["Close"])
    taiex_diff = round(taiex_close - taiex_prev, 2)
    taiex_diff_pct = round((taiex_diff / taiex_prev) * 100, 2)
    taiex_high = round(float(taiex_latest_row["High"]), 2)
    taiex_low = round(float(taiex_latest_row["Low"]), 2)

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
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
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
