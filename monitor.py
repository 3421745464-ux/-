import io, json, os, smtplib, time, urllib.request
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BAR = 15 * 60          # K线周期：15分钟
REPORT = 3 * 60 * 60   # 定时汇报：3小时
STATE = "state.json"
NAMES = {"bull": "多头排列", "bear": "空头排列", "none": "未形成排列"}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def candles():
    """返回已收盘K线 [(开盘时间秒, 开, 高, 低, 收)], 从旧到新"""
    now = time.time()
    try:
        d = get("https://fapi.binance.com/fapi/v1/klines?symbol=ETHUSDT&interval=15m&limit=500")
        rows = [(k[0] // 1000, *map(float, k[1:5])) for k in d if k[6] / 1000 < now]
        src = "币安永续"
    except Exception as e:
        print("币安不可用，改用OKX:", e)
        d = get("https://www.okx.com/api/v5/market/candles?instId=ETH-USDT-SWAP&bar=15m&limit=300")
        rows = [(int(k[0]) // 1000, *map(float, k[1:5])) for k in reversed(d["data"]) if k[8] == "1"]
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


def chart(rows, lines, i):
    """画到第 i 根K线为止的最近96根（24小时），返回PNG"""
    start = max(0, i - 95)
    part = rows[start:i + 1]
    x = range(len(part))
    close = [r[4] for r in rows]
    dif = [a - b for a, b in zip(ema(close, 12), ema(close, 26))]
    dea = ema(dif, 9)

    plt.style.use("dark_background")
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(8, 8), sharex=True,
                                      gridspec_kw={"height_ratios": [3, 1]})
    colors = ["#089981" if r[4] >= r[1] else "#f23645" for r in part]
    top.vlines(x, [r[3] for r in part], [r[2] for r in part], colors=colors, linewidth=1)
    top.bar(x, [max(abs(r[4] - r[1]), 0.05) for r in part],
            bottom=[min(r[1], r[4]) for r in part], color=colors, width=0.7)
    for line, n, c in zip(lines, (5, 21, 55), ("#9c27b0", "#ffeb3b", "#2196f3")):
        top.plot(x, line[start:i + 1], color=c, linewidth=1.3, label=f"EMA{n} {line[i]:.2f}")
    top.set_title(f"ETHUSDT 15m   {close[i]:.2f}")
    top.legend(loc="upper left")
    top.yaxis.tick_right()

    hist = [dif[j] - dea[j] for j in range(start, i + 1)]
    bottom.bar(x, hist, color=["#26a69a" if v >= 0 else "#ff5252" for v in hist])
    bottom.plot(x, dif[start:i + 1], color="#2962ff", linewidth=1, label="DIF")
    bottom.plot(x, dea[start:i + 1], color="#ff6d00", linewidth=1, label="DEA")
    bottom.legend(loc="upper left")
    bottom.yaxis.tick_right()
    ticks = list(range(len(part) - 1, -1, -16))[::-1]
    bottom.set_xticks(ticks, [bj(part[t][0] + BAR) for t in ticks], fontsize=8)
    for ax in (top, bottom):
        ax.grid(alpha=0.15)

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", dpi=130)
    plt.close(fig)
    return buf.getvalue()


def send(subject, body, png):
    user = os.environ["QQ_EMAIL"]
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, user
    msg.set_content(body)
    msg.add_alternative(f'<pre style="font-size:15px">{body}</pre>'
                        '<img src="cid:chart" style="max-width:100%">', subtype="html")
    msg.get_payload()[1].add_related(png, "image", "png", cid="<chart>")
    with smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=30) as s:
        s.login(user, os.environ["QQ_AUTH_CODE"])
        s.send_message(msg)


def main():
    rows, src = candles()
    close = [r[4] for r in rows]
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
                send(f"ETH 15分钟出现{NAMES[states[i]]} {close[i]:.2f}", info(i), chart(rows, (e5, e21, e55), i))

    slot = int(time.time() // REPORT)
    if slot != old.get("slot") or os.environ.get("FORCE") == "true":
        change = (close[-1] / close[-13] - 1) * 100
        send(f"ETH 定时汇报: {NAMES[states[-1]]} {close[-1]:.2f}",
             info(-1) + f"\n近3小时涨跌: {change:+.2f}%",
             chart(rows, (e5, e21, e55), len(rows) - 1))

    with open(STATE, "w") as f:
        json.dump({"last_bar": rows[-1][0], "slot": slot}, f)


if __name__ == "__main__":
    main()
