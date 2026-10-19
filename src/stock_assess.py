# -*- coding: utf-8 -*-
"""个股综合判定：技术面状态 × 消息面情绪 → 最终结论 + 历史同态统计。"""
from __future__ import annotations

import stock_state
import stock_news


def assess_stock(code: str, kl: list[dict]) -> dict | None:
    """对单只个股做完整评估：技术面状态 + 消息面 + 历史同态。

    返回 None 表示数据不足。
    """
    st = stock_state.classify_state(kl)
    if st is None:
        return None
    news_items = stock_news.fetch_stock_news(code)
    comp = stock_news.composite_sentiment(news_items) if news_items else None
    h20 = stock_state.historical_state_stats(kl, st["state"], horizon=20)
    h5 = stock_state.historical_state_stats(kl, st["state"], horizon=5)
    h60 = stock_state.historical_state_stats(kl, st["state"], horizon=60, min_bars=100)
    combined = _combine(st, comp)
    return {
        "state": st,
        "news_sentiment": comp,
        "news_items": [
            {k: it[k] for k in ("title", "sentiment", "cats", "published_at", "source")
             if k in it}
            for it in (news_items or [])[:15]
        ],
        "news_window_days": getattr(stock_news, "_NEWS_DAYS", 30),
        "combined": combined,

        "hist_5d": h5,
        "hist_20d": h20,
        "hist_60d": h60,
    }


def _combine(state: dict, news: dict | None) -> dict:
    """技术面 × 消息面 → 综合结论。"""
    tech_state = state.get("state", "sideways")
    ns = (news or {}).get("score", 0.0)

    if ns >= 30:
        n_label = "偏正面"
    elif ns <= -30:
        n_label = "偏负面"
    else:
        n_label = "中性"

    # 矩阵判定
    if tech_state == "oversold":
        if ns >= 30:
            action = "观察止跌确认"
            detail = "超跌与偏正面消息同时出现；历史表现仅供参考，仍需价格确认"
        elif ns <= -30:
            action = "警惕基本面风险"
            detail = "超跌同时出现偏负面消息，不宜仅凭跌幅判断反弹"
        else:
            action = "等待止跌信号"
            detail = "超跌但消息面中性，历史状态不代表未来方向"
    elif tech_state == "overbought":
        if ns >= 30:
            action = "关注回撤风险"
            detail = "趋势强且消息偏正面，但短期过热可能伴随回撤"
        elif ns <= -30:
            action = "审慎评估风险"
            detail = "过热且消息偏负面，风险信号同时出现"
        else:
            action = "留意回撤"
            detail = "技术指标显示短期过热，不构成仓位建议"
    elif tech_state == "deteriorating":
        action = "规避"
        detail = "连续走弱且缩量，无论消息面如何都建议回避"
    elif tech_state == "healthy":
        if ns >= 30:
            action = "观察趋势延续"
            detail = "健康上行趋势且消息偏正面；不代表未来上涨概率"
        else:
            action = "关注趋势变化"
            detail = "当前趋势状态良好，仍需留意后续变化"
    else:  # sideways
        if ns >= 50:
            action = "等待方向确认"
            detail = "震荡状态下出现偏正面消息，是否突破仍需价格确认"
        else:
            action = "等待信号"
            detail = "当前方向不明，历史状态不构成预测结论"

    return {"action": action, "detail": detail,
            "tech_state": tech_state, "news_label": n_label}