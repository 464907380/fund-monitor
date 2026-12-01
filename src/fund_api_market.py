"""
市场类 API 处理（大盘指数/分时/日K）—— 从 fund_server.Handler 拆分
纯数据获取 + 解析 + 返回，不依赖 Handler 私有状态，便于单独测试与复用。
"""
import json
import os
import time
import threading
import datetime

from config import get_timeout
from fund_utils import fetch, fetch_bytes, is_trading_day, log


# ── 大盘数据短缓存：新浪接口慢(2-23s)且偶发超时，页面每次刷新/轮询重复打新浪
#    会让看板变慢甚至消失。盘中短 TTL(指数15s/分时15s/K线60s)，盘后数据固定用 300s。──
_MARKET_CACHE: dict[str, tuple[float, dict]] = {}
_MARKET_CACHE_LOCK = threading.Lock()


def _is_trading_time_now() -> bool:
    """当前是否交易时段(9:30-15:00 且为交易日)"""
    try:
        now = datetime.datetime.now()
        if not is_trading_day(now.date()):
            return False
        t = now.time()
        return datetime.time(9, 30) <= t < datetime.time(15, 0)
    except Exception:
        return False


def _market_cached(key: str, ttl_on: float, fn) -> dict:
    """带 TTL 的大盘缓存：盘中用 ttl_on，盘后/非交易用 300s。失败结果不缓存。"""
    now = time.time()
    is_trading = _is_trading_time_now()
    _ttl = ttl_on if is_trading else 300.0
    cached = None
    with _MARKET_CACHE_LOCK:
        cached = _MARKET_CACHE.get(key)
        if cached and now - cached[0] < _ttl:
            return cached[1]
    _data = fn()
    if not isinstance(_data, dict) or not _data.get("ok"):
        stale_ttl = 1800.0 if is_trading else 86400.0
        if cached and now - cached[0] <= stale_ttl:
            _stale_data = dict(cached[1])
            _stale_data["stale"] = True
            return _stale_data
        return _data  # 失败不缓存，下次继续尝试
    with _MARKET_CACHE_LOCK:
        _MARKET_CACHE[key] = (time.time(), _data)
    return _data


# ── 大盘K线本地 SQLite 缓存：接口单次 14~22 秒，落库后点开直接本地读 ──
_KLINE_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "data", "market_kline_cache.db")
_KLINE_DB_INIT = False
_KLINE_REFRESHING: set[str] = set()
_KLINE_REFRESH_LOCK = threading.Lock()


def _kline_db():
    import sqlite3
    conn = sqlite3.connect(_KLINE_DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _kline_db_init() -> None:
    global _KLINE_DB_INIT
    if _KLINE_DB_INIT:
        return
    _KLINE_DB_INIT = True
    try:
        os.makedirs(os.path.dirname(_KLINE_DB_PATH), exist_ok=True)
        conn = _kline_db()
        conn.execute("CREATE TABLE IF NOT EXISTS market_kline ("
                     "period TEXT PRIMARY KEY, ts REAL NOT NULL, data TEXT NOT NULL)")
        conn.commit()
        conn.close()
    except Exception as e:
        log.debug("大盘K线缓存库初始化失败: %s", e)


def _load_kline_cache(period: str) -> tuple[float, dict] | None:
    _kline_db_init()
    try:
        conn = _kline_db()
        row = conn.execute("SELECT ts, data FROM market_kline WHERE period=?", (period,)).fetchone()
        conn.close()
        if row:
            return float(row[0]), json.loads(row[1])
    except Exception:
        pass
    return None


def _save_kline_cache(period: str, data: dict) -> None:
    _kline_db_init()
    try:
        conn = _kline_db()
        conn.execute("INSERT OR REPLACE INTO market_kline(period, ts, data) VALUES (?,?,?)",
                     (period, time.time(), json.dumps(data, ensure_ascii=False)))
        conn.commit()
        conn.close()
    except Exception as e:
        log.debug("大盘K线缓存写入失败 %s: %s", period, e)


def _refresh_kline_async(period: str) -> None:
    """后台刷新本地K线；同一周期只允许一个刷新线程。"""
    with _KLINE_REFRESH_LOCK:
        if period in _KLINE_REFRESHING:
            return
        _KLINE_REFRESHING.add(period)

    def _worker():
        try:
            data = _api_market_kline_impl(period)
            if isinstance(data, dict) and data.get("ok"):
                _save_kline_cache(period, data)
        except Exception:
            pass
        finally:
            with _KLINE_REFRESH_LOCK:
                _KLINE_REFRESHING.discard(period)

    threading.Thread(target=_worker, name=f"market-kline-{period}", daemon=True).start()


def _kline_cache_ttl() -> float:
    # 盘中日K最后一根会变，5分钟刷新；收盘后/非交易日基本固定，30分钟刷新
    return 300.0 if _is_trading_time_now() else 1800.0


def api_market_indices() -> dict:
    """大盘指数实时行情（新浪，带 3 秒短缓存；前端 5 秒轮询）"""
    return _market_cached("indices", 3, _api_market_indices_impl)


def _api_market_indices_impl() -> dict:
    """大盘指数实时行情（新浪）"""
    try:
        today = datetime.date.today()
        now = datetime.datetime.now()
        is_trading = (is_trading_day(today)
                      and 9 <= now.hour < 15)
        url = "http://hq.sinajs.cn/list=sh000001,sz399001,sz399006"
        raw = fetch_bytes(url, {"Referer": "https://finance.sina.com.cn/"})
        indices = []
        if raw:
            text = raw.decode("gbk", errors="ignore")
            for line in text.strip().split("\n"):
                if "hq_str_" not in line:
                    continue
                parts = line.split('"')
                if len(parts) < 2:
                    continue
                symbol = line.partition("=")[0].rsplit("_", 1)[-1].strip()
                fields = parts[1].split(",")
                if len(fields) < 30:
                    continue
                name = fields[0]
                prev_close = float(fields[2]) if fields[2] else 0
                price = float(fields[3]) if fields[3] else 0
                chg_pts = price - prev_close
                chg_pct = (chg_pts / prev_close * 100) if prev_close else 0
                indices.append({
                    "name": name, "symbol": symbol, "price": price,
                    "prev_close": prev_close,
                    "change_points": round(chg_pts, 2),
                    "change_pct": round(chg_pct, 2),
                })
        return {"ok": True, "indices": indices, "is_trading": is_trading}
    except Exception as e:
        log.error("/api/market-indices 异常", exc_info=True)
        return {"ok": False, "error": str(e)}


def _trading_offset(day_str: str) -> int:
    """计算交易偏移量（分钟），09:30→0, 11:30→120, 13:00→120, 15:00→240"""
    try:
        dt = datetime.datetime.strptime(day_str, "%Y-%m-%d %H:%M:%S")
        mins = dt.hour * 60 + dt.minute
        if mins < 570:  # 09:30 之前
            return 0
        if mins <= 690:  # 09:30-11:30
            return mins - 570
        if mins < 780:  # 11:30-13:00 午休
            return 120
        return 120 + (mins - 780)  # 13:00-15:00
    except Exception:
        return 0


def _fetch_pre_close(sym: str, ref_day: str) -> float | None:
    """从日K线获取 ref_day 前一交易日的收盘价（昨收）"""
    try:
        daily_url = (f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                     f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen=10")
        raw_daily = fetch(daily_url)
        daily_data = json.loads(raw_daily)
        if daily_data:
            for p in reversed(daily_data):
                if p.get("day", "")[:10] < ref_day and p.get("close"):
                    return float(p["close"])
    except Exception:
        pass
    return None


def api_market_trends() -> dict:
    """大盘指数当日5分钟K线数据（用于画分时折线图，带短缓存）"""
    return _market_cached("trends", 15, _api_market_trends_impl)


def _api_market_trends_impl() -> dict:
    """大盘指数当日5分钟K线数据（用于画分时折线图）"""
    try:
        now = datetime.datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        symbols = [
            ("sh000001", "上证指数"),
            ("sz399001", "深证成指"),
            ("sz399006", "创业板指"),
        ]
        live_data = api_market_indices()
        live_prices = {
            item["symbol"]: item["price"]
            for item in live_data.get("indices", [])
            if item.get("symbol") and item.get("price", 0) > 0
        } if live_data.get("ok") and live_data.get("is_trading") else {}
        result = []
        for sym, name in symbols:
            pt_list = []
            pre_close = None
            try:
                url = (f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                       f"CN_MarketData.getKLineData?symbol={sym}&scale=5&ma=no&datalen=48")
                raw = fetch(url)
                points = json.loads(raw) if raw else []
                if not isinstance(points, list):
                    raise ValueError("上游分时响应格式错误")
                today_points = [p for p in points if p.get("day", "").startswith(today_str)]
                if today_points:
                    display_day = today_str
                elif points:
                    display_day = points[-1].get("day", "")[:10]
                else:
                    display_day = today_str
                pre_close = _fetch_pre_close(sym, display_day)
                if pre_close is None:
                    for p in reversed(points):
                        if p.get("day", "")[:10] < display_day and p.get("close"):
                            pre_close = float(p["close"])
                            break
                if not today_points and points:
                    today_points = [p for p in points if p.get("day", "").startswith(display_day)]
                for p in today_points:
                    day_str = p.get("day", "")
                    close = float(p.get("close", 0))
                    off = _trading_offset(day_str)
                    pt_list.append({"t": day_str, "close": close, "offset": off})
            except Exception as e:
                log.warning("大盘分时获取失败 %s: %s", sym, e)
            current_price = live_prices.get(sym)
            if current_price is not None and pt_list:
                current_offset = max(
                    pt_list[-1]["offset"],
                    min(240, _trading_offset(now.strftime("%Y-%m-%d %H:%M:%S"))),
                )
                pt_list.append({
                    "t": now.strftime("%Y-%m-%d %H:%M:%S"),
                    "close": current_price,
                    "offset": current_offset,
                })
            closes = [pt["close"] for pt in pt_list]
            trend = {
                "name": name,
                "symbol": sym,
                "closes": closes,
                "points": pt_list,
                "pre_close": pre_close,
                "available": len(pt_list) >= 2,
            }
            if current_price is not None and pt_list:
                trend["current_price"] = current_price
            result.append(trend)
        if not any(trend["available"] for trend in result):
            return {"ok": False, "error": "所有指数分时数据暂不可用", "trends": result}
        return {"ok": True, "trends": result}
    except Exception as e:
        log.error("/api/market-trends 异常", exc_info=True)
        return {"ok": False, "error": str(e)}


# 大盘K线周期：label + 需要的交易日数（252/年，21/月，取常用近似）
MARKET_KLINE_PERIODS: dict[str, tuple[str, int]] = {
    "30d": ("近30日", 30),
    "1m": ("近1月", 22),
    "3m": ("近3月", 66),
    "6m": ("近6月", 126),
    "1y": ("近1年", 252),
    "2y": ("近2年", 504),
    "3y": ("近3年", 756),
}


def api_market_kline(period: str = "30d") -> dict:
    """大盘指数日K线：内存缓存 → SQLite 本地缓存 → 网络拉取。

    本地有数据时立即返回；过期则在后台刷新，不再让用户每次点开等 10~20 秒。
    """
    period = period if period in MARKET_KLINE_PERIODS else "30d"
    now = time.time()
    with _MARKET_CACHE_LOCK:
        mem = _MARKET_CACHE.get(f"kline:{period}")
        if mem and now - mem[0] < _kline_cache_ttl():
            return mem[1]
    cached = _load_kline_cache(period)
    if cached:
        ts, data = cached
        with _MARKET_CACHE_LOCK:
            _MARKET_CACHE[f"kline:{period}"] = (ts, data)
        if now - ts >= _kline_cache_ttl():
            _refresh_kline_async(period)
        return data
    # 首次没有任何本地数据，只能同步拉一次；之后都走本地
    data = _api_market_kline_impl(period)
    if isinstance(data, dict) and data.get("ok"):
        _save_kline_cache(period, data)
        with _MARKET_CACHE_LOCK:
            _MARKET_CACHE[f"kline:{period}"] = (time.time(), data)
    return data


def warm_market_kline_cache() -> None:
    """启动后在后台把所有常用周期预热到本地库，首次点开也尽量快。"""
    def _warm():
        for _p in MARKET_KLINE_PERIODS:
            try:
                cached = _load_kline_cache(_p)
                if cached and time.time() - cached[0] < _kline_cache_ttl():
                    continue
                data = _api_market_kline_impl(_p)
                if isinstance(data, dict) and data.get("ok"):
                    _save_kline_cache(_p, data)
                    with _MARKET_CACHE_LOCK:
                        _MARKET_CACHE[f"kline:{_p}"] = (time.time(), data)
            except Exception:
                continue
    threading.Thread(target=_warm, name="market-kline-warm", daemon=True).start()


def _api_market_kline_impl(period: str = "30d") -> dict:
    """大盘指数日K线（含成交量，用于画日K蜡烛图）。
    新浪日K接口(scale=240)当日/盘中不含未收盘的今日日K → 用今日5分钟K合成一根
    "今日日K"(O/H/L/C/成交量聚合)追加，使图上出现今天。非交易日无今日5分钟K则不加。
    period 支持 30d/1m/3m/6m/1y/2y/3y。"""
    try:
        label, days = MARKET_KLINE_PERIODS.get(period, MARKET_KLINE_PERIODS["30d"])
        symbols = [
            ("sh000001", "上证指数"),
            ("sz399001", "深证成指"),
            ("sz399006", "创业板指"),
        ]
        # 多取 10 根余量，合成今日K线后再截取目标周期
        fetch_len = min(1023, days + 10)
        live = api_market_indices()
        live_map = {
            item.get("symbol"): item
            for item in (live.get("indices") or [])
            if item.get("symbol")
        }
        _today = datetime.date.today().isoformat()
        result = []
        for sym, name in symbols:
            url = (f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                   f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={fetch_len}")
            raw = fetch(url)
            data = json.loads(raw)
            klines = []
            for p in data:
                klines.append({
                    "d": p.get("day", "")[:10],
                    "o": float(p.get("open", 0)),
                    "h": float(p.get("high", 0)),
                    "l": float(p.get("low", 0)),
                    "c": float(p.get("close", 0)),
                    "v": float(p.get("volume", 0)),
                })
            # 今日日K缺失 → 用今日5分钟K合成今日日K追加
            if not klines or klines[-1]["d"] != _today:
                try:
                    url5 = (f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                            f"CN_MarketData.getKLineData?symbol={sym}&scale=5&ma=no&datalen=120")
                    raw5 = fetch(url5)
                    d5 = json.loads(raw5)
                    _bars = [p for p in d5 if p.get("day", "").startswith(_today) and p.get("open")]
                    if _bars:
                        klines.append({
                            "d": _today,
                            "o": float(_bars[0]["open"]),
                            "h": max(float(p["high"]) for p in _bars),
                            "l": min(float(p["low"]) for p in _bars),
                            "c": float(_bars[-1]["close"]),
                            "v": sum(float(p.get("volume", 0) or 0) for p in _bars),
                        })
                except Exception:
                    pass  # 5分钟K失败则维持原状(无今日)
            live_item = live_map.get(sym) or {}
            current_price = live_item.get("price")
            prev_close = live_item.get("prev_close")
            if current_price and klines:
                # 盘中/收盘后用实时价对齐最后一根K线，避免图上收盘价落后于行情
                if klines[-1]["d"] == _today:
                    last = klines[-1]
                    last["c"] = float(current_price)
                    last["h"] = max(last["h"], float(current_price))
                    last["l"] = min(last["l"], float(current_price))
                else:
                    klines.append({
                        "d": _today,
                        "o": float(current_price),
                        "h": float(current_price),
                        "l": float(current_price),
                        "c": float(current_price),
                        "v": 0.0,
                    })
            klines = klines[-days:]
            item = {"name": name, "symbol": sym, "klines": klines, "period": period,
                    "period_label": label}
            if current_price:
                item["current_price"] = float(current_price)
            if prev_close:
                item["prev_close"] = float(prev_close)
            result.append(item)
        return {"ok": True, "period": period, "period_label": label, "klines": result}
    except Exception as e:
        log.error("/api/market-kline 异常", exc_info=True)
        return {"ok": False, "error": str(e)}


# 路由表：path -> 处理函数（返回 dict，由调用方统一转 JSON 响应）
MARKET_GET_ROUTES: dict[str, object] = {
    "/api/market-indices": api_market_indices,
    "/api/market-trends": api_market_trends,
    "/api/market-kline": api_market_kline,
}
