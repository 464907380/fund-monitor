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
            action = "关注反弹机会"
            detail = "超跌＋利好共振，历史此类组合后续修复概率偏高"
        elif ns <= -30:
            action = "不宜抄底"
            detail = "基本面恶化导致的下跌不是超跌，是价值毁灭的开始"
        else:
            action = "观察等待"
            detail = "超跌但消息面中性，需确认止跌信号后再行动"
    elif tech_state == "overbought":
        if ns >= 30:
            action = "持有但警惕"
            detail = "趋势强＋利好，但过热后随时可能高位回调"
        elif ns <= -30:
            action = "考虑减仓"
            detail = "过热＋利空，双重风险信号"
        else:
            action = "继续持有"
            detail = "强势但无新催化，维持现有仓位即可"
    elif tech_state == "deteriorating":
        action = "规避"
        detail = "连续走弱且缩量，无论消息面如何都建议回避"
    elif tech_state == "healthy":
        if ns >= 30:
            action = "持有或加仓"
            detail = "健康上行趋势＋利好催化，动量延续概率高"
        else:
            action = "继续持有"
            detail = "上行趋势完好，暂无风险信号"
    else:  # sideways
        if ns >= 50:
            action = "关注突破"
            detail = "震荡区间＋重大利好，可能向上突破"
        else:
            action = "观望"
            detail = "方向不明，等待更明确的信号"

    return {"action": action, "detail": detail,
            "tech_state": tech_state, "news_label": n_label}