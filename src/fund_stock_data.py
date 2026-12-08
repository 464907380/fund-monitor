# -*- coding: utf-8 -*-
"""持仓个股详情数据（日K线/财务指标FGL/公司概况）的 SQLite 存储 + 批量预取。

- 长期保存（不裁剪），增量更新：K线每天补最新、FGL跨报告期、概况长期
- 供 fund_server（点击持仓）与 fund_recommend（推荐后顺带积累）共用
- 预取把"点击持仓需要的数据"提前拉好存库 → 点击时直接命中，秒开
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import time
from typing import Callable

from fund_utils import HISTORY_DIR, log

# ── SQLite 存储 ──────────────────────────────
_F10_DB_PATH = os.path.join(HISTORY_DIR, "data", "fund_stock_detail_cache.db")
_F10_DB_INIT = False


def _db_conn():
    """SQLite 连接（WAL，允许跨进程并发读写）"""
    import sqlite3
    _conn = sqlite3.connect(_F10_DB_PATH, timeout=30, check_same_thread=False)
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA synchronous=NORMAL")
    return _conn


def _db_init() -> None:
    """建表 + 旧 json 一次性迁移到 SQLite"""
    global _F10_DB_INIT
    if _F10_DB_INIT:
        return
    _F10_DB_INIT = True
    try:
        os.makedirs(os.path.dirname(_F10_DB_PATH), exist_ok=True)
        _conn = _db_conn()
        _conn.execute("CREATE TABLE IF NOT EXISTS stock_detail ("
                      "code TEXT NOT NULL, kind TEXT NOT NULL, ts REAL NOT NULL, "
                      "data TEXT NOT NULL, PRIMARY KEY (code, kind))")
        _conn.commit()
        _conn.close()
        _json_path = os.path.join(HISTORY_DIR, "data", "fund_stock_detail_cache.json")
        if os.path.exists(_json_path):
            try:
                _c = _db_conn()
                _cnt = _c.execute("SELECT COUNT(*) FROM stock_detail").fetchone()[0]
                _c.close()
            except Exception:
                _cnt = -1
            if _cnt == 0:
                with open(_json_path, encoding="utf-8") as _f:
                    _old = json.load(_f)
                if isinstance(_old, dict) and _old:
                    _rows = []
                    for _k, (_ts, _data) in _old.items():
                        _part = _k.split("_", 1)
                        if len(_part) == 2:
                            _rows.append((_part[1], _part[0], _ts, json.dumps(_data, ensure_ascii=False)))
                    if _rows:
                        _conn = _db_conn()
                        _conn.executemany(
                            "INSERT OR REPLACE INTO stock_detail (code, kind, ts, data) VALUES (?,?,?,?)", _rows)
                        _conn.commit()
                        _conn.close()
    except Exception:
        pass


def load_stock_cache() -> dict:
    """读取个股详情缓存 {key: [ts, data]}（SQLite），失败返回空。key = {kind}_{code}"""
    _db_init()
    try:
        _conn = _db_conn()
        _rows = _conn.execute("SELECT code, kind, ts, data FROM stock_detail").fetchall()
        _conn.close()
        out = {}
        for _c, _k, _ts, _d in _rows:
            try:
                out[f"{_k}_{_c}"] = [_ts, json.loads(_d)]
            except Exception:
                pass
        return out
    except Exception:
        return {}


def get_stock_detail(code: str, kind: str) -> tuple[float, object] | None:
    """读取单条个股/ETF详情缓存（不加载整库）。"""
    _db_init()
    try:
        conn = _db_conn()
        row = conn.execute("SELECT ts, data FROM stock_detail WHERE code=? AND kind=?",
                           (code, kind)).fetchone()
        conn.close()
        if row:
            return float(row[0]), json.loads(row[1])
    except Exception:
        pass
    return None


def save_stock_detail(code: str, kind: str, data: object) -> None:
    """写入单条个股/ETF详情缓存。"""
    _db_init()
    try:
        conn = _db_conn()
        conn.execute("INSERT OR REPLACE INTO stock_detail(code, kind, ts, data) VALUES (?,?,?,?)",
                     (code, kind, time.time(), json.dumps(data, ensure_ascii=False)))
        conn.commit()
        conn.close()
    except Exception:
        pass


def save_stock_cache(cache: dict) -> None:
    """把内存个股详情缓存合并写入 SQLite（upsert，长期保存不裁剪）"""
    _db_init()
    try:
        _rows = []
        for _k, (_ts, _data) in cache.items():
            _part = _k.split("_", 1)
            if len(_part) == 2:
                _rows.append((_part[1], _part[0], _ts, json.dumps(_data, ensure_ascii=False)))
        _conn = _db_conn()
        if _rows:
            _conn.executemany(
                "INSERT OR REPLACE INTO stock_detail (code, kind, ts, data) VALUES (?,?,?,?)", _rows)
        _conn.commit()
        _conn.close()
    except Exception:
        pass


# ── 批量预取（推荐后顺带积累）────────────────────
_KLINE_TPL = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
              "CN_MarketData.getKLineData?symbol={mk}{code}&scale=240&ma=no&datalen=1023")
_KLINE_INC_TPL = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                  "CN_MarketData.getKLineData?symbol={mk}{code}&scale=240&ma=no&datalen={dl}")
_FGL_TPL = "https://vip.stock.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine/stockid/{code}/displaytype/4.phtml"
_CORP_TPL = "https://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpInfo/stockid/{code}.phtml"
# 缓存有效周期（与点击持仓端阈值一致）：FGL财务指标按报告期判断，概况几乎不变(365天)
_FGL_TTL = 90 * 86400
_CORP_TTL = 365 * 86400
_FGL_RETRY_INTERVAL = 86400  # 报告期已过期但上游还没更新时，同一只股票每天最多重试一次
_REPORT_DATE_RE = re.compile(
    r'<strong>\s*报告日期\s*</strong></td>\s*<td[^>]*>\s*(\d{4}-\d{2}-\d{2})'
)


def parse_report_date(html: str) -> str:
    """从新浪 FGL 财务指标页提取最新报告期（YYYY-MM-DD），失败返回空串。"""
    if not html:
        return ""
    match = _REPORT_DATE_RE.search(html)
    return match.group(1) if match else ""


def latest_expected_report_date(today: _dt.date | None = None) -> str:
    """当前时点 A 股「理应已披露」的最新报告期。

    披露截止日：一季报 4/30、半年报 8/31、三季报 10/31、年报次年 4/30。
    取截止日后的最近报告期，避免在报告期内过早把旧数据当最新。
    """
    day = today or _dt.date.today()
    year = day.year
    if day >= _dt.date(year, 11, 1):
        return f"{year}-09-30"
    if day >= _dt.date(year, 9, 1):
        return f"{year}-06-30"
    if day >= _dt.date(year, 5, 1):
        return f"{year}-03-31"
    return f"{year - 1}-09-30"


def fgl_needs_refresh(html: str, cached_ts: float, now: float | None = None,
                      fallback_ttl: float = _FGL_TTL) -> bool:
    """判断 FGL 缓存是否需要重抓。

    优先看缓存里的「报告日期」：比当前应披露报告期旧就重抓；但同一只股票
    每天最多重试一次（上游报告可能晚几天才更新）。报告日期解析失败时退回
    按缓存年龄判断。
    """
    current = time.time() if now is None else now
    report_date = parse_report_date(html)
    if report_date:
        expected = latest_expected_report_date(_dt.date.fromtimestamp(current))
        if report_date < expected:
            return current - cached_ts >= _FGL_RETRY_INTERVAL
        return False
    return current - cached_ts >= fallback_ttl


def prefetch_stock_details(stocks: list[tuple[str, str]], max_workers: int = 20, timeout: float = 6.0,
                           on_progress: Callable[[int, int], None] | None = None) -> int:
    """批量拉取个股详情（日K线/FGL财务指标/公司概况）存 SQLite，长期保存。

    stocks: [(code, market), ...]（market: sh/sz，港股跳过）
    按缺口动态补全：K线按缓存最后日期动态拉取根数、FGL(90天)/概况(365天)按缓存年龄
    过期重拉，全部更新到最新 → 点击持仓时零网络直接命中。返回新增/更新的条目数。
    on_progress(done, total): 可选进度回调（done/total=已完成工作条数/总条数），用于前端进度展示。
    """
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor as _TPE, as_completed as _AC
    _db_init()
    if not stocks:
        return 0
    _now = time.time()
    # 去重 + 去港股
    _uniq: dict[str, str] = {}
    for code, mk in stocks:
        if code and mk in ("sh", "sz") and code not in _uniq:
            _uniq[code] = mk
    if not _uniq:
        return 0
    # 读现有缓存，只处理缺失的；已有 K 线的做增量补最新（推荐时把持仓股K线更新到今天）
    cache = load_stock_cache()
    _kl_todo = {c: m for c, m in _uniq.items() if f"kline_{c}" not in cache}

    def _inc_datalen(kl_data: list) -> int:
        """按缓存最后交易日距今天的天数估算所需根数（工作日+余量），旧缓存一次补全"""
        if not kl_data:
            return 8
        try:
            _last = _dt.datetime.strptime(kl_data[-1].get("day", ""), "%Y-%m-%d").date()
            _days = (_dt.date.today() - _last).days
            if _days <= 3:
                return 8
            return max(8, min(int(_days * 5 / 7) + 4, 1023))
        except Exception:
            return 8

    _kl_inc = {c: (m, _inc_datalen(cache[f"kline_{c}"][1])) for c, m in _uniq.items()
               if f"kline_{c}" in cache}
    def _fgl_stale(code: str) -> bool:
        entry = cache.get(f"fgl_{code}")
        if not entry or not entry[1]:
            return True
        return fgl_needs_refresh(entry[1], entry[0], _now)

    _fgl_todo = [c for c in _uniq if _fgl_stale(c)]
    _corp_todo = [c for c in _uniq if f"corp_{c}" not in cache or _now - cache[f"corp_{c}"][0] >= _CORP_TTL]
    added = 0
    # 进度计数：总工作量=各块待拉条数之和（K线全量/增量/FGL/概况）
    _total_work = len(_kl_todo) + len(_kl_inc) + len(_fgl_todo) + len(_corp_todo)
    _done_work = 0

    def _tick() -> None:
        nonlocal _done_work
        _done_work += 1
        if on_progress and (_done_work % 20 == 0 or _done_work == _total_work):
            try:
                on_progress(_done_work, _total_work)
            except Exception:
                pass

    def _get(url: str) -> str | None:
        try:
            _req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(_req, timeout=timeout) as _r:
                return _r.read().decode("gbk", errors="ignore")
        except Exception:
            return None

    # 日K线（JSON，utf-8）
    if _kl_todo:
        def _fetch_kl(item):
            c, m = item
            try:
                _req = urllib.request.Request(_KLINE_TPL.format(mk=m, code=c),
                                              headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(_req, timeout=timeout) as _r:
                    return c, json.loads(_r.read().decode())
            except Exception:
                return c, None
        with _TPE(max_workers=max_workers) as _ex:
            _futs = {_ex.submit(_fetch_kl, i): i for i in _kl_todo.items()}
            for _f in _AC(_futs):
                c, data = _f.result()
                _tick()
                if data:
                    cache[f"kline_{c}"] = [_now, data]
                    added += 1
    # 增量 K 线：已有缓存的按动态根数补全到当天（点击持仓不再触发增量）
    if _kl_inc:
        def _fetch_inc(item):
            c, (m, dl) = item
            try:
                _req = urllib.request.Request(_KLINE_INC_TPL.format(mk=m, code=c, dl=dl),
                                              headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(_req, timeout=timeout) as _r:
                    return c, json.loads(_r.read().decode())
            except Exception:
                return c, None
        with _TPE(max_workers=max_workers) as _ex:
            _futs = {_ex.submit(_fetch_inc, i): i for i in _kl_inc.items()}
            for _f in _AC(_futs):
                c, new = _f.result()
                _tick()
                if not new:
                    continue
                _old = cache.get(f"kline_{c}")
                if not _old or not _old[1]:
                    continue
                _exist = {p["day"] for p in _old[1]}
                _merged = list(_old[1]) + [p for p in new if p.get("day") and p["day"] not in _exist]
                if len(_merged) > len(_old[1]):
                    _merged.sort(key=lambda p: p["day"])
                    cache[f"kline_{c}"] = [_now, _merged]
                    added += 1
    # FGL / 概况（html，gbk）
    if _fgl_todo:
        with _TPE(max_workers=max_workers) as _ex:
            _futs = {_ex.submit(lambda c: (c, _get(_FGL_TPL.format(code=c))), c): c for c in _fgl_todo}
            for _f in _AC(_futs):
                c, html = _f.result()
                _tick()
                if html:
                    cache[f"fgl_{c}"] = [_now, html]
                    added += 1
    if _corp_todo:
        with _TPE(max_workers=max_workers) as _ex:
            _futs = {_ex.submit(lambda c: (c, _get(_CORP_TPL.format(code=c))), c): c for c in _corp_todo}
            for _f in _AC(_futs):
                c, html = _f.result()
                _tick()
                if html:
                    cache[f"corp_{c}"] = [_now, html]
                    added += 1
    if added:
        save_stock_cache(cache)
    log.info("预取个股详情: 更新 %d 条 (K线全量%d/增量%d/FGL%d/概况%d, 共%ds)", added,
             len(_kl_todo), len(_kl_inc), len(_fgl_todo), len(_corp_todo), len(_uniq))
    return added
