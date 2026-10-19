"""用本地净值缓存回测基金近60日超跌信号的未来收益。

每只基金按预测周期采样，保证同一 horizon 的前向收益区间不重叠。
当前缓存只包含当前仍有数据的基金，结果有幸存者偏差，只用于复核信号，
不代表可交易策略或收益保证。
"""
from __future__ import annotations

import datetime
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fund_predict import _REV_MILD, _REV_STRONG, reversal_signal_from_returns
from fund_utils import _load_fund_trend_cache

LOOKBACK = 60
HORIZONS = (20, 60, 120)


def _nav_rows(entry: dict) -> list[tuple[str, float]]:
    rows: list[tuple[str, float]] = []
    for item in entry.get("navs", []):
        try:
            date, value = item[0], float(item[1])
            if value > 0:
                rows.append((str(date), value))
        except (IndexError, TypeError, ValueError):
            continue
    return rows


def _bucket(mom60: float) -> str:
    if mom60 < _REV_STRONG:
        return "strong"
    if mom60 < _REV_MILD:
        return "mild"
    return "baseline"


def _summarize(returns: list[float]) -> str:
    if not returns:
        return "n=0"
    win_rate = sum(value > 0 for value in returns) / len(returns) * 100
    return (f"n={len(returns):,} mean={statistics.fmean(returns):+.2f}% "
            f"median={statistics.median(returns):+.2f}% win={win_rate:.1f}%")


def main() -> None:
    cache = _load_fund_trend_cache()
    usable = {code: _nav_rows(entry) for code, entry in cache.items()}
    usable = {code: rows for code, rows in usable.items()
              if len(rows) >= LOOKBACK + max(HORIZONS) + 1}
    if not usable:
        print("没有足够长的本地基金净值序列")
        return

    all_dates = [date for rows in usable.values() for date, _value in (rows[0], rows[-1])]
    print(f"funds={len(usable):,} date_range={min(all_dates)}..{max(all_dates)}")
    print("口径：同一基金每个 horizon 按 horizon 步长采样，前向收益区间不重叠。")
    print("注意：当前缓存仅含仍有数据的基金，存在幸存者偏差。")

    for horizon in HORIZONS:
        grouped: dict[str, list[float]] = defaultdict(list)
        for rows in usable.values():
            # t 是信号日；最近60个日收益只用 t 当日及之前的净值。
            t = LOOKBACK
            while t + horizon < len(rows):
                daily_returns = [
                    (rows[i][1] / rows[i - 1][1] - 1.0) * 100.0
                    for i in range(t - LOOKBACK + 1, t + 1)
                ]
                signal = reversal_signal_from_returns(daily_returns)
                if signal["mom60"] is not None:
                    forward = (rows[t + horizon][1] / rows[t][1] - 1.0) * 100.0
                    grouped[_bucket(signal["mom60"])].append(forward)
                t += horizon
        print(f"\n未来 {horizon} 日")
        for name in ("baseline", "mild", "strong"):
            print(f"  {name:8} {_summarize(grouped[name])}")


if __name__ == "__main__":
    main()