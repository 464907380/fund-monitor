"""个股 FGL 财务指标缓存的新鲜度判断测试。"""
import datetime
import unittest

from src import fund_stock_data as fsd


def _fgl_html(report_date: str) -> str:
    return (
        '<table><tr><td><strong>报告日期</strong></td>'
        f'<td class="alignRight"> {report_date}</td></tr></table>'
    )


class TestReportDate(unittest.TestCase):
    def test_parse_report_date(self) -> None:
        self.assertEqual(fsd.parse_report_date(_fgl_html("2026-06-30")), "2026-06-30")
        self.assertEqual(fsd.parse_report_date("<html>no date</html>"), "")

    def test_latest_expected_report_date(self) -> None:
        cases = {
            datetime.date(2026, 1, 15): "2025-09-30",
            datetime.date(2026, 4, 30): "2025-09-30",
            datetime.date(2026, 5, 1): "2026-03-31",
            datetime.date(2026, 8, 31): "2026-03-31",
            datetime.date(2026, 9, 1): "2026-06-30",
            datetime.date(2026, 10, 31): "2026-06-30",
            datetime.date(2026, 11, 1): "2026-09-30",
            datetime.date(2027, 1, 1): "2026-09-30",
        }
        for day, expected in cases.items():
            self.assertEqual(fsd.latest_expected_report_date(day), expected, day)

    def test_q1_cache_expires_after_q2_is_due(self) -> None:
        now = datetime.datetime(2026, 10, 28, 12, 0).timestamp()
        q1 = _fgl_html("2026-03-31")
        q2 = _fgl_html("2026-06-30")

        # 7 月抓的 Q1 缓存，到 10 月应该重抓（这正是前端一直显示 Q1 的原因）
        self.assertTrue(fsd.fgl_needs_refresh(q1, now - 70 * 86400, now))
        # 刚重试过、上游还没更新时，当天不再重复请求
        self.assertFalse(fsd.fgl_needs_refresh(q1, now - 3600, now))
        # Q2 已是最新报告期，不重抓
        self.assertFalse(fsd.fgl_needs_refresh(q2, now - 70 * 86400, now))

    def test_missing_report_date_falls_back_to_ttl(self) -> None:
        now = datetime.datetime(2026, 10, 28, 12, 0).timestamp()
        self.assertTrue(fsd.fgl_needs_refresh("", now - 91 * 86400, now))
        self.assertFalse(fsd.fgl_needs_refresh("", now - 10 * 86400, now))


if __name__ == "__main__":
    unittest.main()
