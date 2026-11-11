"""基金当天分时图（持仓估算）测试。"""
import datetime
import json
import time
import unittest
from unittest.mock import patch

from src import fund_api_intraday as intraday


class TestTimeline(unittest.TestCase):
    def test_canonical_times(self) -> None:
        times = intraday._canonical_times()
        self.assertEqual(len(times), 48)
        self.assertEqual(times[0], ("09:35", 5))
        self.assertEqual(times[-1], ("15:00", 240))
        self.assertEqual(times[23], ("11:30", 120))
        self.assertEqual(times[24], ("13:05", 125))

    def test_session_offset(self) -> None:
        self.assertEqual(intraday._session_offset("09:30"), 0)
        self.assertEqual(intraday._session_offset("09:35"), 5)
        self.assertEqual(intraday._session_offset("11:30"), 120)
        self.assertEqual(intraday._session_offset("12:45"), 120)
        self.assertEqual(intraday._session_offset("13:05"), 125)
        self.assertEqual(intraday._session_offset("15:00"), 240)
        self.assertEqual(intraday._session_offset("15:30"), 240)

    def test_market_for(self) -> None:
        self.assertEqual(intraday._market_for("00700", "hk"), "hk")
        self.assertEqual(intraday._market_for("600519", "sz"), "sh")
        self.assertEqual(intraday._market_for("000001", "sh"), "sz")
        self.assertEqual(intraday._market_for("300750", ""), "sz")
        self.assertEqual(intraday._market_for("830799", ""), "bj")


class TestWeightedCurve(unittest.TestCase):
    def test_weighted_curve_basic(self) -> None:
        holds = [
            {"sym": "sz000001", "w": 60.0},
            {"sym": "sh600000", "w": 40.0},
        ]
        series = {
            "sz000001": [("09:35", 101.0), ("09:40", 102.0)],
            "sh600000": [("09:35", 99.0), ("09:40", 98.0)],
        }
        prev = {"sz000001": 100.0, "sh600000": 100.0}
        points, coverage = intraday._weighted_curve(
            holds, series, prev, [("09:35", 5), ("09:40", 10)])

        self.assertEqual(coverage, 100.0)
        self.assertEqual(points[0]["pct"], 0.2)
        self.assertEqual(points[1]["pct"], 0.4)

    def test_missing_stock_reduces_coverage(self) -> None:
        holds = [
            {"sym": "sz000001", "w": 60.0},
            {"sym": "sh600000", "w": 40.0},
        ]
        series = {"sz000001": [("09:35", 101.0)]}
        prev = {"sz000001": 100.0}
        points, coverage = intraday._weighted_curve(
            holds, series, prev, [("09:35", 5)])
        self.assertEqual(coverage, 60.0)
        self.assertEqual(points[0]["pct"], 1.0)


class TestParsing(unittest.TestCase):
    def test_hk_minutes(self) -> None:
        payload = {
            "data": {
                "hk00700": {
                    "data": {
                        "date": "20261028",
                        "data": [
                            "0930 384.000 1",
                            "0935 390.400 2",
                            "1608 387.600 3",
                        ],
                    }
                }
            }
        }
        with patch.object(intraday, "_retry_fetch", return_value=json.dumps(payload)):
            result = intraday._fetch_hk_minutes("hk00700")
        self.assertEqual(result["date"], "2026-10-28")
        self.assertEqual(result["points"][0], ("09:30", 384.0))
        self.assertEqual(result["points"][-1], ("16:08", 387.6))

    def test_hk_prev_close(self) -> None:
        raw = ('v_hk00700="100~腾讯控股~00700~387.600~385.200~384.000~1~0~0~0~0~0~0~0";')
        intraday._HK_PREV_CACHE.clear()
        with patch.object(intraday, "fetch_bytes", return_value=raw.encode("gbk")):
            result = intraday._fetch_hk_prev_closes(["hk00700"])
        self.assertEqual(result["hk00700"]["prev"], 385.2)


class TestBuildIntraday(unittest.TestCase):
    HOLDINGS = [
        {"c": "000001", "n": "A", "m": "sz", "w": 60.0, "sym": "sz000001", "supported": True},
        {"c": "600000", "n": "B", "m": "sh", "w": 40.0, "sym": "sh600000", "supported": True},
    ]

    @staticmethod
    def _bars():
        return {
            "sz000001": [
                {"d": "2026-10-27", "t": "15:00", "c": 10.0},
                {"d": "2026-10-28", "t": "09:35", "c": 10.1},
                {"d": "2026-10-28", "t": "09:40", "c": 10.2},
                {"d": "2026-10-28", "t": "09:45", "c": 10.2},
                {"d": "2026-10-28", "t": "09:50", "c": 10.2},
                {"d": "2026-10-28", "t": "09:55", "c": 10.2},
                {"d": "2026-10-28", "t": "10:00", "c": 10.2},
            ],
            "sh600000": [
                {"d": "2026-10-27", "t": "15:00", "c": 20.0},
                {"d": "2026-10-28", "t": "09:35", "c": 19.8},
                {"d": "2026-10-28", "t": "09:40", "c": 19.6},
                {"d": "2026-10-28", "t": "09:45", "c": 19.6},
                {"d": "2026-10-28", "t": "09:50", "c": 19.6},
                {"d": "2026-10-28", "t": "09:55", "c": 19.6},
                {"d": "2026-10-28", "t": "10:00", "c": 19.6},
            ],
        }

    def test_build_intraday_uses_today_until_latest_bar(self) -> None:
        bars = self._bars()
        now = datetime.datetime(2026, 10, 28, 10, 2)
        with patch.object(intraday, "_now", return_value=now), \
                patch.object(intraday, "_prepare_holdings", return_value=self.HOLDINGS), \
                patch.object(intraday, "_get_a_bars", side_effect=lambda sym: (bars[sym], False)), \
                patch.object(intraday, "_is_trading_time_now", return_value=True), \
                patch.object(intraday, "_append_live_point"), \
                patch.object(intraday, "_load_navs", return_value=[]), \
                patch.object(intraday, "_get_fund_name", return_value="测试基金"):
            data = intraday._build_intraday("001438")

        self.assertTrue(data["ok"])
        self.assertEqual(data["date"], "2026-10-28")
        self.assertEqual(len(data["points"]), 6)
        self.assertEqual(data["points"][-1]["t"], "10:00")
        self.assertEqual(data["points"][-1]["pct"], 0.4)
        self.assertEqual(data["coverage"], 100.0)
        self.assertTrue(data["is_trading"])

    def test_build_intraday_non_trading_uses_last_date(self) -> None:
        bars = {
            "sz000001": [{"d": "2026-10-30", "t": "15:00", "c": 10.1},
                         {"d": "2026-10-29", "t": "15:00", "c": 10.0}],
            "sh600000": [{"d": "2026-10-30", "t": "15:00", "c": 19.9},
                         {"d": "2026-10-29", "t": "15:00", "c": 20.0}],
        }
        now = datetime.datetime(2026, 11, 1, 12, 0)
        with patch.object(intraday, "_now", return_value=now), \
                patch.object(intraday, "_prepare_holdings", return_value=self.HOLDINGS), \
                patch.object(intraday, "_get_a_bars", side_effect=lambda sym: (bars[sym], False)), \
                patch.object(intraday, "_is_trading_time_now", return_value=False), \
                patch.object(intraday, "_load_navs", return_value=[]), \
                patch.object(intraday, "_get_fund_name", return_value="测试基金"):
            data = intraday._build_intraday("001438")

        self.assertTrue(data["ok"])
        self.assertEqual(data["date"], "2026-10-30")
        self.assertFalse(data["is_trading"])
        self.assertEqual(data["points"][-1]["t"], "15:00")

    def test_no_holdings(self) -> None:
        with patch.object(intraday, "_prepare_holdings", return_value=[]):
            data = intraday._build_intraday("001438")
        self.assertFalse(data["ok"])
        self.assertEqual(data["reason"], "no_holdings")

    def test_append_live_point(self) -> None:
        holds = self.HOLDINGS
        series = {
            "sz000001": [("09:35", 10.1), ("10:00", 10.2)],
            "sh600000": [("09:35", 19.8), ("10:00", 19.6)],
        }
        prev = {"sz000001": 10.0, "sh600000": 20.0}
        points = [{"t": "10:00", "off": 30, "pct": 0.4}]
        now = datetime.datetime(2026, 10, 28, 10, 3)
        with patch.object(intraday, "_now", return_value=now), \
                patch.object(intraday, "_is_trading_time_now", return_value=True), \
                patch("fund_watch._fetch_stock_quotes_batch",
                      return_value={"sz000001": ("A", 2.0), "sh600000": ("B", -2.0)}):
            intraday._append_live_point(points, holds, series, prev, "2026-10-28")
        self.assertEqual(points[-1]["t"], "10:03")
        self.assertEqual(points[-1]["off"], 33)
        self.assertEqual(points[-1]["pct"], 0.4)

    def test_low_coverage(self) -> None:
        holds = [{"c": "000001", "n": "A", "m": "sz", "w": 10.0,
                  "sym": "sz000001", "supported": True}]
        bars = {"sz000001": [
            {"d": "2026-10-27", "t": "15:00", "c": 10.0},
            {"d": "2026-10-28", "t": "15:00", "c": 10.1},
        ]}
        now = datetime.datetime(2026, 10, 28, 16, 0)
        with patch.object(intraday, "_now", return_value=now), \
                patch.object(intraday, "_prepare_holdings", return_value=holds), \
                patch.object(intraday, "_get_a_bars", side_effect=lambda sym: (bars[sym], False)), \
                patch.object(intraday, "_is_trading_time_now", return_value=False), \
                patch.object(intraday, "_load_navs", return_value=[]):
            data = intraday._build_intraday("001438")
        self.assertFalse(data["ok"])
        self.assertEqual(data["reason"], "low_coverage")

    def test_etf_feeder_low_coverage_gets_specific_reason(self) -> None:
        holds = [{"c": "000001", "n": "A", "m": "sz", "w": 0.2,
                  "sym": "sz000001", "supported": True}]
        bars = {"sz000001": [
            {"d": "2026-10-27", "t": "15:00", "c": 10.0},
            {"d": "2026-10-28", "t": "15:00", "c": 10.1},
        ]}
        now = datetime.datetime(2026, 10, 28, 16, 0)
        with patch.object(intraday, "_now", return_value=now), \
                patch.object(intraday, "_prepare_holdings", return_value=holds), \
                patch.object(intraday, "_get_a_bars", side_effect=lambda sym: (bars[sym], False)), \
                patch.object(intraday, "_is_trading_time_now", return_value=False), \
                patch.object(intraday, "_get_fund_name", return_value="易方达沪深300ETF联接A"), \
                patch.object(intraday, "_load_navs", return_value=[]):
            data = intraday._build_intraday("110020")
        self.assertFalse(data["ok"])
        self.assertEqual(data["reason"], "etf_feeder")
        self.assertIn("ETF联接", data["error"])


class TestApiCache(unittest.TestCase):
    def test_invalid_code(self) -> None:
        data = intraday.api_fund_intraday("abc")
        self.assertFalse(data["ok"])
        self.assertEqual(data["reason"], "invalid_code")

    def test_cache_hit(self) -> None:
        intraday._CACHE.clear()
        payload = {"ok": True, "code": "001438", "points": [{"t": "09:35", "pct": 0}]}
        with patch.object(intraday, "_build_intraday", return_value=payload) as build:
            first = intraday.api_fund_intraday("001438")
            second = intraday.api_fund_intraday("001438")
        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertEqual(build.call_count, 1)
        intraday._CACHE.clear()

    def test_stale_fallback_on_exception(self) -> None:
        intraday._CACHE.clear()
        key = ("001438", intraday._now().date().isoformat())
        intraday._CACHE[key] = (time.time() - 30, {"ok": True, "code": "001438",
                                                   "points": [{"t": "09:35", "pct": 0}]})
        with patch.object(intraday, "_cache_ttl", return_value=0), \
                patch.object(intraday, "_build_intraday", side_effect=RuntimeError("boom")):
            data = intraday.api_fund_intraday("001438")
        self.assertTrue(data["ok"])
        self.assertTrue(data["stale"])
        self.assertIn("数据可能延迟", data["warning"])
        intraday._CACHE.clear()


if __name__ == "__main__":
    unittest.main()
