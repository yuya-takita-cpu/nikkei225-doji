import os
import io
import re
import datetime
import requests
import pandas as pd
import yfinance as yf

WEBHOOK_URL = os.environ.get("WEBHOOK_URL")

def get_nikkei225_tickers():
    url = "https://ja.wikipedia.org/wiki/%E6%97%A5%E7%B5%8C%E5%B9%B3%E5%9D%87%E6%A0%AA%E4%BE%A1"
    headers = {"User-Agent": "Mozilla/5.0"}
    res = requests.get(url, headers=headers)
    # StringIOで包むことでpandasのOSErrorを回避
    tables = pd.read_html(io.StringIO(res.text))
    
    tickers = {}
    for df in tables:
        cols = [str(c) for c in df.columns]
        if any("証券コード" in c for c in cols):
            code_col = [c for c in df.columns if "証券コード" in str(c)][0]
            name_col = [c for c in df.columns if "銘柄" in str(c)][0]
            for _, row in df.iterrows():
                code = str(row[code_col]).strip()
                # 4桁の数字、または285Aのような英数字4桁の証券コードに対応
                if re.match(r"^[0-9A-Z]{4}$", code):
                    tickers[f"{code}.T"] = str(row[name_col]).strip()
    return tickers

def is_bullish_doji(row):
    o = float(row["Open"])
    h = float(row["High"])
    l = float(row["Low"])
    c = float(row["Close"])
    
    if o <= 0:
        return False
        
    body = c - o
    body_pct = (body / o) * 100.0
    
    # 条件1: 0% 〜 +1.0% の陽線（同時線含む）
    if not (0.0 <= body_pct <= 1.0):
        return False
        
    # 条件2: 上ヒゲ・下ヒゲがともにある
    upper_shadow = h - c
    lower_shadow = o - l
    if upper_shadow <= 0 or lower_shadow <= 0:
        return False
        
    # 条件3: 上下ヒゲの合計が実体の2倍以上
    if (upper_shadow + lower_shadow) < (body * 2):
        return False
        
    return True

def main():
    tickers = get_nikkei225_tickers()
    if not tickers:
        print("銘柄リストの取得に失敗しました。")
        return

    print(f"{len(tickers)}銘柄の月足データを取得中...")
    data = yf.download(
        list(tickers.keys()),
        period="4mo",
        interval="1mo",
        group_by="ticker",
        progress=False,
        threads=True
    )

    matched = []
    jst = datetime.timezone(datetime.timedelta(hours=9))
    today = datetime.datetime.now(jst).date()
    current_ym = today.strftime("%Y-%m")

    for ticker, name in tickers.items():
        try:
            df = data[ticker].dropna(subset=["Open", "High", "Low", "Close"])
            df = df[df.index.strftime("%Y-%m") <= current_ym]
            
            if len(df) < 2:
                continue
                
            prev_month = df.iloc[-2]
            curr_month = df.iloc[-1]
            
            if is_bullish_doji(prev_month) and is_bullish_doji(curr_month):
                p_pct = ((curr_month["Close"] - curr_month["Open"]) / curr_month["Open"]) * 100
                p_prev_pct = ((prev_month["Close"] - prev_month["Open"]) / prev_month["Open"]) * 100
                ym1 = prev_month.name.strftime("%Y/%m")
                ym2 = curr_month.name.strftime("%Y/%m")
                code_num = ticker.replace(".T", "")
                matched.append(
                    f"・**{code_num} {name}**\n"
                    f"  └ {ym1}: +{p_prev_pct:.2f}% / {ym2}: +{p_pct:.2f}% (終値: {curr_month['Close']:,.0f}円)"
                )
        except Exception:
            continue

    header = f"📊 **【日経225】月足2本連続 十字線アラート（{current_ym}末確定）**\n条件：実体 0〜+1.0% の陽線＋上下ヒゲ\n\n"
    if matched:
        body_text = "\n".join(matched)
    else:
        body_text = "今月は条件に該当する銘柄はありませんでした。"

    message = header + body_text
    print(message)

    if WEBHOOK_URL:
        payload = {"content": message, "text": message}
        res = requests.post(WEBHOOK_URL, json=payload)
        print(f"Webhook送信ステータス: {res.status_code}")

if __name__ == "__main__":
    main()
