import datetime
import json
import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from src import fund_api_market


class TestMarketTrends(unittest.TestCase):
    def test_market_kline_period_length_and_live_close_match_quote(self) -> None:
        today = datetime.date.today().isoformat()
        daily_rows = []
        for i in range(800):
            day = (datetime.date.today() - datetime.timedelta(days=799 - i)).isoformat()
            close = 100.0 + i
            daily_rows.append({
                "day": day,
                "open": str(close - 0.5),
                "high": str(close + 1),
                "low": str(close - 1),
                "close": str(close),
                "volume": "1000",
            })
        daily_rows[-1]["day"] = today
        quotes = {
            "ok": True,
            "is_trading": True,
            "indices": [
                {"symbol": symbol, "price": 999.5, "prev_close": 999.0}
                for symbol in ("sh000001", "sz399001", "sz399006")
            ],
        }

        with patch.object(fund_api_market, "api_market_indices", return_value=quotes), \
                patch.object(fund_api_market, "fetch", return_value=json.dumps(daily_rows)):
            one_month = fund_api_market._api_market_kline_impl("1m")
            three_years = fund_api_market._api_market_kline_impl("3y")

        self.assertEqual(len(one_month["klines"][0]["klines"]), 22)
        self.assertEqual(len(three_years["klines"][0]["klines"]), 756)
        for index_data in one_month["klines"]:
            self.assertEqual(index_data["klines"][-1]["c"], 999.5)
            self.assertEqual(index_data["current_price"], 999.5)
            self.assertEqual(index_data["prev_close"], 999.0)

    def test_failed_symbol_does_not_hide_other_trends(self) -> None:
        today = datetime.date.today().isoformat()
        good_points = json.dumps([
            {"day": f"{today} 09:35:00", "close": "100"},
            {"day": f"{today} 09:40:00", "close": "101"},
        ])
        live_data = {"ok": True, "is_trading": False, "indices": []}

        with patch.object(fund_api_market, "api_market_indices", return_value=live_data), \
                patch.object(fund_api_market, "fetch", side_effect=["", good_points, good_points]), \
                patch.object(fund_api_market, "_fetch_pre_close", return_value=99.0):
            response = fund_api_market._api_market_trends_impl()

        self.assertTrue(response["ok"])
        self.assertEqual(len(response["trends"]), 3)
        self.assertFalse(response["trends"][0]["available"])
        self.assertEqual(len(response["trends"][1]["points"]), 2)
        self.assertEqual(len(response["trends"][2]["points"]), 2)

    def test_failed_refresh_uses_recent_successful_cache(self) -> None:
        key = "market-test-stale-fallback"
        cached = {"ok": True, "trends": [{"symbol": "sh000001", "points": [1, 2]}]}
        previous = fund_api_market._MARKET_CACHE.get(key)
        fund_api_market._MARKET_CACHE[key] = (time.time() - 30, cached)
        try:
            with patch.object(fund_api_market, "_is_trading_time_now", return_value=True):
                response = fund_api_market._market_cached(
                    key, 15, lambda: {"ok": False, "error": "upstream empty response"})
            self.assertTrue(response["ok"])
            self.assertEqual(response["trends"][0]["points"], [1, 2])
            self.assertTrue(response["stale"])
        finally:
            if previous is None:
                fund_api_market._MARKET_CACHE.pop(key, None)
            else:
                fund_api_market._MARKET_CACHE[key] = previous

    def test_trend_ends_at_matching_live_index_price(self) -> None:
        today = datetime.date.today().isoformat()
        raw_points = json.dumps([
            {"day": f"{today} 09:35:00", "close": "100"},
            {"day": f"{today} 09:40:00", "close": "101"},
        ])
        live_prices = {
            "sh000001": 102.5,
            "sz399001": 203.5,
            "sz399006": 304.5,
        }
        live_data = {
            "ok": True,
            "is_trading": True,
            "indices": [
                {"symbol": symbol, "price": price}
                for symbol, price in live_prices.items()
            ],
        }

        with patch.object(fund_api_market, "api_market_indices", return_value=live_data), \
                patch.object(fund_api_market, "fetch", return_value=raw_points), \
                patch.object(fund_api_market, "_fetch_pre_close", return_value=99.0):
            response = fund_api_market._api_market_trends_impl()

        self.assertTrue(response["ok"])
        for trend in response["trends"]:
            expected_price = live_prices[trend["symbol"]]
            self.assertEqual(trend["current_price"], expected_price)
            self.assertEqual(trend["points"][-1]["close"], expected_price)
            self.assertEqual(trend["closes"][-1], expected_price)

    def test_realtime_quotes_include_index_symbol(self) -> None:
        symbols = ["sh000001", "sz399001", "sz399006"]
        lines = []
        for symbol in symbols:
            fields = ["指数", "", "100", "101"] + [""] * 26
            lines.append(f'var hq_str_{symbol}="{",".join(fields)}";')
        raw = "\n".join(lines).encode("gbk")

        with patch.object(fund_api_market, "fetch_bytes", return_value=raw), \
                patch.object(fund_api_market, "is_trading_day", return_value=True):
            response = fund_api_market._api_market_indices_impl()

        self.assertEqual(
            [item["symbol"] for item in response["indices"]],
            symbols,
        )
        self.assertEqual(
            [item["prev_close"] for item in response["indices"]],
            [100.0, 100.0, 100.0],
        )


if __name__ == "__main__":
    unittest.main()