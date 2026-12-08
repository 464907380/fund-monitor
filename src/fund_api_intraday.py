"""
基金「当天分时图」—— 前十大重仓股 5 分钟走势合成持仓估算曲线

背景：天天基金官方盘中估值接口已下线，无法获取基金真实分时净值。
本模块用前十大重仓股的 5 分钟行情 + 季报披露权重合成估算曲线：

    pct(t) = Σ(w_i * 个股涨跌幅_i(t)) / Σ(w_i)

该口径与 fund_watch._estimate_from_holdings() 一致，因此分时图末点与
自选基金表「涨跌」列保持同步。图前端必须标注“持仓估算”，不能当作官方净值。

数据源：
- A 股：新浪 5 分钟 K 线（每日 48 根，240 根覆盖约 5 个交易日）
- 港股：腾讯 1 分钟分时（仅当日）+ 腾讯实时行情取昨收
- 持仓：fund_watch._parse_holdings（季报数据，30 天缓存）

不依赖 Handler 私有状态，便于单独测试与复用。
"""
from __future__ import annotations

import bisect
import datetime
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import cast

from fund_utils import (
    _get_fund_name,
    _get_fund_trend_navs,
    _retry_fetch,
    fetch_bytes,
    is_trading_day,
    log,
)

# ── 阈值 / TTL ─────────────────────────────────
MIN_COVERAGE = 15.0          # 低于此覆盖率不出图（前十大权重合计）
LOW_COVERAGE = 30.0          # 低于此覆盖率出图但前端黄色提示
_TRADING_TTL = 60.0          # 盘中缓存 60s
_IDLE_TTL = 600.0            # 盘后/非交易日缓存 10 分钟
_STALE_TTL = 1800.0          # 上游失败时最多复用 30 分钟旧结果
_MAX_WORKERS = 10

# ── 上游接口 ───────────────────────────────────
_SINA_KLINE = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               "CN_MarketData.getKLineData?symbol={symbol}&scale={scale}&ma=no&datalen={datalen}")
_TENCENT_MINUTE = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={symbol}"
_TENCENT_QUOTE = "https://qt.gtimg.cn/q={symbols}"

_SINA_HEADERS = {"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"}
_TENCENT_HEADERS = {"Referer": "https://gu.qq.com/", "User-Agent": "Mozilla/5.0"}

# ── 进程内缓存 ─────────────────────────────────
_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_CACHE_LOCK = threading.Lock()
_BAR_CACHE: dict[str, tuple[float, list[dict]]] = {}
_BAR_LOCK = threading.Lock()
_HK_MIN_CACHE: dict[str, tuple[float, dict]] = {}
_HK_MIN_LOCK = threading.Lock()
_HK_PREV_CACHE: dict[str, tuple[float, dict]] = {}
_HK_PREV_LOCK = threading.Lock()


# ═══════════════════════════════════════════════
# 时间轴
# ═══════════════════════════════════════════════

def _now() -> datetime.datetime:
    """当前时间（独立函数便于测试冻结时间）。"""
    return datetime.datetime.now()


def _is_trading_time_now() -> bool:
    """当前是否 A 股交易时段（9:30-15:00，含午休；用于选择缓存 TTL）"""
    try:
        now = _now()
        if not is_trading_day(now.date()):
            return False
        return datetime.time(9, 30) <= now.time() < datetime.time(15, 0)
    except Exception:
        return False


def _cache_ttl() -> float:
    return _TRADING_TTL if _is_trading_time_now() else _IDLE_TTL


def _session_offset(hhmm: str) -> int:
    """A 股时段偏移：09:30→0，11:30→120，13:00→120，15:00→240。"""
    try:
        hour, minute = (int(x) for x in hhmm.split(":"))
    except (TypeError, ValueError):
        return 0
    mins = hour * 60 + minute
    if mins <= 570:          # 09:30 之前
        return 0
    if mins <= 690:          # 09:30-11:30
        return mins - 570
    if mins < 780:           # 11:30-13:00 午休
        return 120
    return min(240, 120 + (mins - 780))  # 13:00-15:00


def _canonical_times() -> list[tuple[str, int]]:
    """标准 5 分钟时间轴：09:35..11:30 / 13:05..15:00，共 48 点。"""
    out: list[tuple[str, int]] = []
    morning = datetime.datetime(2000, 1, 1, 9, 30)
    for minutes in range(5, 121, 5):
        out.append(((morning + datetime.timedelta(minutes=minutes)).strftime("%H:%M"), minutes))
    afternoon = datetime.datetime(2000, 1, 1, 13, 0)
    for minutes in range(5, 121, 5):
        out.append(((afternoon + datetime.timedelta(minutes=minutes)).strftime("%H:%M"),
                    120 + minutes))
    return out


# ═══════════════════════════════════════════════
# 持仓解析
# ═══════════════════════════════════════════════

def _market_for(code: str, market: str) -> str:
    """根据代码/市场前缀归一化：sh / sz / hk / bj（bj 暂不支持）。"""
    code = str(code).strip()
    if market == "hk":
        return "hk"
    if code.startswith(("6", "9")):
        return "sh"
    if code.startswith(("0", "3")):
        return "sz"
    if code.startswith(("4", "8")):
        return "bj"
    return market if market in ("sh", "sz") else "sz"


def _symbol_for(code: str, market: str) -> str:
    if market == "hk":
        return "hk" + str(code).zfill(5)
    return market + str(code)


def _prepare_holdings(code: str) -> list[dict]:
    """前十大持仓 → [{c,n,m,w,sym,supported}]，权重去重后保留。"""
    try:
        from fund_watch import _parse_holdings
        raw = _parse_holdings(code) or []
    except Exception as exc:
        log.debug("分时持仓解析失败 %s: %s", code, exc)
        return []

    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        c = str(item.get("c") or "").strip()
        if not c:
            continue
        try:
            weight = float(item.get("p") or 0)
        except (TypeError, ValueError):
            weight = 0.0
        if weight <= 0:
            continue
        market = _market_for(c, str(item.get("m") or ""))
        symbol = _symbol_for(c, market)
        if symbol in seen:
            continue
        seen.add(symbol)
        out.append({
            "c": c,
            "n": str(item.get("n") or ""),
            "m": market,
            "w": weight,
            "sym": symbol,
            "supported": market in ("sh", "sz", "hk"),
        })
    return out


# ═══════════════════════════════════════════════
# 行情获取
# ═══════════════════════════════════════════════

def _fetch_a_bars(symbol: str) -> list[dict]:
    """新浪 5 分钟 K 线 → [{d, t, c}]（升序）。"""
    url = _SINA_KLINE.format(symbol=symbol, scale=5, datalen=240)
    raw = _retry_fetch(url, headers=_SINA_HEADERS, retry_max=1, timeout=8)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    for point in data:
        day = str(point.get("day") or "")
        if len(day) < 16:
            continue
        try:
            close = float(point.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if close > 0:
            out.append({"d": day[:10], "t": day[11:16], "c": close})
    return out


def _fetch_a_prev_close(symbol: str, target_date: str) -> float | None:
    """5 分钟序列没有昨日收盘时，用日 K 补一次昨收。"""
    url = _SINA_KLINE.format(symbol=symbol, scale=240, datalen=10)
    raw = _retry_fetch(url, headers=_SINA_HEADERS, retry_max=1, timeout=8)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    prev = None
    for point in data:
        day = str(point.get("day") or "")[:10]
        try:
            close = float(point.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if day and day < target_date and close > 0:
            prev = close
    return prev


def _get_a_bars(symbol: str) -> tuple[list[dict], bool]:
    """带缓存的 A 股 5 分钟 K 线，返回 (bars, stale)。"""
    now = time.time()
    ttl = _cache_ttl()
    with _BAR_LOCK:
        entry = _BAR_CACHE.get(symbol)
    if entry and now - entry[0] < ttl:
        return entry[1], False
    bars = _fetch_a_bars(symbol)
    if bars:
        with _BAR_LOCK:
            _BAR_CACHE[symbol] = (time.time(), bars)
        return bars, False
    if entry:
        return entry[1], True
    return [], False


def _parse_hk_date(raw: str) -> str:
    """腾讯分时 date=20261028 → 2026-10-28。"""
    if len(raw) == 8 and raw.isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return ""


def _fetch_hk_minutes(symbol: str) -> dict:
    """腾讯港股 1 分钟分时 → {date, points:[(hhmm, price)]}（仅当日）。"""
    url = _TENCENT_MINUTE.format(symbol=symbol)
    raw = _retry_fetch(url, headers=_TENCENT_HEADERS, retry_max=1, timeout=8)
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
        node = (payload.get("data") or {}).get(symbol) or {}
        body = node.get("data") or {}
        date_raw = str(body.get("date") or "")
        lines = body.get("data") or []
    except (AttributeError, TypeError, ValueError):
        return {}
    date = _parse_hk_date(date_raw)
    points: list[tuple[str, float]] = []
    for line in lines:
        parts = str(line).split()
        if len(parts) < 2:
            continue
        hhmm = parts[0]
        if not re.fullmatch(r"\d{4}", hhmm):
            continue
        try:
            price = float(parts[1])
        except ValueError:
            continue
        if price > 0:
            points.append((f"{hhmm[:2]}:{hhmm[2:]}", price))
    points.sort()
    return {"date": date, "points": points}


def _get_hk_minutes(symbol: str) -> dict:
    now = time.time()
    ttl = _cache_ttl()
    with _HK_MIN_LOCK:
        entry = _HK_MIN_CACHE.get(symbol)
    if entry and now - entry[0] < ttl:
        return entry[1]
    data = _fetch_hk_minutes(symbol)
    if data.get("points"):
        with _HK_MIN_LOCK:
            _HK_MIN_CACHE[symbol] = (time.time(), data)
        return data
    if entry:
        return entry[1]
    return data


def _fetch_hk_prev_closes(symbols: list[str]) -> dict[str, dict]:
    """批量获取港股昨收：{hk00700: {prev, name}}。"""
    if not symbols:
        return {}
    now = time.time()
    ttl = _cache_ttl()
    missing: list[str] = []
    result: dict[str, dict] = {}
    with _HK_PREV_LOCK:
        for symbol in symbols:
            entry = _HK_PREV_CACHE.get(symbol)
            if entry and now - entry[0] < ttl:
                result[symbol] = entry[1]
            else:
                missing.append(symbol)
    if not missing:
        return result
    url = _TENCENT_QUOTE.format(symbols=",".join(missing))
    raw = fetch_bytes(url, headers=_TENCENT_HEADERS, retry_max=1, timeout=8)
    if not raw:
        return result
    text = raw.decode("gbk", errors="ignore")
    for line in text.split(";"):
        match = re.search(r'v_(hk\d+)="(.*?)"', line)
        if not match:
            continue
        symbol = match.group(1)
        fields = match.group(2).split("~")
        if len(fields) < 5:
            continue
        try:
            prev = float(fields[4])
        except (TypeError, ValueError):
            continue
        if prev <= 0:
            continue
        item = {"prev": prev, "name": fields[1] if len(fields) > 1 else ""}
        result[symbol] = item
        with _HK_PREV_LOCK:
            _HK_PREV_CACHE[symbol] = (time.time(), item)
    return result


# ═══════════════════════════════════════════════
# 曲线计算
# ═══════════════════════════════════════════════

def _price_at(items: list[tuple[str, float]], hhmm: str) -> float | None:
    """取 <= hhmm 的最后一根价格（前向填充）。"""
    if not items:
        return None
    keys = [item[0] for item in items]
    idx = bisect.bisect_right(keys, hhmm) - 1
    if idx < 0:
        return None
    return items[idx][1]


def _weighted_curve(holds: list[dict],
                    series: dict[str, list[tuple[str, float]]],
                    prev_close: dict[str, float],
                    times: list[tuple[str, int]]) -> tuple[list[dict], float]:
    """按权重合成涨跌幅曲线，返回 (points, 覆盖率)。"""
    included = [h for h in holds
                if h["sym"] in series and h["sym"] in prev_close and series[h["sym"]]]
    total_weight = sum(h["w"] for h in included)
    if total_weight <= 0:
        return [], 0.0

    points: list[dict] = []
    for hhmm, offset in times:
        weighted = 0.0
        for hold in included:
            prev = prev_close[hold["sym"]]
            price = _price_at(series[hold["sym"]], hhmm)
            if price is None:
                price = prev
            weighted += (price - prev) / prev * 100 * hold["w"]
        points.append({
            "t": hhmm,
            "off": offset,
            "pct": round(weighted / total_weight, 3),
        })
    return points, round(total_weight, 2)


def _last_pct_at(series: list[tuple[str, float]], prev: float, hhmm: str) -> float:
    price = _price_at(series, hhmm)
    if price is None or not prev:
        return 0.0
    return (price - prev) / prev * 100


def _append_live_point(points: list[dict], holds: list[dict],
                       series: dict[str, list[tuple[str, float]]],
                       prev_close: dict[str, float], target_date: str) -> None:
    """交易时段在最后一根 5 分钟 K 之后补一个实时点，保证图尾与表格涨跌一致。"""
    now = _now()
    if target_date != now.date().isoformat():
        return  # 看的是历史交易日，不能把今天的实时价接到昨天曲线上
    if not _is_trading_time_now() or now.time() >= datetime.time(15, 0):
        return
    if datetime.time(11, 30) <= now.time() < datetime.time(13, 0):
        return
    hhmm = now.strftime("%H:%M")
    offset = _session_offset(hhmm)
    if not points or offset <= points[-1]["off"]:
        return

    included = [h for h in holds if h["sym"] in series and h["sym"] in prev_close]
    total_weight = sum(h["w"] for h in included)
    if total_weight <= 0:
        return
    try:
        from fund_watch import _fetch_stock_quotes_batch
        quotes = _fetch_stock_quotes_batch([h["sym"] for h in included])
    except Exception:
        quotes = {}
    if not quotes:
        return

    weighted = 0.0
    for hold in included:
        quote = quotes.get(hold["sym"])
        if quote:
            pct = float(quote[1])
        else:
            pct = _last_pct_at(series[hold["sym"]], prev_close[hold["sym"]], points[-1]["t"])
        weighted += pct * hold["w"]
    points.append({
        "t": hhmm,
        "off": offset,
        "pct": round(weighted / total_weight, 3),
    })


_NAV_CACHE: dict[str, tuple[float, list[dict]]] = {}
_NAV_LOCK = threading.Lock()


def _load_navs(code: str) -> list[dict]:
    """优先共享净值缓存；没有当天缓存时补拉 LSJZ 第 1 页（10 分钟缓存）。"""
    try:
        navs = cast(list[dict], _get_fund_trend_navs(code))
    except Exception:
        navs = None
    if navs and len(navs) >= 2:
        return navs

    now = time.time()
    with _NAV_LOCK:
        entry = _NAV_CACHE.get(code)
    if entry and now - entry[0] < 600:
        return entry[1]
    try:
        from fund_watch import _fetch_nav_from_lsjz
        navs = cast(list[dict], _fetch_nav_from_lsjz(code, max_pages=1, timeout=5) or [])
    except Exception:
        navs = []
    if navs:
        with _NAV_LOCK:
            _NAV_CACHE[code] = (time.time(), navs)
    return navs


def _base_nav(code: str, target_date: str) -> tuple[float | None, str, float | None]:
    """读取本地净值缓存，返回 (target 前一日净值, 日期, target 日实际涨跌)。"""
    try:
        navs = _load_navs(code)
    except Exception:
        return None, "", None
    base = None
    base_date = ""
    actual_pct = None
    for item in navs:
        try:
            day = str(item.get("d") or "")
            raw_value = item.get("v")
            if raw_value is None:
                continue
            value = float(raw_value)
        except (TypeError, ValueError):
            continue
        if day < target_date:
            base, base_date = value, day
        elif day == target_date and base:
            actual_pct = round((value - base) / base * 100, 2)
    return base, base_date, actual_pct


# ═══════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════

def _build_index_intraday(code: str, name: str, symbol: str, target: str,
                          source: str = "index", use_actual: bool = True) -> dict | None:
    """用指数/场内 ETF 的 5 分钟 K 线合成当日走势（ETF联接指数或场内实时价）。"""
    try:
        bars, stale = _get_a_bars(symbol)
        if not bars:
            return None
        prev = _fetch_a_prev_close(symbol, target)
        if not prev:
            return None
        by_time = {b["t"]: b["c"] for b in bars if b["d"] == target}
        points: list[dict] = []
        for hhmm, offset in _canonical_times():
            close = by_time.get(hhmm)
            if close is None:
                continue
            points.append({
                "t": hhmm,
                "off": offset,
                "pct": round((close - prev) / prev * 100, 3),
            })
        if len(points) < 2:
            return None
        base_nav, base_date, actual_pct = _base_nav(code, target)
        if use_actual and actual_pct is not None:
            points[-1]["pct"] = round(float(actual_pct), 3)
        if base_nav:
            for point in points:
                point["nav"] = round(base_nav * (1 + point["pct"] / 100), 4)
        if source == "exchange":
            warnings = ["场内基金：按交易所实时价格估算，不是基金净值"]
        else:
            warnings = ["ETF联接基金：按跟踪指数估算，不是持仓估算"]
        if stale:
            warnings.append("行情来自缓存，可能延迟")
        return {
            "ok": True,
            "code": code,
            "name": name,
            "date": target,
            "base_nav": base_nav,
            "base_date": base_date,
            "points": points,
            "last_pct": points[-1]["pct"],
            "actual_pct": actual_pct,
            "coverage": 100.0,
            "holdings_count": 0,
            "hk_weight": 0.0,
            "is_trading": target == _now().strftime("%Y-%m-%d") and _is_trading_time_now(),
            "stale": stale,
            "warning": "；".join(warnings),
            "source": source,
            "tracking_index": symbol,
            "updated_at": _now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    except Exception:
        return None


def _build_intraday(code: str, target_date: str | None = None) -> dict:
    now = _now()
    today = now.date().isoformat()
    # 场内 ETF/LOF：直接用交易所 5 分钟价格走势，不走持仓/指数估算
    try:
        from fund_watch import _is_exchange_fund, _exchange_symbol
        if _is_exchange_fund(code):
            _sym = _exchange_symbol(code)
            _bars, _ = _get_a_bars(_sym)
            _dates = sorted({b["d"] for b in _bars if b.get("d")}) if _bars else []
            if target_date:
                _target = str(target_date)
            elif today in _dates and now.time() >= datetime.time(9, 35):
                _target = today
            elif _dates:
                _target = _dates[-1]  # 凌晨/周末看最近一个交易日，而不是空白的“今天”
            else:
                _target = today
            _ex_data = _build_index_intraday(
                code, _get_fund_name(code), _sym, _target,
                source="exchange", use_actual=False)
            if _ex_data is not None:
                return _ex_data
    except Exception:
        pass
    holds = _prepare_holdings(code)
    supported = [h for h in holds if h["supported"]]
    if not supported:
        return {
            "ok": False,
            "code": code,
            "reason": "no_holdings",
            "error": "该基金无股票持仓数据，暂不支持分时估算",
        }

    a_holds = [h for h in supported if h["m"] in ("sh", "sz")]
    hk_holds = [h for h in supported if h["m"] == "hk"]

    a_bars: dict[str, list[dict]] = {}
    hk_minutes: dict[str, dict] = {}
    hk_prev: dict[str, dict] = {}
    stale = False

    with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as executor:
        a_futures = {executor.submit(_get_a_bars, h["sym"]): h["sym"] for h in a_holds}
        hk_futures = {executor.submit(_get_hk_minutes, h["sym"]): h["sym"] for h in hk_holds}
        hk_prev_future = (executor.submit(_fetch_hk_prev_closes, [h["sym"] for h in hk_holds])
                          if hk_holds else None)
        for a_future in as_completed(a_futures):
            symbol = a_futures[a_future]
            try:
                bars, bar_stale = a_future.result()
            except Exception as exc:
                log.debug("A股分时获取失败 %s: %s", symbol, exc)
                bars, bar_stale = [], False
            a_bars[symbol] = bars
            stale = stale or bar_stale
        for hk_future in as_completed(hk_futures):
            symbol = hk_futures[hk_future]
            try:
                hk_minutes[symbol] = hk_future.result()
            except Exception as exc:
                log.debug("港股分时获取失败 %s: %s", symbol, exc)
                hk_minutes[symbol] = {}
        if hk_prev_future is not None:
            try:
                hk_prev = hk_prev_future.result()
            except Exception as exc:
                log.debug("港股昨收获取失败: %s", exc)
                hk_prev = {}

    # ── 目标日期：优先今天（A 股已开盘且已有今日 K 线），否则最近有数据的交易日 ──
    a_dates = {bar["d"] for bars in a_bars.values() for bar in bars}
    hk_dates = {str(data["date"]) for data in hk_minutes.values() if data.get("date")}
    if target_date:
        target = str(target_date)
    elif today in a_dates and now.time() >= datetime.time(9, 35):
        target = today
    elif a_dates:
        target = max(a_dates)
    elif hk_dates:
        target = max(hk_dates)
    else:
        target = today

    # ── 每只持仓的当日价格序列 + 昨收 ──
    series: dict[str, list[tuple[str, float]]] = {}
    prev_close: dict[str, float] = {}
    for hold in a_holds:
        bars = a_bars.get(hold["sym"]) or []
        day_bars = [(bar["t"], bar["c"]) for bar in bars if bar["d"] == target]
        if not day_bars:
            continue
        prev = None
        for bar in bars:
            if bar["d"] < target:
                prev = bar["c"]
        if prev is None:
            prev = _fetch_a_prev_close(hold["sym"], target)
        if not prev:
            continue
        series[hold["sym"]] = day_bars
        prev_close[hold["sym"]] = prev

    hk_included_weight = 0.0
    for hold in hk_holds:
        hk_included_weight += hold["w"]
        data = hk_minutes.get(hold["sym"]) or {}
        if data.get("date") != target:
            continue
        prev = (hk_prev.get(hold["sym"]) or {}).get("prev")
        if not prev:
            continue
        hk_points: list[tuple[str, float]] = [
            (str(hhmm), float(price)) for hhmm, price in data.get("points", [])
            if "09:30" <= hhmm <= "15:00"
        ]
        if not hk_points:
            continue
        series[hold["sym"]] = hk_points
        prev_close[hold["sym"]] = float(prev)

    if not series:
        return {
            "ok": False,
            "code": code,
            "reason": "upstream_failed",
            "error": "分时行情获取失败，请稍后重试",
            "date": target,
        }

    # ── 只画到当前已有时点，避免盘中把未来时段画成一条横线 ──
    max_offset = 0
    for items in series.values():
        if items:
            max_offset = max(max_offset, _session_offset(items[-1][0]))
    times = [(hhmm, offset) for hhmm, offset in _canonical_times() if offset <= max_offset]
    if not times:
        return {
            "ok": False,
            "code": code,
            "reason": "insufficient_data",
            "error": "当日分时数据不足",
            "date": target,
        }

    points, coverage = _weighted_curve(supported, series, prev_close, times)
    if coverage < MIN_COVERAGE:
        _name = _get_fund_name(code)
        if "ETF联接" in _name or "联接" in _name:
            # ETF 联接基金：改用跟踪指数的 5 分钟走势，明确标注“指数估算”
            try:
                from fund_watch import _etf_tracking_index
                _index_sym = _etf_tracking_index(code)
            except Exception:
                _index_sym = None
            if _index_sym:
                _index_data = _build_index_intraday(code, _name, _index_sym, target)
                if _index_data is not None:
                    return _index_data
            return {
                "ok": False,
                "code": code,
                "reason": "etf_feeder",
                "error": (f"ETF联接基金主要持有目标ETF，前十大股票持仓仅占{coverage:.1f}%，"
                          "无法用股票持仓估算当日涨跌"),
                "date": target,
                "coverage": coverage,
            }
        return {
            "ok": False,
            "code": code,
            "reason": "low_coverage",
            "error": f"重仓股覆盖率过低（{coverage:.1f}%），无法可靠估算",
            "date": target,
            "coverage": coverage,
        }

    _append_live_point(points, supported, series, prev_close, target)

    base_nav, base_date, actual_pct = _base_nav(code, target)

    # 末点必须和自选表「涨跌」列同源：
    # - 官方净值已公布 → 用 actual_pct（表里会显示“净值”）
    # - 未公布 → 用当前持仓估算值（尤其港股收盘后仍会变，15:00 的旧末点会对不上表）
    _final_pct = actual_pct
    if _final_pct is None and _now().hour >= 15:
        try:
            # 收盘后和自选表完全同一个取值函数，避免两边各自估算出现 0.0x 的差异；
            # 盘中分时末点由 _append_live_point 实时生成，不需要再覆盖。
            from fund_watch import _parse_real_time
            _td_now, _td_src = _parse_real_time(code)
            if _td_now is not None:
                _final_pct = round(float(_td_now), 3)
        except Exception:
            pass
    if _final_pct is not None and points:
        points[-1]["pct"] = round(float(_final_pct), 3)
        points[-1]["is_close"] = True

    if base_nav:
        for point in points:
            point["nav"] = round(base_nav * (1 + point["pct"] / 100), 4)

    is_trading = target == today and _is_trading_time_now()
    warnings: list[str] = []
    if coverage < LOW_COVERAGE:
        warnings.append("前十大持仓覆盖率偏低，估算误差可能较大")
    if hk_included_weight >= 5.0:
        warnings.append("港股 15:00 后变动未计入")
        if target != today:
            warnings.append("港股分时仅当日，历史日期未含港股")
    if stale:
        warnings.append("部分行情来自缓存，数据可能延迟")
    if actual_pct is not None:
        warnings.append("今日净值已公布，图中为盘中估算")

    return {
        "ok": True,
        "code": code,
        "name": _get_fund_name(code),
        "date": target,
        "base_nav": base_nav,
        "base_date": base_date,
        "points": points,
        "last_pct": points[-1]["pct"] if points else 0.0,
        "actual_pct": actual_pct,
        "coverage": coverage,
        "holdings_count": len(holds),
        "hk_weight": round(hk_included_weight, 2),
        "is_trading": is_trading,
        "stale": stale,
        "warning": "；".join(warnings),
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _mark_stale(data: dict) -> dict:
    """复制一份旧结果并追加「数据可能延迟」提示，避免污染缓存。"""
    stale_data = dict(data)
    stale_data["stale"] = True
    warning = str(stale_data.get("warning") or "").strip("；")
    if "数据可能延迟" not in warning:
        warning = f"{warning}；数据可能延迟" if warning else "数据可能延迟"
    stale_data["warning"] = warning
    return stale_data


def api_fund_intraday(code: str) -> dict:
    """基金当天分时图（持仓估算），带 60s 缓存与失败回退。"""
    code = str(code or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        return {"ok": False, "code": code, "reason": "invalid_code", "error": "code 格式错误"}

    now = time.time()
    key = (code, _now().date().isoformat())
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
    if entry and now - entry[0] < _cache_ttl():
        return entry[1]

    try:
        data = _build_intraday(code)
    except Exception as exc:
        log.error("/api/fund-intraday 异常 %s", code, exc_info=True)
        if entry and now - entry[0] <= _STALE_TTL:
            return _mark_stale(entry[1])
        return {"ok": False, "code": code, "reason": "upstream_failed", "error": str(exc)}

    if data.get("ok"):
        with _CACHE_LOCK:
            _CACHE[key] = (time.time(), data)
    elif entry and now - entry[0] <= _STALE_TTL:
        return _mark_stale(entry[1])
    return data
