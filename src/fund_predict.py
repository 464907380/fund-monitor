# -*- coding: utf-8 -*-
"""基金超跌反弹信号。

该模块只提供描述性超跌标签，不输出未经验证的方向概率。
"""
from __future__ import annotations

import math

# ── 超跌状态阈值（不是方向概率）──
_REV_STRONG = -15.0  # 近60日跌幅超过此值 → 强反弹
_REV_MILD = -8.0     # 超过此值 → 反弹


def reversal_signal_from_trend(trend: list | None) -> dict:
    """基于日环比序列 [_trend 格式 [[d, pct], ...]，首条为 0 基准] 计算超跌反弹信号。

    mom60 使用最近最多 60 个实际日收益复利计算；首条基准占位不参与计算。
    返回 {level: strong/mild/none, mom60: 近60日累计跌幅%}。
    """
    if not trend or len(trend) < 40:
        return {"level": "none", "mom60": None}
    returns = [float(pct) for _date, pct in trend[1:] if pct is not None]
    return reversal_signal_from_returns(returns)


def reversal_signal_from_returns(daily_returns: list[float]) -> dict:
    """按每日百分比收益复利计算近60日跌幅并映射超跌状态。"""
    if not daily_returns:
        return {"level": "none", "mom60": None}
    returns = daily_returns[-60:]
    if not returns:
        return {"level": "none", "mom60": None}
    growth = 1.0
    for pct in returns:
        if not math.isfinite(pct) or pct <= -100.0:
            return {"level": "none", "mom60": None}
        growth *= 1.0 + pct / 100.0
    mom60 = (growth - 1.0) * 100.0
    if mom60 < _REV_STRONG:
        level = "strong"
    elif mom60 < _REV_MILD:
        level = "mild"
    else:
        level = "none"
    return {"level": level, "mom60": round(mom60, 1)}
