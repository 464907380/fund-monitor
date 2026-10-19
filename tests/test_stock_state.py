# -*- coding: utf-8 -*-
"""个股状态分类器 + 消息面 + 综合判定 测试。"""
from __future__ import annotations

import datetime
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))), "src"))

import stock_state
import stock_news
import stock_assess


def _kl(n=100, start=3000.0, drift=0.0, vol_pattern="normal"):
    kl = []
    d = datetime.date.today() - datetime.timedelta(days=n * 2 + 10)
    price = start
    for i in range(n):
        d += datetime.timedelta(days=1)
        if d.weekday() >= 5:
            continue
        if vol_pattern == "crash":
            price *= (0.97 if i > n - 12 else 1.0)
        elif vol_pattern == "uptrend":
            price *= 1.006
        elif vol_pattern == "overheat":
            price *= 1.02 if i >= n - 10 else 1.001
        c = round(price, 2)
        v = 1e6 + ((i % 5) - 2) * 5e4
        kl.append({"d": d.isoformat(), "o": c * 0.998, "h": c * 1.003,
                   "l": c * 0.997, "c": c, "v": v})
    return kl


class TestStateClassifier(unittest.TestCase):

    def test_uptrend_healthy(self):
        r = stock_state.classify_state(_kl(100, drift=0.0, vol_pattern="uptrend"))
        self.assertIsNotNone(r)

    def test_crash_oversold_or_deteriorating(self):
        r = stock_state.classify_state(
            _kl(100, drift=0.0, vol_pattern="crash"))
        self.assertIsNotNone(r)
        self.assertIn(r["state"], ("oversold", "deteriorating"))

    def test_insufficient_returns_none(self):
        self.assertIsNone(stock_state.classify_state(_kl(30)))

    def test_metrics_present(self):
        r = stock_state.classify_state(_kl(100))
        self.assertIsNotNone(r)
        for k in ("近5日涨跌", "近10日涨跌", "近20日涨跌", "市场热度", "量能变化"):
            self.assertIn(k, r["metrics"])

    def test_historical_stats(self):
        kl = _kl(400, drift=0.15)
        r = stock_state.historical_state_stats(kl, "healthy", horizon=5)
        # 可能找到也可能找不到 healthy 状态（取决于合成数据），只验证结构
        if r:
            self.assertIn("occurrences", r)
            self.assertIn("confidence_stars", r)

    def test_historical_stats_do_not_overlap_forward_windows(self):
        kl = _kl(400)
        with patch.object(stock_state, "classify_state", return_value={"state": "oversold"}):
            result = stock_state.historical_state_stats(
                kl, "oversold", horizon=20, min_bars=160)

        self.assertIsNotNone(result)
        self.assertEqual(result["occurrences"], 6)


class TestStockNews(unittest.TestCase):

    def test_score_bullish(self):
        r = stock_news.score_item("公司中标重大合同金额超50亿", "news")
        self.assertGreater(r["sentiment"], 0.1)

    def test_score_bearish(self):
        r = stock_news.score_item("公司被证监会立案调查", "news")
        self.assertLess(r["sentiment"], -0.1)

    def test_score_neutral(self):
        r = stock_news.score_item("今日天气晴朗适合出行", "news")
        self.assertAlmostEqual(r["sentiment"], 0.0)
        self.assertEqual(r["entities"] if "entities" in r else r["cats"], ["未匹配"])

    def test_composite_empty(self):
        self.assertIsNone(stock_news.composite_sentiment([]))


class TestCombinedAssess(unittest.TestCase):

    def test_combine_matrix(self):
        from stock_assess import _combine
        # 超跌 + 利好
        st = {"state": "oversold"}
        ns = {"score": 45}
        r = _combine(st, ns)
        self.assertEqual(r["action"], "观察止跌确认")
        # 超跌 + 利空
        r2 = _combine(st, {"score": -48})
        self.assertEqual(r2["action"], "警惕基本面风险")


if __name__ == "__main__":
    unittest.main()