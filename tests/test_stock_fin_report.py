"""个股财报分析（FGL 解析 + 评分）测试。"""
import json
import unittest

from src import stock_fin_report as report


def _row(label: str, *values: str) -> str:
    cells = "".join(f"<td>{value}</td>" for value in values)
    return f"<tr><td>{label}</td>{cells}</tr>"


def _sample_fgl() -> str:
    return (
        "<html><table>"
        "<tr><td><strong>报告日期</strong></td><td>2026-09-30</td>"
        "<td>2026-06-30</td><td>2026-03-31</td><td>2025-12-31</td></tr>"
        "<tr><td colspan='5'><strong>每股指标</strong></td></tr>"
        + _row("摊薄每股收益(元)", "3.00", "2.00", "1.00", "4.00")
        + _row("每股净资产_调整前(元)", "20.00", "18.00", "17.00", "16.00")
        + _row("每股经营性现金流(元)", "3.50", "2.20", "1.10", "3.00")
        + "<tr><td colspan='5'><strong>盈利能力</strong></td></tr>"
        + _row("净资产收益率(%)", "18.00", "12.00", "6.00", "20.00")
        + _row("销售净利率(%)", "22.00", "20.00", "18.00", "21.00")
        + _row("主营业务利润率(%)", "35.00", "33.00", "31.00", "34.00")
        + _row("成本费用利润率(%)", "80.00", "70.00", "60.00", "75.00")
        + "<tr><td colspan='5'><strong>成长能力</strong></td></tr>"
        + _row("主营业务收入增长率(%)", "15.00", "12.00", "10.00", "8.00")
        + _row("净利润增长率(%)", "20.00", "18.00", "16.00", "12.00")
        + "<tr><td colspan='5'><strong>营运能力</strong></td></tr>"
        + _row("总资产周转率(次)", "0.80", "0.55", "0.30", "0.75")
        + _row("存货周转天数(天)", "90.00", "100.00", "110.00", "95.00")
        + _row("应收账款周转天数(天)", "30.00", "35.00", "40.00", "32.00")
        + "<tr><td colspan='5'><strong>偿债及资本结构</strong></td></tr>"
        + _row("流动比率", "2.20", "2.00", "1.90", "2.10")
        + _row("速动比率", "1.60", "1.40", "1.30", "1.50")
        + _row("现金比率(%)", "80.00", "70.00", "60.00", "75.00")
        + _row("资产负债率(%)", "40.00", "42.00", "45.00", "43.00")
        + _row("总资产(元)", "1000000000", "900000000", "800000000", "950000000")
        + "<tr><td colspan='5'><strong>现金流量</strong></td></tr>"
        + _row("经营现金净流量与净利润的比率(%)", "1.20", "1.00", "0.90", "1.10")
        + _row("扣除非经常性损益后的净利润(元)", "300000000", "200000000", "100000000", "350000000")
        + _row("主营业务利润(元)", "500000000", "350000000", "180000000", "520000000")
        + "</table></html>"
    )


class TestParseFgl(unittest.TestCase):
    def test_parse_periods_and_values(self) -> None:
        periods, series = report.parse_fgl(_sample_fgl())
        self.assertEqual(periods, ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"])
        self.assertEqual(series["净资产收益率(%)"][0], 18.0)
        self.assertNotIn("每股指标", series)
        self.assertEqual(len(series["摊薄每股收益(元)"]), 4)

    def test_missing_value_is_none(self) -> None:
        html = (
            "<table><tr><td><strong>报告日期</strong></td><td>2026-09-30</td></tr>"
            + _row("销售净利率(%)", "--")
            + "</table>"
        )
        _periods, series = report.parse_fgl(html)
        self.assertNotIn("销售净利率(%)", series)  # 整行无有效值时不进入序列


class TestAnalyze(unittest.TestCase):
    def setUp(self) -> None:
        self.periods, self.series = report.parse_fgl(_sample_fgl())
        self.quote = {"name": "测试公司", "price": 20.0, "pe": 18.0, "pb": 2.0,
                      "change_pct": 1.0, "market_cap": 100.0}

    def test_report_shape(self) -> None:
        result = report.build_fin_report("600000", "sh", _sample_fgl(),
                                         "<table><tr><td>公司名称：</td><td>测试公司</td></tr></table>",
                                         self.quote)
        self.assertTrue(result["ok"])
        self.assertEqual(result["name"], "测试公司")
        self.assertEqual(result["report_date"], "2026-09-30")
        self.assertEqual(len(result["dimensions"]), 6)
        self.assertEqual(len(result["trend"]), 8)
        self.assertEqual(len(result["periods"]), 4)
        self.assertGreater(result["score"], 0)
        self.assertIn(result["grade"], ("优秀", "良好", "一般", "偏弱"))
        self.assertTrue(result["risks"])
        self.assertEqual(result["period_labels"][0], "2026年三季报")
        self.assertTrue(result["glossary"])
        # 面向非金融读者：展示内容里不能出现英文缩写
        text = json.dumps(result, ensure_ascii=False)
        for token in ("ROE", "PE", "PB", "PEG", "EPS", "Q1", "Q2", "Q3", "Q4", "FGL"):
            self.assertNotIn(token, text)

    def test_growth_and_profit_scores(self) -> None:
        analysis = report.analyze_financials(self.periods, self.series, self.quote)
        dims = {d["key"]: d for d in analysis["dimensions"]}
        self.assertGreaterEqual(dims["growth"]["score"], 70)
        self.assertGreaterEqual(dims["profit"]["score"], 70)
        self.assertEqual(dims["cash"]["metrics"][0][1], "1.20倍")

    def test_no_periods_raises(self) -> None:
        with self.assertRaises(ValueError):
            report.analyze_financials([], {}, {})
        result = report.build_fin_report("600000", "sh", "")
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
