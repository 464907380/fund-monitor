import unittest

from fund_predict import reversal_signal_from_returns, reversal_signal_from_trend


class TestFundReversalSignal(unittest.TestCase):
    def test_trend_skips_base_and_compounds_last_60_returns(self) -> None:
        trend = [("base", 0.0)] + [(str(i), -0.2) for i in range(60)]

        result = reversal_signal_from_trend(trend)

        expected = ((1 - 0.2 / 100) ** 60 - 1) * 100
        self.assertEqual(result["mom60"], round(expected, 1))
        self.assertEqual(result["level"], "mild")

    def test_invalid_return_disables_signal(self) -> None:
        result = reversal_signal_from_returns([0.0, -100.0])
        self.assertEqual(result, {"level": "none", "mom60": None})


if __name__ == "__main__":
    unittest.main()