import json, os, smtplib, time, urllib.request
from datetime import datetime, timezone, timedelta
from email.mime.text import MIMEText

BAR = 15 * 60          # K线周期：15分钟
REPORT = 3 * 60 * 60   # 定时汇报：3小时
STATE = "state.json"
NAMES = {"bull": "多头排列", "bear": "空头排列", "none": "未形成排列"}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def candles():
    """返回已收盘K线 [(开盘时间秒, 收盘价)], 从旧到新"""
    now = time.time()
    try:
        d = get("https://fapi.binance.com/fapi/v1/klines?symbol=ETHUSDT&interval=15m&limit=500")
        rows = [(k[0] // 1000, float(k[4])) for k in d if k[6] / 1000 < now]
        src = "币安永续"
    except Exception as e:
        print("币安不可用，改用OKX:", e)
        d = get("https://www.okx.com/api/v5/market/candles?instId=ETH-USDT-SWAP&bar=15m&limit=300")
        rows = [(int(k[0]) // 1000, float(k[4])) for k in reversed(d["data"]) if k[8] == "1"]
        src = "OKX永续"
    if len(rows) < 200 or now - rows[-1][0] > 4 * BAR:
        raise RuntimeError("行情数据不足或过旧")
    return rows, src


def ema(values, n):
    k, out = 2 / (n + 1), [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def align(a, b, c):
    if a > b > c:
        return "bull"
    if a < b < c:
        return "bear"
    return "none"


def bj(ts):
    return datetime.fromtimestamp(ts, timezone(timedelta(hours=8))).strftime("%m-%d %H:%M")


def send(subject, body):
    user = os.environ["QQ_EMAIL"]
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = subject, user, user
    with smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=30) as s:
        s.login(user, os.environ["QQ_AUTH_CODE"])
        s.send_message(msg)


def main():
    rows, src = candles()
    close = [c for _, c in rows]
    e5, e21, e55 = ema(close, 5), ema(close, 21), ema(close, 55)
    states = [align(*x) for x in zip(e5, e21, e55)]

    try:
        with open(STATE) as f:
            old = json.load(f)
    except FileNotFoundError:
        old = {}

    def info(i):
        return (f"K线收盘时间(北京): {bj(rows[i][0] + BAR)}\n收盘价: {close[i]:.2f}\n"
                f"EMA5: {e5[i]:.2f}\nEMA21: {e21[i]:.2f}\nEMA55: {e55[i]:.2f}\n"
                f"状态: {NAMES[states[i]]}\n数据来源: {src}")

    # 逐根检查上次运行之后的K线，避免运行延迟导致漏报
    if "last_bar" in old:
        for i in range(1, len(rows)):
            if rows[i][0] > old["last_bar"] and states[i] != states[i - 1] and states[i] != "none":
                send(f"ETH 15分钟出现{NAMES[states[i]]} {close[i]:.2f}", info(i))

    slot = int(time.time() // REPORT)
    if slot != old.get("slot") or os.environ.get("FORCE") == "true":
        change = (close[-1] / close[-13] - 1) * 100
        send(f"ETH 定时汇报: {NAMES[states[-1]]} {close[-1]:.2f}",
             info(-1) + f"\n近3小时涨跌: {change:+.2f}%")

    with open(STATE, "w") as f:
        json.dump({"last_bar": rows[-1][0], "slot": slot}, f)


if __name__ == "__main__":
    main()
