# -*- coding: utf-8 -*-
"""个股多因子方向模型（离线研究用，不接入线上评估）。

用 TA-Lib（业界标准，150+ 指标，C 库实现）计算因子，构建多因子短线方向预测：
动量 / 反转 / 趋势 / 波动 / 量能 / 价值成长 六类因子 → 加权 → sigmoid → 看涨概率。

当前历史方向命中率接近随机；线上产品使用 stock_assess 的状态与历史统计，
不得将此实验模型的 prob 当作已校准的上涨概率。

依赖：TA-Lib + numpy（项目允许第三方依赖）。
"""
from __future__ import annotations

import math

import numpy as np
import talib

# 组合权重（回测调优：超跌反弹为主信号；多数技术因子在A股个股5日上无效/反向，归零避免稀释）
_FACTOR_WEIGHTS = {
    # 动量（弱正效应）
    "mom5": 0.2, "mom10": 0.4, "mom20": 0.3, "bias20": 0.2, "linreg": 0.2,
    # 反转：超跌反弹主导；RSI/KDJ/WILLR/CCI 回测接近随机(48-50%)，归零不参与
    "rsi": 0.0, "stoch_j": 0.0, "willr": 0.0, "cci": 0.0, "oversell": 2.5,
    # 趋势（弱正效应）
    "macd_hist": 0.2, "adx": 0.3,
    # 波动（高波动略反向，影响小）
    "boll_pos": 0.2, "atr": 0.0,
    # 量能：vol_ratio 弱正效应；OBV/MFI 随机，归零
    "obv": 0.0, "mfi": 0.0, "vol_ratio": 0.3,
    # 价值/成长（基本面，回测未含，保留小权重）
    "value": 0.1, "growth": 0.2,
}
_SCALE = 1.0
_UP_PROB = 54.0
_DN_PROB = 46.0


def _clip(v: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def _last(arr) -> float:
    """取 numpy 数组最后一个非 NaN 值（TA-Lib 前 lookback 期是 NaN）"""
    for v in arr[::-1]:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f == f:  # 非 NaN
            return f
    return 0.0


def compute_factors(kl: list[dict], fund: dict | None = None) -> dict:
    """从日K线 [{o,h,l,c,v},...]（升序）计算全部 TA-Lib 因子得分。"""
    if not kl or len(kl) < 30:
        return {}
    closes = np.array([float(p["c"]) for p in kl], dtype=float)
    highs = np.array([float(p["h"]) for p in kl], dtype=float)
    lows = np.array([float(p["l"]) for p in kl], dtype=float)
    vols = np.array([float(p.get("v", 0) or 0) for p in kl], dtype=float)
    last = float(closes[-1])
    f: dict[str, float] = {}

    # ── 动量类 ──
    f["mom5"] = _clip(_last(talib.ROC(closes, 5)) / 8.0)
    f["mom10"] = _clip(_last(talib.ROC(closes, 10)) / 12.0)
    f["mom20"] = _clip(_last(talib.ROC(closes, 20)) / 20.0)
    ma20 = float(np.mean(closes[-20:])) if len(closes) >= 20 else last
    f["bias20"] = _clip((last - ma20) / ma20 * 100 / 15.0 if ma20 else 0)
    f["linreg"] = _clip(_last(talib.LINEARREG_SLOPE(closes, 20)) / ma20 * 100 / 2.0)

    # ── 反转类（均值回归）──
    rsi = _last(talib.RSI(closes, 14))
    f["rsi"] = _clip((50.0 - rsi) / 25.0)          # RSI 低→看涨
    slowk, slowd = talib.STOCH(highs, lows, closes, 9, 3, 0, 3, 0)
    j = 3 * _last(slowk) - 2 * _last(slowd)
    f["stoch_j"] = _clip((50.0 - j) / 50.0)         # J 低→看涨
    willr = _last(talib.WILLR(highs, lows, closes, 14))  # -100..0
    f["willr"] = _clip((-willr - 50.0) / 50.0)       # 超卖(≈-100)→看涨
    cci = _last(talib.CCI(highs, lows, closes, 14))
    f["cci"] = _clip(-cci / 150.0)                   # CCI< -100 超卖→看涨
    m10 = _last(talib.ROC(closes, 10))
    oversell = 1.0 if m10 < -8 else (0.5 if m10 < -5 else 0.0)
    f["oversell"] = oversell                         # 超跌反弹

    # ── 趋势类 ──
    macd, signal, hist = talib.MACD(closes, 12, 26, 9)
    f["macd_hist"] = _clip(_last(hist) / (last * 0.01) / 2.0)
    plus_di = _last(talib.PLUS_DI(highs, lows, closes, 14))
    minus_di = _last(talib.MINUS_DI(highs, lows, closes, 14))
    adx = _last(talib.ADX(highs, lows, closes, 14))
    if adx > 25:
        f["adx"] = 0.6 if plus_di > minus_di else -0.6
    else:
        f["adx"] = _clip((adx - 20) / 30.0)

    # ── 波动类 ──
    upper, mid, lower = talib.BBANDS(closes, 20, 2.0, 2.0, 0)
    _mid = _last(mid)
    _u = _last(upper)
    _l = _last(lower)
    _range_bb = (_u - _l) / 2.0 if _u != _l else 1.0
    boll_pos = (last - _mid) / _range_bb if _range_bb else 0.0
    f["boll_pos"] = _clip(-boll_pos)                 # 贴下轨→看涨
    atr_pct = _last(talib.ATR(highs, lows, closes, 14)) / last * 100 if last else 0
    f["atr"] = _clip((2.0 - atr_pct) / 4.0)          # 高波动→略看跌

    # ── 量能类 ──
    if len(vols) >= 20 and float(np.mean(vols[-20:])) > 0:
        _v20 = float(np.mean(vols[-20:]))
        _v5 = float(np.mean(vols[-5:]))
        f["vol_ratio"] = _clip((_v5 / _v20 - 1) / 1.5)   # 近5日放量→看涨
    else:
        f["vol_ratio"] = 0.0
    obv = talib.OBV(closes, vols)
    _obv_last = _last(obv)
    _obv_prev = _last(obv[:-5]) if len(obv) > 5 else _obv_last
    f["obv"] = _clip((_obv_last - _obv_prev) / (float(np.mean(vols[-20:])) or 1.0))
    mfi = _last(talib.MFI(highs, lows, closes, vols, 14))
    f["mfi"] = _clip((50.0 - mfi) / 30.0)            # MFI<20 超卖→看涨

    # ── 价值/成长（基本面，来自持仓弹窗已抓的数据）──
    f["value"] = 0.0
    f["growth"] = 0.0
    if fund:
        pe = fund.get("pe")
        pb = fund.get("pb")
        if pe and pe > 0:
            f["value"] += _clip((20.0 - pe) / 40.0)
        if pb and pb > 0:
            f["value"] += _clip((3.0 - pb) / 6.0)
        f["value"] = _clip(f["value"])
        _g = fund.get("net_profit_growth")
        if _g is not None:
            f["growth"] = _clip(_g / 50.0)
    return f


def predict_stock(kl: list[dict], fund: dict | None = None, horizon: int = 5) -> dict | None:
    """个股多因子预测：返回 {dir, prob, factors}。horizon 预留（当前按 5 日方向调参）。"""
    f = compute_factors(kl, fund)
    if not f:
        return None
    score = 0.0
    for k, w in _FACTOR_WEIGHTS.items():
        score += f.get(k, 0.0) * w
    prob = 100.0 / (1.0 + math.exp(-score * _SCALE))
    direction = "up" if prob >= _UP_PROB else ("down" if prob <= _DN_PROB else "flat")
    return {"dir": direction, "prob": round(prob, 1), "factors": f}
