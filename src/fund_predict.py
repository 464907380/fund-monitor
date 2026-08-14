# -*- coding: utf-8 -*-
"""基金未来 5 个交易日涨跌方向预测（统计模型）。

数据：历史净值走势 [{d, v}, ...]（升序）。
原理：短/中期动量 + RSI 超买超卖 + 布林带位置 + 波动率 + 均值回归，
加权打分后经 sigmoid 映射为"未来 5 日看涨概率"。

注意：基金只有每日净值（低频），短线预测准确率有限（回测通常 50%~60%），
结果仅供参考，不构成投资建议。
"""
from __future__ import annotations

import math
import statistics

# ── 参数（可经回测微调）──
_P = {
    "momentum_w": 1.0,       # 短动量权重
    "rsi_w": 1.0,            # RSI 均值回归权重
    "bb_w": 0.8,             # 布林带位置权重
    "vol_w": 0.3,            # 波动率惩罚
    "revert_w": 0.7,         # 短期 vs 中期偏离（均值回归）
    "scale": 0.7,            # sigmoid 缩放
}
_UP_PROB = 55.0   # ≥55% 判看涨
_DN_PROB = 45.0   # ≤45% 判看跌


def _rsi(closes: list[float], n: int = 14) -> float:
    """RSI(n)，超买>70 超卖<30"""
    if len(closes) <= n:
        return 50.0
    gains, losses = 0.0, 0.0
    for i in range(-n, 0):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    if gains + losses == 0:
        return 50.0
    if losses == 0:  # 区间内全部上涨 → RSI 100
        return 100.0
    if gains == 0:   # 区间内全部下跌 → RSI 0
        return 0.0
    rs = (gains / n) / (losses / n)
    return 100.0 - 100.0 / (1.0 + rs)


def _pct(v: float, base: float) -> float:
    return (v - base) / base * 100.0 if base else 0.0


def predict_5d(navs: list[dict]) -> dict | None:
    """预测未来 5 个交易日涨跌方向。

    返回 {dir: up/down/flat, prob: 0-100, signals: {...}} 或 None(数据不足)。
    """
    closes = [n["v"] for n in navs]
    if len(closes) < 60:
        return None
    last = closes[-1]

    # 动量
    r5 = _pct(closes[-1], closes[-6])
    r10 = _pct(closes[-1], closes[-11])
    r20 = _pct(closes[-1], closes[-21])
    r60 = _pct(closes[-1], closes[-61]) if len(closes) >= 61 else r20

    # RSI
    rsi = _rsi(closes)

    # 布林带位置（20 日，±2σ）
    ma20 = statistics.fmean(closes[-20:])
    sd20 = statistics.pstdev(closes[-20:]) if len(closes) >= 20 else 0.0
    bb = (last - ma20) / (2 * sd20) if sd20 else 0.0  # -1(下轨) ~ +1(上轨)

    # 波动率（20 日收益率年化）
    rets = [closes[i] / closes[i - 1] - 1 for i in range(-20, 0)]
    vol20 = statistics.pstdev(rets) * math.sqrt(252) if len(rets) >= 2 else 0.5

    # ── 打分（正 = 看涨倾向）──
    score = 0.0
    # 1. 短动量：近 5 日强 → 看涨（动能）
    score += max(-1.5, min(1.5, r5 / 3.0)) * _P["momentum_w"]
    # 2. RSI 均值回归（以 50 中性为中心）：超卖(<30) 加分，超买(>70) 减分
    score += max(-1.5, min(1.5, (50.0 - rsi) / 20.0)) * _P["rsi_w"]
    # 3. 布林位置：贴下轨 加分（超跌反弹），贴上轨 减分（回调风险）
    score += (-bb) * _P["bb_w"]
    # 4. 波动率惩罚：高波动 → 略减（不确定性大）
    score += max(-0.5, min(0.5, (25.0 - vol20 * 100.0) / 30.0)) * _P["vol_w"]
    # 5. 均值回归：5 日动量相对 20 日动能超强 → 减（过热）；落后 → 加（补涨）
    score += max(-1.0, min(1.0, (r20 - r5) / 5.0)) * _P["revert_w"]

    prob = 100.0 / (1.0 + math.exp(-score * _P["scale"]))
    direction = "up" if prob >= _UP_PROB else ("down" if prob <= _DN_PROB else "flat")
    return {
        "dir": direction,
        "prob": round(prob, 1),
        "signals": {
            "r5": round(r5, 2), "r10": round(r10, 2), "r20": round(r20, 2),
            "rsi": round(rsi, 1), "bb": round(bb, 2), "vol20": round(vol20 * 100, 1),
        },
    }


def predict_batch(navs_map: dict[str, list[dict]]) -> dict[str, dict]:
    """批量预测 {code: navs} → {code: 预测结果}"""
    out: dict[str, dict] = {}
    for code, navs in navs_map.items():
        r = predict_5d(navs)
        if r:
            out[code] = r
    return out


# ── 超跌反弹信号（均值回归，回测验证单调有效）──
_REV_STRONG = -15.0  # 近60日跌幅超过此值 → 强反弹
_REV_MILD = -8.0     # 超过此值 → 反弹


def reversal_signal_from_trend(trend: list | None) -> dict:
    """基于日环比序列 [_trend 格式 [[d, pct], ...]，首条为 0 基准] 计算超跌反弹信号。

    回测（800+ 只基金、近 10 万样本）：近 60 日跌幅越大，未来 20/60 日平均收益越高——
      -10~-5% → 未来60日 +3.45%；-20~-10% → +7.32%；<-20% → +13.34%（单调）。
    返回 {level: strong/mild/none, mom60: 近60日累计跌幅%}。
    """
    if not trend or len(trend) < 40:
        return {"level": "none", "mom60": None}
    pcts = [v for _d, v in trend]
    wins = pcts[-60:] if len(pcts) > 60 else pcts
    # 首条为基准 0.0，去掉后累加
    mom60 = sum(wins[1:]) if len(wins) >= 2 else 0.0
    if mom60 < _REV_STRONG:
        level = "strong"
    elif mom60 < _REV_MILD:
        level = "mild"
    else:
        level = "none"
    return {"level": level, "mom60": round(mom60, 1)}
