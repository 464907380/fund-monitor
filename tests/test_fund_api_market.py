import datetime
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from src import fund_api_market


class TestMarketTrends(unittest.TestCase):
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