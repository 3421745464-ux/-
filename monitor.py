import io, json, os, smtplib, time, urllib.request
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# 品种和周期：在 GitHub 仓库的 Variables 里改 SYMBOL / INTERVAL，多个用逗号分开
SECONDS = {"5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400}
MAX_COMBOS = 12
COIN, INTERVAL, BAR = "ETH", "15m", 900  # 运行时按组合逐个切换


def items(name, default):
    text = (os.environ.get(name) or "").replace("，", ",")
    return list(dict.fromkeys(x.strip() for x in text.split(",") if x.strip())) or [default]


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
        d = get(f"https://fapi.binance.com/fapi/v1/klines?symbol={COIN}USDT&interval={INTERVAL}&limit=500")
        rows = [(k[0] // 1000, *map(float, k[1:5])) for k in d if k[6] / 1000 < now]
        src = "币安永续"
    except Exception as e:
        print("币安不可用，改用OKX:", e)
        d = get(f"https://www.okx.com/api/v5/market/candles?instId={COIN}-USDT-SWAP&bar={INTERVAL.replace('h', 'H')}&limit=300")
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
        top.plot(x, line[start:i + 1], color=c, linewidth=1.3, label=f"EMA{n} {line[i]:.6g}")
    top.set_title(f"{COIN}USDT {INTERVAL}   {close[i]:.6g}")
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


def send(subject, body, pngs):
    user = os.environ["QQ_EMAIL"]
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, user
    msg.set_content(body)
    images = "".join(f'<p><img src="cid:chart{n}" style="max-width:100%"></p>' for n in range(len(pngs)))
    msg.add_alternative(f'<pre style="font-size:15px">{body}</pre>{images}', subtype="html")
    for n, png in enumerate(pngs):
        msg.get_payload()[1].add_related(png, "image", "png", cid=f"<chart{n}>")
    with smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=30) as s:
        s.login(user, os.environ["QQ_AUTH_CODE"])
        s.send_message(msg)


def check(last_bar):
    """检查当前组合：发出新信号邮件，返回汇报用的文字、图表和最新K线时间"""
    rows, src = candles()
    close = [r[4] for r in rows]
    lines = ema(close, 5), ema(close, 21), ema(close, 55)
    e5, e21, e55 = lines
    states = [align(*x) for x in zip(*lines)]
    name = f"{COIN} {INTERVAL}"

    def info(i):
        return (f"【{name}】{NAMES[states[i]]}\n"
                f"K线收盘时间(北京): {bj(rows[i][0] + BAR)}\n收盘价: {close[i]:.6g}\n"
                f"EMA5: {e5[i]:.6g}\nEMA21: {e21[i]:.6g}\nEMA55: {e55[i]:.6g}\n"
                f"数据来源: {src}")

    # 逐根检查上次运行之后的K线，避免运行延迟导致漏报
    if last_bar:
        for i in range(1, len(rows)):
            if rows[i][0] > last_bar and states[i] != states[i - 1] and states[i] != "none":
                send(f"{name} 出现{NAMES[states[i]]} {close[i]:.6g}", info(i), [chart(rows, lines, i)])

    n = max(1, REPORT // BAR)
    change = (close[-1] / close[-1 - n] - 1) * 100
    text = info(-1) + f"\n近{n * BAR // 3600}小时涨跌: {change:+.2f}%"
    return text, chart(rows, lines, len(rows) - 1), rows[-1][0]


def main():
    global COIN, INTERVAL, BAR
    try:
        with open(STATE) as f:
            old = json.load(f)
    except FileNotFoundError:
        old = {}
    bars = old.get("bars", {})
    if "last_bar" in old:  # 兼容旧版记录
        bars[old.get("key", "ETH_15m")] = old["last_bar"]

    coins = [c.upper().removesuffix("USDT") for c in items("SYMBOL", "ETH")]
    combos = [(c, i.lower()) for c in coins for i in items("INTERVAL", "15m")]
    new_bars, texts, pngs, errors = {}, [], [], []
    for COIN, INTERVAL in combos[:MAX_COMBOS]:
        key = f"{COIN}_{INTERVAL}"
        try:
            BAR = SECONDS[INTERVAL]
            text, png, new_bars[key] = check(bars.get(key))
            texts.append(text)
            pngs.append(png)
        except Exception as e:
            print(key, "失败:", repr(e))
            errors.append(f"{COIN} {INTERVAL} 获取失败，请检查名称是否填对")
            if key in bars:
                new_bars[key] = bars[key]
    if len(combos) > MAX_COMBOS:
        errors.append(f"组合超过 {MAX_COMBOS} 个，多出的没有监控")
    if not texts:
        raise SystemExit("\n".join(errors))

    slot = int(time.time() // REPORT)
    if slot != old.get("slot") or os.environ.get("FORCE") == "true":
        send(f"定时汇报: {len(texts)}个监控", "\n\n".join(texts + errors), pngs)

    with open(STATE, "w") as f:
        json.dump({"bars": new_bars, "slot": slot}, f)


if __name__ == "__main__":
    main()
