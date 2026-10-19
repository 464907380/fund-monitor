# -*- coding: utf-8 -*-
"""个股状态分类器：识别当前处于五种状态之一，并附带该股历史同态统计。

五态：
  healthy   🟢 健康上行    动量正、量能配合、未过热
  overbought 🔴 过热回调    RSI>70 且偏离MA20 >15%，短期回调风险高
  oversold  🟠 超跌待反    10日跌幅>8%，历史上此类状态后续常有修复
  sideways  ⚪ 震荡整理    无明显趋势，量能萎缩
  deteriorating ⚫ 走弱恶化 连续下跌+缩量+跌破关键支撑

每个状态附带该股自身历史同态出现次数与后续表现统计。
"""
from __future__ import annotations

import math

# ── 阈值 ──
_RSI_OVERBOUGHT = 70.0
_M20_OVERHEAT = 15.0      # 近20日涨幅超过此值 → 过热
_D10_OVERSOLD = -8.0      # 近10日跌幅超过此值 → 超跌
_D10_DEEP = -12.0         # 更深超跌
_TREND_UP_PCT = 8.0       # 近20日涨幅超此值 → 强势趋势
_CONSEC_DOWN = 4          # 连续下跌天数
_VOL_SHRINK_RATIO = 0.6   # 近5日量 / 近20日量 < 此值 → 缩量


def _pct(a: float, b: float) -> float:
    return (a / b - 1.0) * 100.0 if b else 0.0


def _rsi(closes: list[float], n: int = 14) -> float:
    if len(closes) <= n:
        return 50.0
    gains = losses = 0.0
    for i in range(-n, 0):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    if gains + losses == 0:
        return 50.0
    if losses == 0:
        return 100.0
    if gains == 0:
        return 0.0
    rs = (gains / n) / (losses / n)
    return 100.0 - 100.0 / (1.0 + rs)


def classify_state(kl: list[dict]) -> dict | None:
    """对单只个股进行五态分类。

    kl: [{d,o,h,l,c,v}, ...] 升序，至少 60 根。
    返回 {
        "state": "healthy/overbought/oversold/sideways/deteriorating",
        "label": "🟢 健康上行" 等,
        "reason": "一句话解释",
        "metrics": {r5, r10, r20, rsi, ma20_bias, vol_ratio, consec_down}
    }
    """
    if not kl or len(kl) < 60:
        return None
    closes = [float(p["c"]) for p in kl]
    vols = [float(p.get("v") or 0) for p in kl]
    last = closes[-1]

    r5 = _pct(closes[-1], closes[-6])
    r10 = _pct(closes[-1], closes[-11])
    r20 = _pct(closes[-1], closes[-21])
    rsi = _rsi(closes)

    ma20 = sum(closes[-20:]) / 20 if len(closes) >= 20 else last
    bias20 = _pct(last, ma20)

    v20_avg = (sum(vols[-20:]) / 20) if len(vols) >= 20 and sum(vols[-20:]) > 0 else 0
    v5_avg = (sum(vols[-5:]) / 5) if len(vols) >= 5 and sum(vols[-5:]) > 0 else 0
    vol_ratio = (v5_avg / v20_avg) if v20_avg > 0 else 1.0

    # 连续下跌天数
    consec_down = 0
    for i in range(len(closes) - 1, 0, -1):
        if closes[i] < closes[i - 1]:
            consec_down += 1
        else:
            break

    metrics = {
        "近5日涨跌": round(r5, 2), "近10日涨跌": round(r10, 2),
        "近20日涨跌": round(r20, 2),
        "市场热度": round(rsi, 1), "偏离月均价": round(bias20, 2),
        "量能变化": round(vol_ratio, 2), "连续下跌天数": consec_down,
    }

    # ── 五态判定（优先级从高到低）──
    # ① 走弱恶化：连续下跌 ≥4 天 + 缩量 + 跌破 MA20
    if consec_down >= _CONSEC_DOWN and vol_ratio < _VOL_SHRINK_RATIO and last < ma20:
        return {"state": "deteriorating",
                "label": "⚫ 走弱恶化",
                "reason": f"连续{consec_down}天下跌、成交越来越冷清，价格已跌破近一个月平均成本线",
                "metrics": metrics}

    # ② 过热回调：RSI>70 或 偏离MA20>+15%
    if rsi > _RSI_OVERBOUGHT or bias20 > _M20_OVERHEAT:
        parts = []
        if rsi > _RSI_OVERBOUGHT:
            parts.append(f"买盘太热（热度{rsi:.0f}，正常50左右）")
        if bias20 > _M20_OVERHEAT:
            parts.append(f"价格比近一个月平均成本高出{bias20:+.1f}%")
        return {"state": "overbought",
                "label": "🔴 过热回调",
                "reason": "、".join(parts) + "，短期回调风险高",
                "metrics": metrics}

    # ③ 超跌待反弹：近10日跌幅 > -8%
    if r10 <= _D10_OVERSOLD:
        depth = "深度" if r10 <= _D10_DEEP else ""
        return {"state": "oversold",
                "label": "🟠 超跌待反",
                "reason": f"{depth}超跌：近10天下跌了{abs(r10):.1f}%，历史上这种情况常有修复反弹",
                "metrics": metrics}

    # ④ 健康上行：近20日涨幅 > +8% 且 RSI 未过热 且量能配合
    if r20 >= _TREND_UP_PCT and rsi <= _RSI_OVERBOUGHT and vol_ratio >= 0.9:
        return {"state": "healthy",
                "label": "🟢 健康上行",
                "reason": f"近期涨了{r20:+.1f}%，成交配合良好，还没到过热阶段",
                "metrics": metrics}

    # ⑤ 默认：震荡整理
    return {"state": "sideways",
            "label": "⚪ 震荡整理",
            "reason": "无明显趋势或极端状态",
            "metrics": metrics}


def historical_state_stats(kl: list[dict], target_state: str,
                           horizon: int = 20, min_bars: int = 160) -> dict | None:
    """回看该股历史，统计进入同状态后的表现。

    返回 {occurrences, up_count, down_count, avg_fwd, win_rate, confidence_stars}。
    """
    n = len(kl)
    if n < min_bars + horizon:
        return None
    occurrences = []
    fwd_list: list[float] = []
    t = min_bars
    while t < n - horizon:
        sub = kl[max(0, t - 159):t + 1]
        st = classify_state(sub)
        if st is None or st["state"] != target_state:
            t += 1
            continue
        fwd = (float(kl[t + horizon]["c"]) / float(kl[t]["c"]) - 1.0) * 100.0
        occurrences.append({"date": kl[t]["d"], "fwd": round(fwd, 2)})
        fwd_list.append(fwd)
        t += horizon  # 同一目标状态按预测周期去重，避免前向收益窗口重叠
    cnt = len(occurrences)
    if cnt == 0:
        return None
    ups = sum(1 for f in fwd_list if f > 0.05)
    avg = sum(fwd_list) / len(fwd_list)
    stars = "★★★" if cnt >= 50 else ("★★☆" if cnt >= 20 else "★☆☆")
    return {"occurrences": cnt,
            "up_count": ups, "down_count": cnt - ups,
            "avg_fwd": round(avg, 2),
            "win_rate": round(ups / cnt * 100.0, 1),
            "confidence_stars": stars,
            "recent": occurrences[-5:]}