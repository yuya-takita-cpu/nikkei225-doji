import os
import io
import re
import time
import datetime
import requests
import pandas as pd
import yfinance as yf
from bs4 import BeautifulSoup
from urllib.parse import urljoin

WEBHOOK_URL = os.environ.get("WEBHOOK_URL")
LINE_TOKEN = os.environ.get("LINE_TOKEN")
LINE_USER_ID = os.environ.get("LINE_USER_ID")

def get_all_jpx_tickers():
    """JPXの統計ページから最新の東証上場銘柄一覧Excelのリンクを自動取得して読み込む"""
    page_url = "https://www.jpx.co.jp/markets/statistics-equities/misc/01.html"
    headers = {"User-Agent": "Mozilla/5.0"}
    res = requests.get(page_url, headers=headers)
    res.raise_for_status()
    res.encoding = res.apparent_encoding

    soup = BeautifulSoup(res.text, "html.parser")
    excel_url = None
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "data_j.xls" in href:
            excel_url = urljoin(page_url, href)
            break

    if not excel_url:
        raise ValueError("JPXページから銘柄一覧Excelのリンクが見つかりませんでした。")

    print(f"銘柄一覧を取得中: {excel_url}")
    xls_res = requests.get(excel_url, headers=headers)
    xls_res.raise_for_status()
    
    df = pd.read_excel(io.BytesIO(xls_res.content))
    
    tickers = {}
    for _, row in df.iterrows():
        code = str(row["コード"]).strip()
        name = str(row["銘柄名"]).strip()
        market = str(row["市場・商品区分"]).strip()
        
        if "内国株式" not in market:
            continue
            
        if re.match(r"^[0-9A-Z]{4}$", code):
            tickers[f"{code}.T"] = f"{name} ({market.replace('（内国株式）', '')})"
            
    return tickers

def is_bullish_doji(row):
    """1本のローソク足が『やや陽線（0〜+1%）の十字線』か判定する"""
    o = float(row["Open"])
    h = float(row["High"])
    l = float(row["Low"])
    c = float(row["Close"])
    
    if o <= 0:
        return False
        
    body = c - o
    body_pct = (body / o) * 100.0
    
    if not (0.0 <= body_pct <= 1.0):
        return False
        
    upper_shadow = h - c
    lower_shadow = o - l
    if upper_shadow <= 0 or lower_shadow <= 0:
        return False
        
    if (upper_shadow + lower_shadow) < (body * 2):
        return False
        
    return True

def send_discord_messages(header, lines):
    if not WEBHOOK_URL:
        return
    current_msg = header
    for line in lines:
        if len(current_msg) + len(line) + 2 > 1900:
            requests.post(WEBHOOK_URL, json={"content": current_msg})
            time.sleep(1)
            current_msg = ""
        current_msg += line + "\n"
    if current_msg.strip():
        requests.post(WEBHOOK_URL, json={"content": current_msg})

def send_line_messages(header, lines):
    """LINE Messaging APIでプッシュ通知を送る（1通4500文字以内・最大5吹き出しまで1リクエストで送信）"""
    if not (LINE_TOKEN and LINE_USER_ID):
        return
    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {LINE_TOKEN}"
    }
    # LINE用に太字記号(**)を除去して読みやすく整形
    clean_header = header.replace("**", "")
    clean_lines = [l.replace("**", "") for l in lines]

    chunks = []
    current_msg = clean_header
    for line in clean_lines:
        if len(current_msg) + len(line) + 2 > 4500:
            chunks.append(current_msg.strip())
            current_msg = ""
        current_msg += line + "\n"
    if current_msg.strip():
        chunks.append(current_msg.strip())

    # 1回のAPIリクエストで最大5吹き出しまでまとめて送信（無料枠の節約）
    for i in range(0, len(chunks), 5):
        batch = [{"type": "text", "text": text} for text in chunks[i:i+5]]
        res = requests.post(url, headers=headers, json={"to": LINE_USER_ID, "messages": batch})
        print(f"LINE送信ステータス: {res.status_code}")
        time.sleep(1)

def main():
    tickers = get_all_jpx_tickers()
    if not tickers:
        print("銘柄リストの取得に失敗しました。")
        return

    all_keys = list(tickers.keys())
    total = len(all_keys)
    print(f"東証上場 {total}銘柄の月足データを取得中...")

    jst = datetime.timezone(datetime.timedelta(hours=9))
    today = datetime.datetime.now(jst).date()
    current_ym = today.strftime("%Y-%m")

    matched = []
    chunk_size = 200

    for i in range(0, total, chunk_size):
        chunk = all_keys[i:i + chunk_size]
        print(f"進捗: {min(i + chunk_size, total)} / {total} 銘柄処理中...")
        try:
            data = yf.download(
                chunk,
                period="4mo",
                interval="1mo",
                group_by="ticker",
                progress=False,
                threads=True
            )
        except Exception as e:
            print(f"チャンク取得エラー: {e}")
            continue

        for ticker in chunk:
            name = tickers[ticker]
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
        time.sleep(1)

    header = f"📊 **【東証全上場銘柄（{total}社）】月足2本連続 十字線アラート（{current_ym}末確定）**\n条件：実体 0〜+1.0% の陽線＋上下ヒゲ\n\n"
    if not matched:
        matched = ["今月は条件に該当する銘柄はありませんでした。"]

    print(header + "\n".join(matched))
    send_discord_messages(header, matched)
    send_line_messages(header, matched)
    print(f"完了！該当銘柄数: {len(matched)}件")

if __name__ == "__main__":
    main()
