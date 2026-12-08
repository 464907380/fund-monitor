"""
基金优选 — 本地 HTTP 服务器
提供交互式网页 + API，用于增删监控基金。
"""
import json
import os
import re
import sys
import subprocess
import http.server
import threading
import time
import datetime
import urllib.parse
import concurrent.futures
import urllib.request
import logging

# 同目录模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fund_utils import read_all_heartbeats, read_heartbeat, is_heartbeat_alive, write_heartbeat, update_heartbeat, clear_heartbeat, heartbeat_age, is_trading_day, HISTORY_DIR, setup_log, _get_fund_name, _get_fund_trend_navs, _get_fund_trend_entry, _set_fund_trend_navs, _calendar_pct_series
from config import CFG, api_url, get_timeout, get_config

log = logging.getLogger("fund_server")

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ── 后台任务管理 ──
_recommend_state = {"proc": None}
_proc_lock = threading.Lock()

# ── 估算误差结算（盘中估算 vs 实际净值，后台幂等结算）──
_est_settle_lock = threading.Lock()
_est_settling = False
_est_last_settle_ts: float = 0.0
_EST_SETTLE_MIN_INTERVAL = 600  # 结算间隔秒数（10分钟），避免每次表格请求都触发长结算拖慢页面


def _trigger_settle_estimates() -> None:
    """后台结算估算误差（幂等 + 降频：最多每 10 分钟一次）"""
    global _est_settling, _est_last_settle_ts
    with _est_settle_lock:
        if _est_settling:
            return
        _now = time.time()
        if _now - _est_last_settle_ts < _EST_SETTLE_MIN_INTERVAL:
            return
        _est_last_settle_ts = _now
        _est_settling = True

    def _run() -> None:
        try:
            from fund_utils import settle_estimate_errors
            _settled = settle_estimate_errors()
            if _settled:
                global _fund_table_cache
                _fund_table_cache = None
                _recommend_table_cache["data"] = None
                log.info("估算差异已更新 %d 条，清空表格缓存", _settled)
        finally:
            global _est_settling
            with _est_settle_lock:
                _est_settling = False
        # 结算完成后低频回填历史差异（每天最多一次，补齐前几天的估算 vs 实际）
        _trigger_backfill_estimates()

    threading.Thread(target=_run, daemon=True).start()


# ── 历史估算差异回填（用当前持仓+历史股票行情补齐前几天的差异）──
# 默认每天最多一次；推荐结果文件更新后（新基金进榜）允许立即重跑——
# backfill 已预过滤只处理无记录基金，增量秒级，不会拖慢。
_backfill_lock = threading.Lock()
_backfill_last_ts: float = 0.0
_backfill_last_rec_mtime: float = 0.0


def _trigger_backfill_estimates() -> None:
    """后台回填历史估算差异。推荐结果更新时立即重跑（增量），否则每天最多一次。"""
    global _backfill_last_ts, _backfill_last_rec_mtime
    with _backfill_lock:
        _now = time.time()
        _rec_file = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
        _rec_mtime = os.path.getmtime(_rec_file) if os.path.exists(_rec_file) else 0
        # 推荐结果更新（新基金进榜）→ 允许重新回填；否则按 86400s 降频
        _rec_changed = _rec_mtime > _backfill_last_rec_mtime
        if not _rec_changed and _now - _backfill_last_ts < 86400:
            return
        _backfill_last_ts = _now
        _backfill_last_rec_mtime = max(_backfill_last_rec_mtime, _rec_mtime)

    def _run() -> None:
        try:
            from fund_utils import backfill_estimate_errors
            _filled = backfill_estimate_errors(days=10)
            if _filled:
                global _fund_table_cache
                _fund_table_cache = None
                _recommend_table_cache["data"] = None
                log.info("估算差异历史回填 %d 条，清空表格缓存", _filled)
        except Exception:
            log.warning("估算差异历史回填失败", exc_info=True)

    threading.Thread(target=_run, daemon=True).start()


# 估算误差结算时机：页面请求降频触发(_trigger_settle_estimates) + 点击徽章主动单只结算
# (settle_estimate_one in /api/est-error)。不再定时轮询自动结算，避免频繁后台请求。


# 通用任务进程跟踪（供启停控制使用）
_task_procs: dict[str, subprocess.Popen] = {}
_task_scripts = {
    "fund_monitor": "fund_monitor.py",
}
_task_heartbeats = {
    "fund_monitor": "fund_monitor",
}


def _spawn_task(task_id: str) -> bool:
    """启动一个定时任务，返回是否成功"""
    script_name = _task_scripts.get(task_id)
    if not script_name:
        return False
    script = os.path.join(_SCRIPT_DIR, script_name)
    hb_name = _task_heartbeats.get(task_id, task_id)
    try:
        _kw = {}
        if os.name == "nt":
            # 用 CREATE_NO_WINDOW：子进程完全不创建控制台窗口，杜绝黑框闪现
            # （CREATE_NEW_CONSOLE+SW_HIDE 在部分环境隐藏失效会闪黑框）
            _kw.update(creationflags=subprocess.CREATE_NO_WINDOW)
        proc = subprocess.Popen(
            [sys.executable, script],
            cwd=_SCRIPT_DIR,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **_kw,
        )
        # 立即写心跳，不等待
        write_heartbeat(hb_name)
        with _proc_lock:
            _task_procs[task_id] = proc
        def _wait_and_cleanup(p=proc, hb=hb_name, tid=task_id) -> None:
            p.wait()
            clear_heartbeat(hb)
            with _proc_lock:
                if _task_procs.get(tid) is p:
                    del _task_procs[tid]
        threading.Thread(target=_wait_and_cleanup, daemon=True).start()
        return True
    except Exception:
        clear_heartbeat(hb_name)
        return False


def _task_pid_alive(task_id: str) -> bool:
    """通过心跳 pid 检查任务进程是否已在运行（防止重复启动）
    Windows 上 os.kill(pid,0) 会报 WinError 87 而非'不存在'，改用 OpenProcess 检查。"""
    hb_name = _task_heartbeats.get(task_id, task_id)
    hb = read_heartbeat(hb_name)
    if not hb or not hb.get("pid"):
        return False
    pid = int(hb["pid"])
    try:
        if os.name == "nt":
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            _h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if _h:
                ctypes.windll.kernel32.CloseHandle(_h)
                return True
            return False
        else:
            os.kill(pid, 0)
            return True
    except (OSError, ProcessLookupError, PermissionError):
        return False
    except Exception:
        return False


def _stop_task(task_id: str) -> bool:
    """停止一个正在运行的任务"""
    with _proc_lock:
        proc = _task_procs.get(task_id)
        if proc and proc.poll() is None:
            proc.terminate()
            return True
        return False


def _spawn_recommend() -> bool:
    """启动推荐任务，返回是否成功"""
    script = os.path.join(_SCRIPT_DIR, "fund_recommend.py")
    # 防重复启动：已有推荐进程在跑则拒绝（避免并发写结果/心跳导致异常退出与显示错乱）
    with _proc_lock:
        _cur = _recommend_state.get("proc")
        if _cur and _cur.poll() is None:
            log.info("推荐进程已在运行，跳过本次启动")
            return False
    # 跨 server 重启的孤儿进程检测：心跳存在、新鲜(<10分钟)且未完成 → 说明有
    # 其它 server 启动的推荐仍在跑，拒绝启动避免并发写结果文件/心跳
    _hb = read_heartbeat("fund_recommend")
    if _hb and _hb.get("phase") not in ("完成", "失败") and heartbeat_age("fund_recommend") < 600:
        log.info("检测到其它推荐进程仍在运行，跳过本次启动")
        return False
    _err_f = None
    try:
        _kw = {}
        if os.name == "nt":
            # 用 CREATE_NO_WINDOW：子进程完全不创建控制台窗口，杜绝黑框闪现
            # （CREATE_NEW_CONSOLE+SW_HIDE 在部分环境隐藏失效会闪黑框）
            _kw.update(creationflags=subprocess.CREATE_NO_WINDOW)
        # stderr 重定向到文件（不用 DEVNULL），崩溃时保留 Traceback 便于诊断
        _err_f = open(os.path.join(_PROJECT_ROOT, "recommend_err.log"), "a", encoding="utf-8")
        proc = subprocess.Popen(
            # 与服务器一致启用 -X utf8，避免子进程中文日志/输出在 GBK 控制台下编码崩溃
            [sys.executable, "-X", "utf8", script],
            cwd=_SCRIPT_DIR,
            stdout=subprocess.DEVNULL,
            stderr=_err_f,
            **_kw,
        )
        # 立即写心跳，前端立刻就能看到进度（pid 用推荐进程自身，便于定位/存活检测）
        write_heartbeat("fund_recommend", progress=0, total=0, status="启动中", pid=proc.pid)
        with _proc_lock:
            _recommend_state["proc"] = proc

        def _wait_and_cleanup(p=proc, ef=_err_f) -> None:
            try:
                p.wait()
            finally:
                if ef is not None:
                    ef.close()
            if p.returncode != 0:
                _err_msg = f"推荐进程异常退出(code={p.returncode})，请查看 recommend.log"
                write_heartbeat("fund_recommend", progress=0, total=0, overall_pct=100,
                                phase="失败", status="失败", detail=_err_msg, error=_err_msg)
                log.error("推荐进程异常退出: %s", _err_msg)
                # 保留 30 秒再清除，给前端时间读取
                threading.Timer(30, clear_heartbeat, ["fund_recommend"]).start()
            else:
                # 延迟5秒清除，让前端有时间检测到"完成"状态后刷新表格
                threading.Timer(5, clear_heartbeat, ["fund_recommend"]).start()
            with _proc_lock:
                if _recommend_state["proc"] is p:
                    _recommend_state["proc"] = None

        threading.Thread(target=_wait_and_cleanup, daemon=True).start()
        return True
    except Exception as e:
        log.error("推荐启动异常", exc_info=True)
        clear_heartbeat("fund_recommend")
        if _err_f is not None:
            _err_f.close()
        return False





_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# ── fund-table 缓存 ──
_fund_table_cache: tuple[float, str] | None = None
_FUND_TABLE_CACHE_TTL = 5  # 首次/重复打开复用 5 秒；自动刷新带 fresh=1 仍强制重建
# 推荐表缓存（用模块级 dict 避免 global 作用域问题）
_recommend_table_cache: dict[str, tuple[float, str]] = {"data": None}
_recommend_cache_ttl = _FUND_TABLE_CACHE_TTL
_FUND_LIST_PATH = os.path.join(_PROJECT_ROOT, "data", "fund_list.json")


def _refresh_recommend_days(_saved: list[dict]) -> None:
    """刷新市场优选表涨跌为当日实时估算（推荐结果文件是静态快照）。
    交易时段(9:00-15:00): 用 _parse_real_time(净值缓存/持仓估算)。
    收盘后净值未发布: 直接用持仓估算(今日最终行情)，不查 LSJZ(避免无效请求占满网络)，
    前端标"估算"而非"昨日"；净值已发布则切回净值快照(lsjz)，不再估算。
    非交易日/盘前保持快照。"""
    try:
        from fund_utils import is_trading_day, _probe_latest_nav_date, record_estimate
        from fund_watch import _parse_real_time, _estimate_from_holdings
        _now = datetime.datetime.now()
        if not is_trading_day(_now.date()) or _now.hour < 9:
            return  # 非交易日/盘前：保持快照(最近净值/昨日)
        _show_n = int(CFG.get("recommend", {}).get("show_top", 20))
        _top = list(_saved)[:_show_n]
        _is_intraday = _now.hour < 15
        _nav_ready = False
        if not _is_intraday:
            # 收盘后：探测今日净值是否已普遍发布（发布则切净值快照，未发布则估算）
            try:
                _today = datetime.date.today().isoformat()
                for _r in _top[:3]:
                    if _r.get("code"):
                        _ld = _probe_latest_nav_date(_r["code"])
                        if _ld and _ld >= _today:
                            _nav_ready = True
                            break
            except Exception:
                _nav_ready = True  # 探测失败按已发布处理，避免持续无效探测

        def _refresh_one(r: dict) -> None:
            try:
                _code = r.get("code", "")
                if _is_intraday or _nav_ready:
                    # 盘中 / 净值已发布：_parse_real_time(lsjz缓存优先，其次估算/净值)
                    _td, _td_src = _parse_real_time(_code)
                else:
                    # 收盘后净值未发布：直接用持仓估算（不查 LSJZ），记录估算供结算对比
                    _est = _estimate_from_holdings(_code)
                    if _est is not None:
                        record_estimate(_code, _est)
                        _td, _td_src = _est, "holdings"
                    else:
                        _td, _td_src = None, ""
                if _td is not None:
                    r["day"] = f"{_td:+.2f}%"
                    r["td"] = _td
                    r["_td_src"] = _td_src or r.get("_td_src", "")
                    # 用最新涨跌重算分数: 评分含"当日涨跌"维度, 若沿用推荐时的旧涨跌(昨日)
                    # 分数/排名会失真。今日净值已出用净值, 未出用今日估算, 均通过 td 反映。
                    try:
                        from fund_scoring import calc_score_detail
                        _sc, _det, _skip = calc_score_detail(r)
                        r["score"] = _sc
                        r["score_detail"] = _det  # 市场优选TOP弹窗
                        r["_score_detail"] = _det  # 自选表弹窗
                        r["_skipped_weight"] = _skip
                    except Exception:
                        pass
            except Exception:
                pass

        with concurrent.futures.ThreadPoolExecutor(
                max_workers=get_config("network", "max_workers", "server_recommend_table", default=20)) as _ex:
            list(_ex.map(_refresh_one, _top))
        # 按最新分数重排 TOP N，使排名反映今日涨跌
        try:
            _saved[:_show_n] = sorted(_saved[:_show_n], key=lambda x: x.get("score", 0), reverse=True)
        except Exception:
            pass
    except Exception:
        pass


def _recommend_mode_info() -> dict:
    """判断本次推荐将运行的模式，返回 {mode, mode_text, est_text} 供前端提示预计时长"""
    try:
        from fund_recommend import _filter_hash, _score_hash
        _rec_file = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
        if not os.path.exists(_rec_file):
            return {"mode": "full", "mode_text": "全量分析", "est_text": "预计 5-8 分钟"}
        with open(_rec_file, encoding="utf-8") as f:
            _old = json.load(f)
        _saved_date = _old.get("date")
        _today = datetime.date.today().isoformat()
        _fl_same = _old.get("filter_hash") == _filter_hash()
        _sc_same = _old.get("score_hash") == _score_hash()
        if _saved_date != _today:
            return {"mode": "full", "mode_text": "全量分析（跨日净值更新）", "est_text": "预计 5-8 分钟"}
        if _fl_same and _sc_same:
            return {"mode": "refresh", "mode_text": "仅更新今日行情", "est_text": "预计 1-2 分钟"}
        if _fl_same:
            return {"mode": "rescore", "mode_text": "按新权重重新评分", "est_text": "预计 1-2 分钟"}
        if _sc_same:
            return {"mode": "refilter", "mode_text": "仅筛选变化，复用已评分结果", "est_text": "预计 1-3 分钟"}
        return {"mode": "full", "mode_text": "全量分析", "est_text": "预计 5-8 分钟"}
    except Exception:
        return {"mode": "unknown", "mode_text": "运行分析", "est_text": "请稍候"}
_CONFIG_PATH = os.path.join(_PROJECT_ROOT, "data", "config.json")
_PORT = get_config("server", "port", default=8080)


def _fetch_fund_name(code: str) -> str:
    """获取基金名称：优先全市场索引（缓存+失败自动重试），fundgz 仅兜底"""
    try:
        name = _get_fund_name(code)
        if name:
            return name
    except Exception:
        pass
    # 兜底：fundgz 实时估值接口（已不稳定，仅作最后尝试）
    import urllib.request, re, json as _json
    try:
        url = f"https://fundgz.1234567.com.cn/js/{code}.js"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=get_timeout("fetch_fund_name", 10)) as r:
            text = r.read().decode("utf-8")
        m = re.search(r"jsonpgz\((.+)\)", text)
        if m:
            data = _json.loads(m.group(1))
            return data.get("name", "")
    except Exception:
        pass
    return ""


# 全市场基金代码/名称索引（按需加载）
_FUND_INDEX: list[dict] | None = None


def _load_fund_index() -> list[dict]:
    """加载天天基金全市场基金索引（代码+名称），按需一次性加载"""
    global _FUND_INDEX
    if _FUND_INDEX is not None:
        return _FUND_INDEX
    try:
        url = api_url("fund_search_index")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=get_timeout("load_fund_index", 15)) as r:
            data = r.read().decode("utf-8")
        # 格式: var r = [["000001","HXCZHH","华夏成长混合","混合型-灵活","HUAXIACHENGZHANGHUNHE"], ...]
        m = re.search(r"var r\s*=\s*(\[.*?\]);", data, re.DOTALL)
        if m:
            raw = json.loads(m.group(1))
            _FUND_INDEX = [{"code": item[0], "name": item[2]} for item in raw]
        else:
            _FUND_INDEX = []
    except Exception:
        _FUND_INDEX = []
    return _FUND_INDEX


# 基金净值走势缓存（/api/fund-trend 用，按 code 缓存近一年全量，避免重复请求）
_trend_full_cache: dict[str, tuple[float, list]] = {}
_TREND_FULL_TTL = 600  # 10 分钟


_TREND_REFRESHING: set[str] = set()
_TREND_REFRESH_LOCK = threading.Lock()


def _refresh_trend_async(code: str) -> None:
    """后台补齐单只基金近三年净值到 SQLite，不阻塞走势图打开。"""
    with _TREND_REFRESH_LOCK:
        if code in _TREND_REFRESHING:
            return
        _TREND_REFRESHING.add(code)

    def _worker():
        try:
            from fund_watch import _fetch_nav_from_lsjz
            navs = _fetch_nav_from_lsjz(code, max_pages=38)
            if navs:
                _set_fund_trend_navs(code, navs)
                _trend_full_cache[code] = (time.time(), navs)
        except Exception:
            pass
        finally:
            with _TREND_REFRESH_LOCK:
                _TREND_REFRESHING.discard(code)

    threading.Thread(target=_worker, name=f"fund-trend-{code}", daemon=True).start()


_EXCHANGE_TREND_MEM: dict[str, tuple[float, list]] = {}
_EXCHANGE_TREND_LOCK = threading.Lock()


def _exchange_price_navs(code: str) -> list | None:
    """场内基金走势用交易所日K收盘价（和行情软件一致），SQLite 长期保存。"""
    now = time.time()
    with _EXCHANGE_TREND_LOCK:
        mem = _EXCHANGE_TREND_MEM.get(code)
    if mem and now - mem[0] < _TREND_FULL_TTL:
        return mem[1]
    from fund_stock_data import get_stock_detail, save_stock_detail
    # 必须用前复权数据：ETF 份额拆分（如 159516）会让未复权收盘价一夜腰斩，
    # 图上就会出现 -50% 的假跌。
    entry = get_stock_detail(code, "kline_qfq")
    if entry and entry[1]:
        navs = entry[1]
        with _EXCHANGE_TREND_LOCK:
            _EXCHANGE_TREND_MEM[code] = (now, navs)
        return navs
    try:
        from fund_watch import _exchange_symbol
        from fund_utils import fetch
        sym = _exchange_symbol(code)
        url = (f"https://ifzq.gtimg.cn/appstock/app/fqkline/get?"
               f"param={sym},day,,,1023,qfq")
        raw = fetch(url, timeout=get_timeout("sina_quote", 8))
        data = json.loads(raw)
        rows = ((data.get("data") or {}).get(sym) or {}).get("qfqday") or []
        navs = []
        for row in rows:
            if not row or len(row) < 3 or not row[0] or not row[2]:
                continue
            navs.append({"d": str(row[0])[:10], "v": float(row[2])})
        if navs:
            save_stock_detail(code, "kline_qfq", navs)
            with _EXCHANGE_TREND_LOCK:
                _EXCHANGE_TREND_MEM[code] = (now, navs)
            return navs
    except Exception:
        pass
    return None


def _trend_full(code: str, force: bool = False) -> list:
    """获取基金近三年完整净值序列 [{d,v}]：内存 → 本地 SQLite（过期也先用）→ 后台补齐。"""
    now = time.time()
    _c = _trend_full_cache.get(code)
    if not force and _c and now - _c[0] < _TREND_FULL_TTL:
        return _c[1]
    if not force:
        # 本地库有数据就先秒开；日期不是今天/长度不足时后台补，不阻塞用户
        entry = _get_fund_trend_entry(code)
        if entry and entry.get("navs"):
            disk_navs = [{"d": d, "v": v} for d, v in entry["navs"]]
            _trend_full_cache[code] = (now, disk_navs)
            _today = datetime.date.today().isoformat()
            if entry.get("date") != _today or len(disk_navs) < 750:
                _refresh_trend_async(code)
            return disk_navs
    from fund_watch import _fetch_nav_from_lsjz
    navs = _fetch_nav_from_lsjz(code, max_pages=38)  # 38页×20条≈760条，覆盖近3年
    if navs is None:
        navs = []
    if navs:
        _set_fund_trend_navs(code, navs)
    _trend_full_cache[code] = (now, navs)
    return navs


def _search_funds(q: str, limit: int = 10) -> list[dict]:
    """按代码或名称模糊搜索基金"""
    q = q.strip().lower()
    if not q:
        return []
    index = _load_fund_index()
    if not index:
        return []
    results: list[dict] = []
    for f in index:
        if q == f["code"] or q == f["code"].lstrip("0"):
            # 精确匹配代码排最前
            results.insert(0, f)
            if len(results) > limit:
                results.pop()
        elif q in f["name"].lower() or q in f["code"]:
            results.append(f)
            if len(results) >= limit:
                break
    return results[:limit]


def _load() -> list[dict]:
    if os.path.exists(_FUND_LIST_PATH):
        try:
            with open(_FUND_LIST_PATH, encoding="utf-8") as f:
                return json.load(f)  # type: ignore[no-any-return]
        except (json.JSONDecodeError, OSError):
            pass
    return []


def _save(data: list[dict]) -> None:
    os.makedirs(os.path.dirname(_FUND_LIST_PATH), exist_ok=True)
    with open(_FUND_LIST_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _write_config(cfg: dict) -> None:
    """安全写入 config.json（原子写入：先写临时文件再 rename）"""
    import tempfile
    os.makedirs(os.path.dirname(_CONFIG_PATH), exist_ok=True)
    _tmp = _CONFIG_PATH + ".tmp"
    try:
        with open(_tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(_tmp, _CONFIG_PATH)
    except Exception:
        # 回退：直接写入
        with open(_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)


def _json_response(data, status=200):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return (status, {"Content-Type": "application/json; charset=utf-8"}, body)


# 个股详情缓存（FGL财务指标/日K线/公司概况）存储逻辑在 fund_stock_data 共享模块，
# fund_server 与 fund_recommend 共用（点击持仓读取 + 推荐后顺带预取积累）
from fund_stock_data import (load_stock_cache as _load_f10_disk,
                             save_stock_cache as _save_f10_disk,
                             fgl_needs_refresh as _fgl_needs_refresh,
                             parse_report_date as _parse_fgl_report_date)


def _hidden_run_kw() -> dict:
    """Windows 下隐藏子进程控制台的 kwargs。

    服务用 pythonw(GUI, 无控制台) 运行时，启动 schtasks/tasklist/netstat 等
    console 程序会新建一个控制台窗口（黑框闪现）。加 CREATE_NO_WINDOW 彻底隐藏。
    Linux 无此问题，返回空 dict（POSIX 不支持 creationflags）。
    """
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _check_task_status(taskname: str) -> dict:
    """查询计划任务/定时器状态（支持 Windows schtasks 和 Linux systemd）"""
    # 先尝试 Windows schtasks
    try:
        r = subprocess.run(
            ["schtasks", "/query", "/tn", taskname, "/fo", "LIST", "/v"],
            capture_output=True, text=True, timeout=get_timeout("schtasks", 10),
            **_hidden_run_kw()
        )
        if r.returncode == 0:
            out = r.stdout
            result = {"status": "未知", "next_run": "", "last_run": "", "last_result": "", "ok": None}
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("Status:"):
                    result["status"] = line.split(":", 1)[1].strip()
                elif line.startswith("Next Run Time:"):
                    val = line.split(":", 1)[1].strip()
                    if val and val != "N/A":
                        result["next_run"] = val
                elif line.startswith("Last Run Time:"):
                    val = line.split(":", 1)[1].strip()
                    if val and val != "N/A":
                        result["last_run"] = val
                elif line.startswith("Last Result:"):
                    val = line.split(":", 1)[1].strip()
                    if val and val != "N/A":
                        result["last_result"] = val
            result["ok"] = (result["last_result"] == "0") if result["last_result"] is not None else None
            result["timer_enabled"] = result["status"] in ("Ready", "Running")
            return result
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    # Windows schtasks 不可用，降级尝试 Linux systemd
    try:
        tid = taskname.lower().replace(" ", "-")
        enabled = subprocess.run(
            ["systemctl", "is-enabled", f"{tid}.timer"],
            capture_output=True, text=True, timeout=5, **_hidden_run_kw()
        ).stdout.strip()
        active = subprocess.run(
            ["systemctl", "is-active", f"{tid}.timer"],
            capture_output=True, text=True, timeout=5, **_hidden_run_kw()
        ).stdout.strip()
        result = {
            "status": active,
            "next_run": "",
            "last_run": "",
            "last_result": "",
            "ok": None,
            "timer_enabled": enabled == "enabled",
        }
        # 获取下次触发时间
        r = subprocess.run(
            ["systemctl", "show", f"{tid}.timer", "--property=NextElapseUSecRealtime"],
            capture_output=True, text=True, timeout=5, **_hidden_run_kw()
        )
        if r.returncode == 0:
            val = r.stdout.strip().split("=", 1)[-1]
            if val and val != "(null)":
                result["next_run"] = val
        return result
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return {"status": "未找到", "timer_enabled": False}


TASK_DEFS = [
    {"id": "fund_monitor", "taskname": "基金盘中监控", "icon": "🔔", "label": "盘中监控",
     "desc": "交易日 9:30–15:00 每 10 分钟轮询 | 基金实时估算涨跌幅 · 基金前 5 大重仓个股实时涨跌 | 双重警报：单次急涨急跌 + 当日累计涨跌（红/黄双阈值）| 节假日自动检测 · 进程崩溃恢复",
     "time": "交易日 9:25 启动"},
]


def _recalc_cached_scores() -> None:
    """用当前评分权重重新计算缓存结果中的评分，不重新拉取数据。"""
    rec_path = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
    if not os.path.exists(rec_path):
        return
    try:
        with open(rec_path, encoding="utf-8") as _f:
            data = json.load(_f)
        results = data.get("results", [])
        if not results:
            return
        from fund_scoring import calc_score_detail
        from fund_recommend import _config_hash, _score_hash
        score_keys = [
            "y1", "m3", "m1", "f5", "sy6", "sy2", "sy3",
            "annual_return", "sharpe", "sortino",
            "profit_ratio", "win_rate", "recovery", "calmar",
            "max_dd", "volatility", "max_loss_days",
            "sc", "rate", "inst", "td",
        ]
        for r in results:
            # 直接传完整数据，使窗口维度键（如 max_dd_1y）能被取到
            score, details, skipped = calc_score_detail(r)
            r["score"] = score
            r["_score_detail"] = details
            r["_skipped_weight"] = skipped
        results.sort(key=lambda x: x.get("score", 0), reverse=True)
        data["results"] = results
        data["config_hash"] = _config_hash()
        data["score_hash"] = _score_hash()
        tmp = rec_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as _f:
            json.dump(data, _f, indent=2, ensure_ascii=False)
        os.replace(tmp, rec_path)
        log.info("已用新权重重新评分 %d 只基金", len(results))
    except Exception as e:
        log.error("重新评分失败", exc_info=True)


# ── 维度窗口指标后台补算（改窗口保存后，只补受影响维度的新窗口值，无需重跑推荐）──
_BACKFILL_LOCK = threading.Lock()


def _backfill_window_metrics() -> None:
    """为推荐缓存补齐缺失的多窗口指标（仅当前启用的非 all 窗口维度）。
    优先用已缓存的净值秒算，无缓存则 get_scoring_data 拉取；完成后重算评分并清表格缓存。"""
    if not _BACKFILL_LOCK.acquire(blocking=False):
        return  # 已有补算在跑
    try:
        rec_path = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
        if not os.path.exists(rec_path):
            return
        with open(rec_path, encoding="utf-8") as _f:
            data = json.load(_f)
        results = data.get("results", [])
        if not results:
            return
        from fund_scoring import _WINDOW_KEYS, _WINDOW_CHOICES, _DIM_DATA_KEYS
        # 当前启用的非 all 窗口维度数据键（如 max_dd_1y）
        need_keys = {dk for dk in _DIM_DATA_KEYS.values() if dk.endswith(("_1y", "_2y", "_3y"))}
        if not need_keys:
            return
        missing = [r for r in results if r.get("code") and any(r.get(k) is None for k in need_keys)]
        if not missing:
            return
        write_heartbeat("fund-backfill", total=len(missing), progress=0,
                        phase="补算窗口", detail=f"补齐 {len(missing)} 只基金多窗口指标")
        log.info("补齐 %d 只基金: %s", len(missing), sorted(need_keys))
        from fund_utils import _load_fund_trend_cache
        from fund_metrics import _calc_nav_metrics
        trend_cache = _load_fund_trend_cache()
        _wds = list(_WINDOW_KEYS)
        _lbs = ("1y", "2y", "3y")

        def _one(code: str) -> dict | None:
            entry = trend_cache.get(code)
            if entry and entry.get("navs") and len(entry["navs"]) >= 30:
                navs = [{"d": d, "v": v} for d, v in entry["navs"]]
                return {f"{k}_{lb}": _calc_nav_metrics(navs, lookback=_WINDOW_CHOICES[lb]).get(k)
                        for k in _wds for lb in _lbs}
            try:
                from fund_watch import get_scoring_data
                dd = get_scoring_data(code)
                return {f"{k}_{lb}": dd.get(f"{k}_{lb}") for k in _wds for lb in _lbs}
            except Exception:
                return None

        rmap = {r.get("code"): r for r in missing}
        done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=get_config("network", "max_workers", "backfill_window", default=10)) as ex:
            futs = {ex.submit(_one, c): c for c in rmap}
            for fut in concurrent.futures.as_completed(futs):
                c = futs[fut]
                vals = fut.result()
                if vals:
                    r = rmap[c]
                    for k, v in vals.items():
                        if v is not None:
                            r[k] = v
                done += 1
                update_heartbeat("fund-backfill", progress=done, total=len(missing),
                                 detail=f"{done}/{len(missing)}", phase="补算窗口")
        # 重算评分并保存
        from fund_scoring import calc_score_detail
        for r in results:
            score, details, skipped = calc_score_detail(r)
            r["score"] = score
            r["_score_detail"] = details
            r["_skipped_weight"] = skipped
        results.sort(key=lambda x: x.get("score", 0), reverse=True)
        tmp = rec_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as _f:
            json.dump(data, _f, indent=2, ensure_ascii=False)
        os.replace(tmp, rec_path)
        # 清表格缓存，让前端刷新拿到新窗口评分
        global _fund_table_cache
        _fund_table_cache = None
        _recommend_table_cache["data"] = None
        clear_heartbeat("fund-backfill")
        log.info("多窗口指标已补齐 %d 只基金", done)
    except Exception as e:
        log.error("多窗口指标回填失败", exc_info=True)
        clear_heartbeat("fund-backfill")
    finally:
        _BACKFILL_LOCK.release()


class Handler(http.server.BaseHTTPRequestHandler):

    # 静默常规轮询请求和耗时批量API，减少终端刷屏
    _quiet_paths = {"/api/heartbeat", "/api/tasks", "/api/fund-table", "/api/recommend-table", "/api/est-error"}

    def log_request(self, code: int | str = ..., size: int | str = ...) -> None:
        """访问日志：只记录慢请求（>1s）或异常状态码（非200），避免高频轮询刷屏。
        静默路径（heartbeat 等高频轮询）同样记录慢/错误——慢请求正是排查重点。"""
        _p = self.path.split("?")[0] if hasattr(self, "path") else ""
        _dur = getattr(self, "_req_start", None)
        _dur_s = (time.time() - _dur) if _dur else 0.0
        _code = int(code) if code not in (..., None) else 200
        _slow = _dur_s > 1.0
        _err = _code >= 400
        if _p in self._quiet_paths:
            # 静默路径：只记录错误或慢请求（heartbeat 等通常 <1s 不会刷屏）
            if _slow:
                log.info("HTTP 慢请求 %s %s -> %d (%.2fs)", self.command, _p, _code, _dur_s)
            elif _err:
                log.warning("HTTP %s %s -> %d (%.2fs)", self.command, _p, _code, _dur_s)
            return
        if _slow or _err:
            log.info("HTTP %s %s -> %d (%.2fs)", self.command, _p, _code, _dur_s)

    def _send(self, status: int, headers: dict, body: bytes):
        self.send_response(status)
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        self._req_start = time.time()
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/list":
            try:
                funds = _load()
                # 补全缺失的基金名称（如历史遗留只存代码的项），避免列表只显示代码
                changed = False
                for f in funds:
                    if not f.get("name") and f.get("code"):
                        nm = _fetch_fund_name(f["code"])
                        if nm:
                            f["name"] = nm
                            changed = True
                if changed:
                    _save(funds)
                self._send(*_json_response({"ok": True, "funds": funds}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/check-trade-time":
            """轻量接口：判断当前是否为交易时间（无外部请求，不耗流量）"""
            try:
                from fund_utils import is_trading_day
                import datetime
                now = datetime.datetime.now()
                today = now.date()
                is_trading_day_bool = is_trading_day(today)
                h, m = now.hour, now.minute
                in_time = (h > 9 or (h == 9 and m >= 30)) and h < 15
                is_trading = is_trading_day_bool and in_time
                # 下次刷新参考时间（秒）
                next_in = 0
                if not is_trading_day_bool:
                    next_in = 86400  # 明天再说
                elif not in_time:
                    if h < 9 or (h == 9 and m < 30):
                        # 盘前，距离开盘
                        next_in = (9 * 3600 + 30 * 60) - (h * 3600 + m * 60)
                    else:
                        # 盘后，距离明天开盘 15小时+（简化）
                        next_in = (24 * 3600 - h * 3600 - m * 60) + 9 * 3600 + 30 * 60
                self._send(*_json_response({"ok": True, "is_trading": is_trading, "next_check_seconds": next_in}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/market-indices":
            """大盘指数实时行情（新浪）—— 独立模块处理"""
            try:
                from fund_api_market import api_market_indices
                self._send(*_json_response(api_market_indices()))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/market-trends":
            """大盘指数当日5分钟K线数据（用于画分时折线图）—— 独立模块处理"""
            try:
                from fund_api_market import api_market_trends
                self._send(*_json_response(api_market_trends()))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/market-kline":
            """大盘指数日K线（支持 1月/3月/6月/1年/2年/3年切换，含成交量）"""
            try:
                from fund_api_market import api_market_kline
                _period = params.get("period", ["30d"])[0]
                self._send(*_json_response(api_market_kline(_period)))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/stock-assess":
            """个股综合评估：技术面状态 + 消息面 + 历史同态"""
            try:
                _code = params.get("code", [""])[0]
                if not re.fullmatch(r"\d{6}", _code):
                    self._send(*_json_response({"ok": False, "error": "代码格式错误"}, 400))
                    return
                _mkt = "sz" if _code.startswith(("0", "3")) else "sh"
                _kline_url = (f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                              f"CN_MarketData.getKLineData?symbol={_mkt}{_code}&scale=240&ma=no&datalen=400")
                from fund_utils import fetch as _f, get_timeout as _gt
                raw = _f(_kline_url, timeout=_gt("sina_quote", 15))
                kl = [{"d": p.get("day", "")[:10], "o": float(p.get("open") or 0),
                       "h": float(p.get("high") or 0), "l": float(p.get("low") or 0),
                       "c": float(p.get("close") or 0), "v": float(p.get("volume") or 0)}
                      for p in json.loads(raw)]
                if len(kl) < 60:
                    self._send(*_json_response({"ok": False, "error": "K线数据不足"}, 404))
                    return
                from stock_assess import assess_stock
                result = assess_stock(_code, kl)
                if result is None:
                    self._send(*_json_response({"ok": False, "error": "数据不足"}, 404))
                    return
                result["ok"] = True
                result["code"] = _code
                self._send(*_json_response(result))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/search":
            try:
                q = params.get("q", [""])[0]
                results = _search_funds(q)
                self._send(*_json_response({"ok": True, "results": results}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/tasks":
            try:
                tasks = []
                for t in TASK_DEFS:
                    info = _check_task_status(t["taskname"])
                    running = is_heartbeat_alive(t["id"], 1800)
                    tasks.append({**t, **info, "running": running})
                self._send(*_json_response({"ok": True, "tasks": tasks}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/heartbeat":
            try:
                hb = read_all_heartbeats()
                alive = {k: is_heartbeat_alive(k, 1800) for k in hb}
                # 残留心跳防护: fund_recommend 若没有实际运行的推荐进程(本server未跟踪)且
                # 心跳>300s未更新, 判为残留(进程已退出/外部写入)并清除——否则前端会一直
                # 显示"推荐中/卡住"(如推荐进程被强杀/诊断脚本直接写心跳后退出)。
                # 正在运行的推荐(含孤儿)会高频更新心跳, 不会误清。
                if "fund_recommend" in hb:
                    _rec_running = bool(_recommend_state.get("proc") and _recommend_state["proc"].poll() is None)
                    if not _rec_running and heartbeat_age("fund_recommend") > 300:
                        log.warning("清理残留推荐心跳(无运行进程且>300s未更新)")
                        clear_heartbeat("fund_recommend")
                        hb.pop("fund_recommend", None)
                        alive.pop("fund_recommend", None)
                brief_path = os.path.join(_PROJECT_ROOT, ".briefing_fund.html")
                brief_mtime = os.path.getmtime(brief_path) if os.path.exists(brief_path) else 0
                self._send(*_json_response({"ok": True, "heartbeats": hb, "alive": alive, "briefing_mtime": brief_mtime}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/dims":
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as _fdims:
                    scoring = json.load(_fdims).get("scoring", {})
                    dims = scoring.get("dims", [])
                # 归一化权重，让页面展示实际生效的值
                total = sum(d.get("weight", 0) for d in dims)
                if total > 0 and abs(total - 1.0) > 0.001:
                    for d in dims:
                        d["weight"] = round(d["weight"] / total, 4)
                self._send(*_json_response({
                    "ok": True,
                    "dims": dims,
                    "curve_mode": scoring.get("curve_mode", "absolute"),
                }))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/dims-presets":
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    cfg = json.load(f)
                presets = cfg.get("scoring_presets", {})
                if not presets:
                    _init_builtin_presets(cfg)
                    presets = cfg["scoring_presets"]
                current = cfg.get("scoring", {}).get("current_preset", "系统默认")
                self._send(*_json_response({"ok": True, "presets": presets, "current": current}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/holdings-dims":
            """获取持仓股票评分维度配置"""
            try:
                dims = _load_hld_dims()
                self._send(*_json_response({"ok": True, "dims": dims}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/holdings-col-order":
            """获取持仓表格列顺序"""
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as _f:
                    _cfg = json.load(_f)
                order = _cfg.get("holdings_col_order", [])
                self._send(*_json_response({"ok": True, "order": order}))
            except Exception:
                self._send(*_json_response({"ok": True, "order": []}))
            return

        if parsed.path == "/api/prefs":
            """获取用户偏好设置"""
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as _f:
                    _cfg = json.load(_f)
                prefs = _cfg.get("user_prefs", {})
                self._send(*_json_response({"ok": True, "prefs": prefs}))
            except Exception:
                self._send(*_json_response({"ok": True, "prefs": {}}))
            return

        if parsed.path == "/api/recommend-config":
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as _frc:
                    cfg = json.load(_frc)
                rc = cfg.get("recommend", {})
                self._send(*_json_response({
                    "ok": True,
                    "config": {
                        "top_n": rc.get("top_n", 200),
                        "filter_conditions": rc.get("filter_conditions", []),
                        "show_top": rc.get("show_top", 20),
                        "skip_missing_perf": rc.get("skip_missing_perf", False),
                        "skip_limited": rc.get("skip_limited", False),
                        "rank_sort": rc.get("rank_sort", "1n"),
                    }
                }))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/holdings":
            try:
                q = urllib.parse.parse_qs(parsed.query)
                code = q.get("code", [""])[0]
                if not code:
                    self._send(*_json_response({"ok": False, "error": "缺少code参数"}, 400))
                    return
                # 基金级持仓详情缓存（60s）：重复点击秒开，不再重复解析/拉取
                _hdc = globals().setdefault("_holdings_detail_cache", {})
                _hd_entry = _hdc.get(code)
                if _hd_entry and time.time() - _hd_entry[0] < 60:
                    self._send(*_json_response({"ok": True, "code": code, "holdings": _hd_entry[1], "report": _hd_entry[2]}))
                    return
                from fund_watch import _parse_holdings, _parse_holdings_meta
                from fund_utils import fetch, _retry_fetch
                holds = _parse_holdings(code) or []
                # 去重：同一股票代码只保留第一次出现
                _seen = set()
                _deduped = []
                for h in holds:
                    c = h.get("c", "")
                    if c and c not in _seen:
                        _seen.add(c)
                        _deduped.append(h)
                holds = _deduped
                hld_meta = _parse_holdings_meta(code) if holds else {}
                # 用腾讯财经接口批量获取实时涨跌（速度快，不需要Referer）
                if holds:
                    codes_str = ",".join(
                        (h.get("m", "sz") + h["c"])
                        for h in holds
                    )
                    # Tencent 实时行情：60秒缓存（盘中股价实时，PE/PB/市值变化慢）
                    _tencent_cache = globals().setdefault("_tencent_realtime_cache", {})
                    _tencent_key = f"realtime_{codes_str}"
                    _tencent_now = time.time()
                    _tencent_cached = _tencent_cache.get(_tencent_key)
                    if _tencent_cached and _tencent_now - _tencent_cached[0] < 60:
                        raw = _tencent_cached[1]
                    else:
                        # Tencent 返回 GBK 编码，_retry_fetch 用 UTF-8 会导致中文乱码
                        # 但数字和 ~ 分隔符不受影响。直接使用 urllib 用 GBK 解码
                        import urllib.request as _tencent_ur
                        _tencent_url = api_url("tencent_realtime", code=codes_str)
                        _tencent_req = _tencent_ur.Request(_tencent_url, headers={"User-Agent": "Mozilla/5.0"})
                        try:
                            with _tencent_ur.urlopen(_tencent_req, timeout=15) as _tencent_r:
                                raw = _tencent_r.read().decode("gbk", errors="ignore")
                        except Exception:
                            raw = ""
                        _tencent_cache[_tencent_key] = (_tencent_now, raw)
                    def _sf(v):
                        """safe float conversion"""
                        try: return float(v) if v else None
                        except: return None
                    try:
                        for line in raw.strip().split(";"):
                            if not line:
                                continue
                            parts = line.split("~")
                            if len(parts) > 32:
                                code_from_resp = parts[2] if len(parts) > 2 else ""
                                price = _sf(parts[3]) or 0
                                prev_close = _sf(parts[4]) or 0
                                chg = round((price - prev_close) / prev_close * 100, 2) if prev_close else None
                                pe = _sf(parts[39]) if len(parts) > 39 else None
                                ret_1w = _sf(parts[63]) if len(parts) > 63 else None
                                mkt_cap = _sf(parts[45]) if len(parts) > 45 else None
                                pb = _sf(parts[46]) if len(parts) > 46 else None
                                turnover = _sf(parts[38]) if len(parts) > 38 else None
                                vol_ratio = _sf(parts[49]) if len(parts) > 49 else None
                                float_mkt_cap = _sf(parts[44]) if len(parts) > 44 else None
                                open_price = _sf(parts[5]) if len(parts) > 5 else None
                                amplitude = _sf(parts[43]) if len(parts) > 43 else None
                                turnover_amount = _sf(parts[37]) if len(parts) > 37 else None
                                volume = _sf(parts[6]) if len(parts) > 6 else None
                                limit_up = _sf(parts[47]) if len(parts) > 47 else None
                                limit_down = _sf(parts[48]) if len(parts) > 48 else None
                                for h in holds:
                                    if h["c"] == code_from_resp:
                                        h["chg"] = chg
                                        h["pe"] = pe
                                        h["ret_1w"] = ret_1w
                                        h["price"] = price
                                        h["mkt_cap"] = mkt_cap
                                        h["pb"] = pb
                                        h["turnover"] = turnover
                                        h["vol_ratio"] = vol_ratio
                                        h["float_mkt_cap"] = float_mkt_cap
                                        h["open"] = open_price
                                        h["amplitude"] = amplitude
                                        h["turnover_amount"] = turnover_amount
                                        h["volume"] = volume
                                        h["limit_up"] = limit_up
                                        h["limit_down"] = limit_down
                                        # 52周最高/最低
                                        wk_high = _sf(parts[67]) if len(parts) > 67 else None
                                        wk_low = _sf(parts[68]) if len(parts) > 68 else None
                                        h["wk_high"] = wk_high
                                        h["wk_low"] = wk_low
                                        if wk_high is not None and wk_low is not None and wk_high > wk_low and price:
                                            h["wk_position"] = round((price - wk_low) / (wk_high - wk_low) * 100, 1)
                                        break
                    except Exception:
                        # 个别字段解析失败不中断整个流程
                        pass
                    # 从新浪F10财务指标页获取股息率和市销率数据
                    import urllib.request as _f10_ur, re as _f10_re
                    _f10_cache = globals().setdefault("_f10_cache", {})
                    # 首次：把磁盘缓存(FGL/K线/公司概况)载入进程内，服务重启后不重复抓
                    if not globals().get("_f10_disk_loaded"):
                        _f10_cache.update(_load_f10_disk())
                        globals()["_f10_disk_loaded"] = True
                    _f10_now = time.time()

                    # ── 并行抓取：FGL 财务指标 ──
                    _fgl_codes = [h.get("c","") for h in holds if h.get("c") and h.get("mkt_cap")]
                    _fgl_urls = {}
                    for sc in _fgl_codes:
                        ck = f"fgl_{sc}"
                        # 财务指标按缓存里的「报告日期」判断是否过期；报告期已过但上游
                        # 还没更新时每天最多重试一次，避免把 Q1 数据一直当成最新
                        _fe = _f10_cache.get(ck)
                        if _fe and _fe[1] and not _fgl_needs_refresh(_fe[1], _fe[0], _f10_now):
                            continue
                        _fgl_urls[sc] = f"https://vip.stock.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine/stockid/{sc}/displaytype/4.phtml"
                    if _fgl_urls:

                        def _fetch_fgl(sc):
                            try:
                                req = _f10_ur.Request(_fgl_urls[sc], headers={"User-Agent": "Mozilla/5.0"})
                                with _f10_ur.urlopen(req, timeout=6) as r:
                                    return sc, r.read().decode("gbk", errors="ignore")
                            except Exception:
                                return sc, None
                        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
                            for sc, html in ex.map(_fetch_fgl, _fgl_urls):
                                if html:
                                    _f10_cache[f"fgl_{sc}"] = (_f10_now, html)
                    # 串行解析（已全部缓存，无网络开销）
                    for h in holds:
                        stock_code = h.get("c", "")
                        if not stock_code or not h.get("mkt_cap"):
                            continue
                        cache_key = f"fgl_{stock_code}"
                        cached = _f10_cache.get(cache_key)
                        if not cached:
                            continue
                        fgl_html = cached[1]
                        # 从原始HTML提取财报报告日期（"报告日期"行第一列日期）
                        h["fgl_date"] = _parse_fgl_report_date(fgl_html)
                        # 解析财务指标
                        fgl_rows = _f10_re.findall(
                            r'<tr[^>]*>'
                            r'<td[^>]*>(.*?)</td>'
                            r'\s*<td[^>]*>([^<]*)</td>'
                            r'\s*<td[^>]*>([^<]*)</td>',
                            fgl_html, _f10_re.DOTALL
                        )
                        fin_data = {}
                        for name_raw, v_latest, _ in fgl_rows:
                            name_clean = _f10_re.sub(r'<[^>]+>', '', name_raw).strip()
                            try:
                                fin_data[name_clean] = float(v_latest.strip()) if v_latest.strip() not in ["", "--"] else None
                            except ValueError:
                                pass
                        # 模糊匹配：字段名可能带前缀（如"成长能力主营业务收入增长率(%)"）
                        def _fget(*keys):
                            for k in keys:
                                for fk, fv in fin_data.items():
                                    if k in fk and fv is not None:
                                        return fv
                            return None
                        # 股息率 = 股息发放率 × 每股收益 ÷ 股价
                        div_payout = _fget("股息发放率")
                        eps_val = _fget("摊薄每股收益", "每股收益_调整后", "加权每股收益")
                        if div_payout is not None and eps_val is not None and h.get("price"):
                            h["dividend_yield"] = round(div_payout * eps_val / h["price"], 4)
                        # 市销率 PS
                        op_profit = _fget("主营业务利润(元)")
                        op_margin = _fget("主营业务利润率")
                        if op_profit is not None and op_margin is not None and op_margin > 0 and h.get("mkt_cap"):
                            estimated_revenue = op_profit / (op_margin / 100)
                            h["ps"] = round(h["mkt_cap"] * 1e8 / estimated_revenue, 2)
                        # 扩展财务指标（模糊匹配）
                        roe = _fget("净资产收益率")
                        if roe is not None:
                            h["roe"] = round(roe, 2)
                        op_margin_rate = _fget("营业利润率")
                        if op_margin_rate is not None:
                            h["op_margin"] = round(op_margin_rate, 2)
                        rev_growth = _fget("主营业务收入增长率", "营业收入增长率")
                        if rev_growth is not None:
                            h["rev_growth"] = round(rev_growth, 2)
                        debt_ratio = _fget("资产负债率")
                        if debt_ratio is not None:
                            h["debt_ratio"] = round(debt_ratio, 2)
                        cf_ps = _fget("每股经营性现金流")
                        if cf_ps is not None:
                            h["cf_ps"] = round(cf_ps, 4)
                        nav_ps = _fget("每股净资产")
                        if nav_ps is not None:
                            h["nav_ps"] = round(nav_ps, 2)
                        gross_margin = _fget("销售毛利率")
                        if gross_margin is not None:
                            h["gross_margin"] = round(gross_margin, 2)
                        quick_ratio = _fget("速动比率")
                        if quick_ratio is not None:
                            h["quick_ratio"] = round(quick_ratio, 2)
                        weighted_roe = _fget("加权净资产收益率")
                        if weighted_roe is not None:
                            h["weighted_roe"] = round(weighted_roe, 2)
                        retained_ps = _fget("每股未分配利润")
                        if retained_ps is not None:
                            h["retained_ps"] = round(retained_ps, 2)
                        total_assets = _fget("总资产(元)", "总资产)(元")
                        if total_assets is not None:
                            h["total_assets"] = round(total_assets / 1e8, 2)  # 转亿
                        net_profit_margin = _fget("销售净利率")
                        if net_profit_margin is not None:
                            h["net_profit_margin"] = round(net_profit_margin, 2)
                        # 净利润增长率（用于正确计算PEG）
                        net_profit_growth = _fget("净利润增长率")
                        if net_profit_growth is not None:
                            h["net_profit_growth"] = round(net_profit_growth, 2)
                            if h.get("pe") and net_profit_growth > 0:
                                h["peg"] = round(h["pe"] / net_profit_growth, 2)
                        main_biz_margin = _fget("主营业务利润率")
                        if main_biz_margin is not None:
                            h["main_biz_margin"] = round(main_biz_margin, 2)
                        current_ratio = _fget("流动比率")
                        if current_ratio is not None:
                            h["current_ratio"] = round(current_ratio, 2)
                        net_asset_growth = _fget("净资产增长率")
                        if net_asset_growth is not None:
                            h["net_asset_growth"] = round(net_asset_growth, 2)
                        capital_reserve_ps = _fget("每股资本公积金")
                        if capital_reserve_ps is not None:
                            h["capital_reserve_ps"] = round(capital_reserve_ps, 4)
                        roa = _fget("总资产利润率")
                        if roa is not None:
                            h["roa"] = round(roa, 2)
                        # ── 新增 FGL 字段 ──
                        # 主营业务成本率(%)：替代销售毛利率（新浪无毛利率数据），越低越好
                        main_biz_cost = _fget("主营业务成本率")
                        if main_biz_cost is not None:
                            h["main_biz_cost_ratio"] = round(main_biz_cost, 2)
                        # 总资产增长率(%)：衡量资产扩张速度
                        total_asset_growth = _fget("总资产增长率")
                        if total_asset_growth is not None:
                            h["total_asset_growth"] = round(total_asset_growth, 2)
                        # 现金比率(%)：最保守的短期偿债指标（现金类资产/流动负债）
                        cash_ratio = _fget("现金比率")
                        if cash_ratio is not None:
                            h["cash_ratio"] = round(cash_ratio, 2)
                        # 成本费用利润率(%)：每元成本费用创造的利润，越高越好
                        cost_profit = _fget("成本费用利润率")
                        if cost_profit is not None:
                            h["cost_profit_margin"] = round(cost_profit, 2)
                        # 经营现金净流量/净利润：利润质量，>1说明利润有真实现金支撑
                        cf_to_profit = _fget("经营现金净流量与净利润的比率")
                        if cf_to_profit is not None:
                            h["cashflow_to_profit"] = round(cf_to_profit, 2)
                    # ── 并行抓取：日K线 ──
                    # 港股用新浪 A 股 K线接口查不到 → 跳过（避免每次失败重抓）
                    _kl_codes = [(h.get("c",""), h.get("m","sz")) for h in holds if h.get("c") and h.get("m") != "hk"]
                    _kl_urls = {}
                    for sc, mk in _kl_codes:
                        ck = f"kline_{sc}"
                        # 日K线长期保存：有数据即命中(不重抓)，最新K线增量补在下方解析循环
                        _kc = _f10_cache.get(ck)
                        if _kc and len(_kc[1] or []) >= 2:
                            continue
                        _kl_urls[(sc, mk)] = f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={mk}{sc}&scale=240&ma=no&datalen=1023"
                    if _kl_urls:

                        def _fetch_kl(item):
                            (sc, mk), url = item
                            try:
                                req = _f10_ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                                with _f10_ur.urlopen(req, timeout=6) as r:
                                    return sc, json.loads(r.read().decode())
                            except Exception:
                                return sc, None
                        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
                            for sc, data in ex.map(_fetch_kl, _kl_urls.items()):
                                if data:
                                    _f10_cache[f"kline_{sc}"] = (_f10_now, data)
                    # ── 并发增量：缓存命中但最后K线日期早于今天的，按缺口动态补齐最新（避免串行逐只拉）──
                    import datetime as _dt_inc
                    _today_str = _dt_inc.date.today().isoformat()

                    def _inc_datalen(kl) -> int:
                        """按缓存最后交易日距今天的天数估算所需根数（工作日+余量），旧缓存一次补全"""
                        if not kl:
                            return 8
                        try:
                            _last = _dt_inc.datetime.strptime(str(kl[-1].get("day", ""))[:10], "%Y-%m-%d").date()
                            _days = (_dt_inc.date.today() - _last).days
                            if _days <= 3:
                                return 8
                            return max(8, min(int(_days * 5 / 7) + 4, 1023))
                        except Exception:
                            return 8

                    _inc_todo: list[tuple[str, str, int]] = []
                    for sc, mk in _kl_codes:
                        _ck = f"kline_{sc}"
                        _kc = _f10_cache.get(_ck)
                        if _kc and len(_kc[1] or []) >= 2:
                            try:
                                if str(_kc[1][-1].get("day", ""))[:10] < _today_str:
                                    _inc_todo.append((sc, mk, _inc_datalen(_kc[1])))
                            except Exception:
                                pass
                    if _inc_todo:
                        def _fetch_inc(item):
                            sc, mk, dl = item
                            try:
                                _u = f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={mk}{sc}&scale=240&ma=no&datalen={dl}"
                                _req = _f10_ur.Request(_u, headers={"User-Agent": "Mozilla/5.0"})
                                with _f10_ur.urlopen(_req, timeout=6) as _r:
                                    return sc, json.loads(_r.read().decode())
                            except Exception:
                                return sc, None
                        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as _ex:
                            for _sc, _new in _ex.map(_fetch_inc, _inc_todo):
                                if not _new:
                                    continue
                                _ck = f"kline_{_sc}"
                                _kc = _f10_cache.get(_ck)
                                if not _kc:
                                    continue
                                _exist = {p["day"] for p in _kc[1]}
                                _merged = list(_kc[1]) + [p for p in _new if p.get("day") and p["day"] not in _exist]
                                if len(_merged) > len(_kc[1]):
                                    _merged.sort(key=lambda p: p["day"])
                                    _f10_cache[_ck] = (_f10_now, _merged)
                    # 串行解析 K 线
                    for h in holds:
                        stock_code = h.get("c", "")
                        market = h.get("m", "sz")
                        if not stock_code or market == "hk":
                            continue
                        cache_key = f"kline_{stock_code}"
                        cached = _f10_cache.get(cache_key)
                        if cached and len(cached[1] or []) >= 2:
                            kline = cached[1]
                        else:
                            try:
                                kl_url = f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={market}{stock_code}&scale=240&ma=no&datalen=1023"
                                kl_req = _f10_ur.Request(kl_url, headers={"User-Agent": "Mozilla/5.0"})
                                with _f10_ur.urlopen(kl_req, timeout=6) as kl_r:
                                    kl_raw = kl_r.read().decode()
                                kline = json.loads(kl_raw)
                                _f10_cache[cache_key] = (_f10_now, kline)
                            except Exception:
                                continue
                        if not kline or len(kline) < 2:
                            continue
                        # 个股状态分类（五态：健康/过热/超跌/震荡/走弱）
                        try:
                            from stock_state import classify_state
                            _klf = [{"o": p["open"], "h": p["high"], "l": p["low"],
                                     "c": p["close"], "v": p.get("volume", 0)} for p in kline]
                            _st = classify_state(_klf)
                            if _st:
                                h["_state"] = _st
                        except Exception:
                            pass
                        closes = [float(p["close"]) for p in kline]
                        latest = closes[-1]
                        # 近1月/3月/6月/1年收益
                        for days, key in [(22, "ret_1m"), (66, "ret_3m"), (126, "ret_6m"), (252, "ret_1y")]:
                            if len(closes) >= days + 1:
                                h[key] = round((latest - closes[-(days + 1)]) / closes[-(days + 1)] * 100, 2)
                        # 最大回撤: 近1年(252天)和近2年(504天)
                        for period_days, key in [(252, "mdd_1y"), (504, "mdd_2y")]:
                            if len(closes) >= period_days:
                                period_closes = closes[-period_days:]
                                peak = period_closes[0]
                                max_dd = 0
                                for c in period_closes:
                                    if c > peak:
                                        peak = c
                                    dd = (peak - c) / peak * 100
                                    if dd > max_dd:
                                        max_dd = dd
                                h[key] = round(max_dd, 2)
                    # ── 并行抓取：公司概况（7天缓存，基本信息几乎不变）──
                    _corp_codes = [h.get("c","") for h in holds if h.get("c")]
                    _corp_urls = {}
                    for sc in _corp_codes:
                        ck = f"corp_{sc}"
                        # 公司概况几乎不变 → 长期保存（365 天级检查）
                        _ce = _f10_cache.get(ck)
                        if _ce and _ce[1] and _f10_now - _ce[0] < 365 * 86400:
                            continue
                        _corp_urls[sc] = f"https://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpInfo/stockid/{sc}.phtml"
                    if _corp_urls:

                        def _fetch_corp(sc):
                            try:
                                req = _f10_ur.Request(_corp_urls[sc], headers={"User-Agent": "Mozilla/5.0"})
                                with _f10_ur.urlopen(req, timeout=6) as r:
                                    return sc, r.read().decode("gbk", errors="ignore")
                            except Exception:
                                return sc, None
                        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
                            for sc, html in ex.map(_fetch_corp, _corp_urls):
                                if html:
                                    _f10_cache[f"corp_{sc}"] = (_f10_now, html)
                    # 串行解析公司概况
                    for h in holds:
                        stock_code = h.get("c", "")
                        if not stock_code:
                            continue
                        cache_key = f"corp_{stock_code}"
                        cached = _f10_cache.get(cache_key)
                        if not cached:
                            continue
                        corp_html = cached[1]
                        # 解析基本面字段（值单元格可能含有a标签等内嵌HTML）
                        corp_pairs = _f10_re.findall(
                            r'<td[^>]*>([^<]*(?:上市日期|机构类型|主营业务|所属行业|成立日期|注册资本)[^<]*)</td>\s*<td[^>]*>(.*?)</td>',
                            corp_html
                        )
                        for label, value_html in corp_pairs:
                            label_c = label.strip().rstrip("：:")
                            # 提取纯文本（去掉内嵌的HTML标签）
                            val_c = _f10_re.sub(r'<[^>]+>', '', value_html).strip()
                            if "上市日期" in label_c:
                                h["listing_date"] = val_c
                            elif "机构类型" in label_c or "所属行业" in label_c:
                                h["industry"] = val_c
                            elif "主营业务" in label_c:
                                h["main_biz"] = val_c[:80]
                            elif "成立日期" in label_c:
                                h["establish_date"] = val_c
                            elif "注册资本" in label_c:
                                h["reg_capital"] = val_c
                # ── 数据质量校验：过滤明显异常值 ──
                for h in holds:
                    for key in ('roe','main_biz_margin','net_profit_margin',
                                'rev_growth','net_profit_growth','net_asset_growth','total_asset_growth',
                                'quick_ratio','current_ratio','cash_ratio','cost_profit_margin',
                                'debt_ratio','main_biz_cost_ratio','roa',
                                'ret_1m','ret_3m','ret_1y','ret_1w',
                                'mdd_1y','mdd_2y','wk_position',
                                'cashflow_to_profit'):
                        v = h.get(key)
                        if v is not None and (v > 10000 or v < -10000):
                            h[key] = None  # 异常值置空
                    # 比率类不能为负（有明确下界的）
                    for key in ('quick_ratio','current_ratio','cash_ratio','debt_ratio'):
                        v = h.get(key)
                        if v is not None and v < 0:
                            h[key] = None
                # ── 持仓股票评分 ──
                hld_dims = _load_hld_dims()
                total_w = sum(d["w"] for d in hld_dims)
                for h in holds:
                    dim_scores = {}
                    for d in hld_dims:
                        val = h.get(d["key"])
                        dim_scores[d["key"]] = _hld_score(val, d["curve"])
                    weighted = sum(dim_scores[d["key"]] * d["w"] for d in hld_dims)
                    avg = weighted / total_w if total_w else 0
                    h["hld_score"] = round(avg, 1)
                    # 各维度明细（用于点击评分查看明细）
                    h["hld_dim_scores"] = [
                        {"k": d["key"], "n": d["name"], "s": round(dim_scores[d["key"]], 1),
                         "v": h.get(d["key"]), "w": d["w"]}
                        for d in hld_dims
                    ]
                # 基金级持仓详情缓存（60s）+ 个股详情合并写盘
                _hdc = globals().setdefault("_holdings_detail_cache", {})
                _hdc[code] = (time.time(), holds, hld_meta)
                _save_f10_disk(_f10_cache)
                self._send(*_json_response({"ok": True, "code": code, "holdings": holds, "report": hld_meta}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/stock-info":
            """查询个股实时行情（腾讯财经接口，GBK解码）"""
            try:
                q = urllib.parse.parse_qs(parsed.query)
                code = q.get("code", [""])[0]
                if not code:
                    self._send(*_json_response({"ok": False, "error": "缺少code参数"}, 400))
                    return
                _req = urllib.request.Request(f"http://qt.gtimg.cn/q={code}",
                                              headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(_req, timeout=get_timeout("default", 10)) as r:
                    raw = r.read()
                text = raw.decode("gbk")
                parts = text.split("~")
                if len(parts) < 46:
                    self._send(*_json_response({"ok": False, "error": "未找到股票信息"}, 404))
                    return
                def _n(idx):
                    try:
                        return float(parts[idx])
                    except (ValueError, IndexError):
                        return None
                def _s(idx):
                    try:
                        return parts[idx].strip()
                    except IndexError:
                        return ""
                data = {
                    "name": _s(1), "code": _s(2),
                    "price": _n(3), "prev_close": _n(4),
                    "open": _n(5),
                    "high": _n(33), "low": _n(34),
                    "volume": _s(6), "amount": _s(37),
                    "change_pct": _n(32), "change_amt": _n(31),
                    "turnover_rate": _n(38), "amplitude": _n(43),
                    "pe": _n(39),
                    "market_cap": _s(45), "float_market_cap": _s(44),
                    "high_52w": _s(47), "low_52w": _s(48),
                    "chg_60d": _n(52),
                    "buy_volume": _s(8), "sell_volume": _s(7),
                }
                self._send(*_json_response({"ok": True, "data": data}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/stock-profile":
            """查询个股公司概况+财务指标+股东结构（新浪F10，24h缓存）"""
            try:
                q = urllib.parse.parse_qs(parsed.query)
                code = q.get("code", [""])[0]
                if not code or not re.fullmatch(r"\d{6}", code):
                    self._send(*_json_response({"ok": False, "error": "缺少有效code参数(6位数字)"}, 400))
                    return
                now = time.time()
                _profile_cache: dict = globals().setdefault("_profile_cache", {})
                if code in _profile_cache and now - _profile_cache[code][0] < 86400:
                    self._send(*_json_response({"ok": True, "data": _profile_cache[code][1]}))
                    return
                import urllib.request as _ur

                def _fetch_f10(path: str) -> str:
                    url = f"https://vip.stock.finance.sina.com.cn/corp/go.php/{path}"
                    r = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with _ur.urlopen(r, timeout=get_timeout("default", 10)) as _resp:
                        return _resp.read().decode("gbk", errors="ignore")

                result: dict = {}

                # 1. 公司概况
                html = _fetch_f10(f"vCI_CorpInfo/stockid/{code}.phtml")
                for pat, key in [
                    (r'公司名称[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "company_name"),
                    (r'主营业务[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "main_business"),
                    (r'上市日期[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "listing_date"),
                    (r'成立日期[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "establish_date"),
                    (r'发行价格[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "issue_price"),
                    (r'注册资本[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "registered_capital"),
                    (r'组织形式[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "organization_form"),
                    (r'公司网址[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "website"),
                    (r'上市市场[：:]\s*</td>\s*<td[^>]*>(.*?)</td>', "listing_market"),
                ]:
                    m = re.search(pat, html)
                    if m:
                        val = re.sub(r'<[^>]+>', '', m.group(1)).strip()
                        if val:
                            result[key] = val

                # 2. 财务指标（最新一期）
                html = _fetch_f10(f"vFD_FinancialGuideLine/stockid/{code}/displaytype/4.phtml")
                fin_rows = re.findall(
                    r'<tr[^>]*>'
                    r'<td[^>]*>(.*?)</td>'  # 指标名（含可能的<a>标签）
                    r'\s*<td[^>]*>([^<]*)</td>'  # 最新一期值
                    r'\s*<td[^>]*>([^<]*)</td>',  # 上一期值
                    html, re.DOTALL
                )
                fin_map_exact = {
                    "摊薄每股收益(元)": "eps",
                    "每股净资产_调整前(元)": "bps",
                    "净资产收益率(%)": "roe",
                    "主营业务利润率(%)": "profit_margin",
                    "销售净利率(%)": "net_margin",
                    "净利润增长率(%)": "net_profit_growth",
                    "主营业务收入增长率(%)": "revenue_growth",
                    "资产负债率(%)": "debt_ratio",
                    "流动比率": "current_ratio",
                    "速动比率": "quick_ratio",
                }
                finances = {}
                for name_cn_raw, val_latest, _ in fin_rows:
                    name_clean = re.sub(r'<[^>]+>', '', name_cn_raw).strip()
                    key = fin_map_exact.get(name_clean)
                    if not key:
                        # 模糊匹配
                        if "摊薄" in name_clean and "每股收益" in name_clean:
                            key = "eps"
                        elif "每股净资产" in name_clean:
                            key = "bps"
                        elif "净资产收益率" in name_clean and "扣除非" not in name_clean:
                            key = "roe"
                        elif "主营业务收入增长率" in name_clean:
                            key = "revenue_growth"
                        elif "主营业务利润率" in name_clean:
                            key = "profit_margin"
                        elif "净利润增长率" in name_clean:
                            key = "net_profit_growth"
                        elif "资产负债率" in name_clean:
                            key = "debt_ratio"
                        elif "流动比率" in name_clean and "速动" not in name_clean:
                            key = "current_ratio"
                        elif "速动比率" in name_clean:
                            key = "quick_ratio"
                    if key and key not in finances:
                        try:
                            finances[key] = round(float(val_latest.strip()), 2)
                        except (ValueError, TypeError):
                            pass
                if finances:
                    result["finances"] = finances

                # 3. 前5大股东
                html = _fetch_f10(f"vCI_StockHolder/stockid/{code}/displaytype/4.phtml")
                holder_rows = re.findall(
                    r'<td[^>]*>\s*<div[^>]*>\s*(\d+)\s*</div>\s*</td>'
                    r'\s*<td[^>]*>\s*<div[^>]*>(.*?)</div>\s*</td>'
                    r'\s*<td[^>]*>\s*<div[^>]*>(.*?)</div>\s*</td>'
                    r'\s*<td[^>]*>\s*<div[^>]*>(.*?)</div>\s*</td>',
                    html, re.DOTALL
                )
                if not holder_rows:
                    # 降级：尝试无<div>结构
                    holder_rows = re.findall(
                        r'<td[^>]*>(\d+)</td>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>',
                        html, re.DOTALL
                    )
                shareholders = []
                for num, name_raw, shares_raw, pct_raw in holder_rows[:5]:
                    name_clean = re.sub(r'<[^>]+>', '', name_raw).strip()
                    shares_clean = re.sub(r'<[^>]+>|&nbsp;', '', shares_raw).strip()
                    pct_str = re.sub(r'<[^>]+>|&nbsp;|[↑↓\s]', '', pct_raw).strip()
                    try:
                        pct_val = round(float(pct_str), 2)
                    except (ValueError, TypeError):
                        pct_val = 0
                    shareholders.append({"name": name_clean, "shares": shares_clean, "pct": pct_val})
                if shareholders:
                    result["shareholders"] = shareholders

                # 4. 基金持股数
                html = _fetch_f10(f"vCI_FundStockHolder/stockid/{code}.phtml")
                fund_count = len(set(re.findall(r'<td[^>]*>([\u4e00-\u9fff]{2,30}?基金)</td>', html)))
                if fund_count:
                    result["fund_count"] = fund_count

                _profile_cache[code] = (now, result)
                self._send(*_json_response({"ok": True, "data": result}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/stock-fin-report":
            """个股财报详细分析（FGL 多期指标 + 实时估值，5 分钟缓存）"""
            try:
                q = urllib.parse.parse_qs(parsed.query)
                code = q.get("code", [""])[0].strip()
                market = q.get("market", [""])[0].strip().lower()
                if not re.fullmatch(r"\d{6}", code):
                    self._send(*_json_response({"ok": False, "error": "缺少有效code参数(6位数字)"}, 400))
                    return
                if code.startswith(("6", "9")):
                    market = "sh"
                elif code.startswith(("0", "3")):
                    market = "sz"
                if market not in ("sh", "sz"):
                    self._send(*_json_response({
                        "ok": False,
                        "error": "该股票为港股/其他市场，暂无 A 股财报数据",
                    }))
                    return

                _rc = globals().setdefault("_fin_report_cache", {})
                _now = time.time()
                _hit = _rc.get(code)
                if _hit and _now - _hit[0] < 300:
                    self._send(*_json_response(_hit[1]))
                    return

                _f10_cache = globals().setdefault("_f10_cache", {})
                if not globals().get("_f10_disk_loaded"):
                    _f10_cache.update(_load_f10_disk())
                    globals()["_f10_disk_loaded"] = True

                _fgl_entry = _f10_cache.get(f"fgl_{code}")
                _need_fgl = (not _fgl_entry or not _fgl_entry[1]
                             or _fgl_needs_refresh(_fgl_entry[1], _fgl_entry[0], _now))
                if _need_fgl:
                    try:
                        import urllib.request as _ur
                        _url = (f"https://vip.stock.finance.sina.com.cn/corp/go.php/"
                                f"vFD_FinancialGuideLine/stockid/{code}/displaytype/4.phtml")
                        _req = _ur.Request(_url, headers={"User-Agent": "Mozilla/5.0"})
                        with _ur.urlopen(_req, timeout=4) as _resp:
                            _html = _resp.read().decode("gbk", errors="ignore")
                        if _html:
                            _f10_cache[f"fgl_{code}"] = (_now, _html)
                            _save_f10_disk(_f10_cache)
                            _fgl_entry = _f10_cache[f"fgl_{code}"]
                    except Exception as _e:
                        log.debug("财报页刷新失败 %s: %s", code, _e)
                if not _fgl_entry or not _fgl_entry[1]:
                    self._send(*_json_response({
                        "ok": False, "code": code,
                        "error": "暂时无法获取该股票的财报数据",
                    }))
                    return

                # 公司概况只读持仓页已预取的缓存：没有就不阻塞财报分析（避免再等 4~6 秒）
                _corp_entry = _f10_cache.get(f"corp_{code}")
                _corp_html = _corp_entry[1] if _corp_entry and _corp_entry[1] else ""

                _quote: dict = {}
                try:
                    from fund_utils import fetch_bytes
                    _raw = fetch_bytes(api_url("tencent_realtime", code=f"{market}{code}"),
                                       {"Referer": "https://gu.qq.com/",
                                        "User-Agent": "Mozilla/5.0"},
                                       retry_max=1, timeout=5)
                    if _raw:
                        _parts = _raw.decode("gbk", errors="ignore").split("~")

                        def _qf(idx: int) -> float | None:
                            try:
                                return float(_parts[idx])
                            except (ValueError, IndexError):
                                return None

                        if len(_parts) > 46:
                            _quote = {
                                "name": _parts[1],
                                "price": _qf(3),
                                "prev_close": _qf(4),
                                "change_pct": _qf(32),
                                "pe": _qf(39),
                                "market_cap": _qf(45),
                                "pb": _qf(46),
                                "float_market_cap": _qf(44),
                                "as_of": _parts[30] if len(_parts) > 30 else "",
                            }
                except Exception as _e:
                    log.debug("财报估值行情失败 %s: %s", code, _e)

                from stock_fin_report import build_fin_report
                _report = build_fin_report(code, market, _fgl_entry[1], _corp_html, _quote)
                if _report.get("ok"):
                    _rc[code] = (_now, _report)
                self._send(*_json_response(_report))
            except Exception as e:
                log.error("/api/stock-fin-report 异常", exc_info=True)
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/monitor-config":
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as _fmc:
                    cfg = json.load(_fmc)
                mc = cfg.get("fund_monitor", {})
                self._send(*_json_response({
                    "ok": True,
                    "config": {
                        "alert_drop_once": mc.get("alert_drop_once", -3),
                        "alert_jump_once": mc.get("alert_jump_once", 5),
                        "alert_accum_drop": mc.get("alert_accum_drop", -7),
                        "accum_jump": mc.get("accum_jump", 10),
                        "stock_alert_drop_red": mc.get("stock_alert_drop_red", -5),
                        "stock_alert_jump_red": mc.get("stock_alert_jump_red", 7),
                        "stock_alert_accum_drop_red": mc.get("stock_alert_accum_drop_red", -10),
                        "stock_alert_accum_jump_red": mc.get("stock_alert_accum_jump_red", 12),
                        "poll_interval_seconds": mc.get("poll_interval_seconds", 600),
                    }
                }))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/push-config":
            try:
                from config import get_secret
                with open(_CONFIG_PATH, encoding="utf-8") as _fpc:
                    _pc_cfg = json.load(_fpc)
                _push = _pc_cfg.get("push", {})
                _qq = get_secret("QQ_EMAIL")
                _env_webhook = get_secret("WECHAT_WEBHOOK")
                _recs = [str(r).strip() for r in (_push.get("email_recipients") or []) if str(r).strip()]
                # 实际生效收件人：显式配置优先，空则回退发件邮箱
                _eff_recs = _recs if _recs else ([_qq] if _qq else [])
                _cfg_webhook = str(_push.get("wechat_webhook") or "").strip()
                if _cfg_webhook:
                    _wc_source = "config"
                elif _env_webhook:
                    _wc_source = "env"
                else:
                    _wc_source = "none"
                self._send(*_json_response({
                    "ok": True,
                    "config": {
                        "email_recipients": _recs,
                        "qq_email": _qq or "",
                        "effective_recipients": _eff_recs,
                        "wechat_webhook": _cfg_webhook,
                        "wechat_env_webhook": _env_webhook or "",
                        "wechat_source": _wc_source,
                        "smtp_configured": bool(_qq and get_secret("QQ_MAIL_AUTH")),
                    }
                }))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/recommend-table":
            """返回市场优选全维度表格 HTML（实时拉取 TOP N 基金数据）"""
            _trigger_settle_estimates()  # 后台结算估算误差（幂等）
            _trigger_backfill_estimates()  # 后台回填历史估算差异（推荐结果更新后增量补齐新基金）
            _rec_file = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
            _rt_now = time.time()
            # 检查文件修改时间，若文件比缓存新则强制重建
            _rec_mtime = os.path.getmtime(_rec_file) if os.path.exists(_rec_file) else 0
            if _recommend_table_cache["data"]:
                _cache_time = _recommend_table_cache["data"]["time"]
                _cache_mtime = _recommend_table_cache["data"]["mtime"]
                if _rt_now - _cache_time < _recommend_cache_ttl and _rec_mtime <= _cache_mtime:
                    self._send(200, {"Content-Type": "text/html; charset=utf-8"}, _recommend_table_cache["data"]["html"].encode("utf-8"))
                    return
            try:
                from fund_render import _web_rich_recommend_table, _load_saved_recommend_data
                _saved = _load_saved_recommend_data()
                if _saved:
                    _refresh_recommend_days(_saved)  # 盘中刷新涨跌为今日估算
                    html = _web_rich_recommend_table(_saved)
                else:
                    html = ""
                if html:
                    _recommend_table_cache["data"] = {"html": html, "mtime": _rec_mtime, "time": _rt_now}
                    self._send(200, {"Content-Type": "text/html; charset=utf-8"}, html.encode("utf-8"))
                else:
                    self._send(200, {"Content-Type": "text/html; charset=utf-8"}, "<p style=\"color:#888;\">暂无推荐数据</p>".encode("utf-8"))
            except Exception as e:
                self._send(500, {"Content-Type": "text/html; charset=utf-8"},
                           f"<p style=\"color:#ef5350;\">获取推荐表格失败: {e}</p>".encode("utf-8"))
            return

        if parsed.path == "/api/est-error":
            """返回某基金近10天估算误差明细（详情弹窗用）"""
            _code = params.get("code", [""])[0]
            if not _code:
                self._send(*_json_response({"ok": False, "error": "缺少 code"}, 400))
                return
            from fund_utils import settle_estimate_one, get_est_error_summary, _get_fund_name
            # 点击徽章 → 主动即时结算该基金今天的估算差异（净值已发布则立刻更新，无需等自动结算）
            try:
                settle_estimate_one(_code)
            except Exception:
                pass
            s = get_est_error_summary(_code)
            _name = _get_fund_name(_code) or _code
            if s:
                self._send(*_json_response({"ok": True, "code": _code, "name": _name, "mae": s["mae"], "count": s["count"], "detail": s["detail"]}))
            else:
                self._send(*_json_response({"ok": True, "code": _code, "name": _name, "mae": None, "count": 0, "detail": []}))
            return

        if parsed.path == "/api/recommend":
            path = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    self._send(*_json_response({"ok": True, "date": data.get("date", ""), "results": data.get("results", []), "timeout_count": data.get("timeout_count", 0)}))
                except Exception as e:
                    self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            else:
                self._send(*_json_response({"ok": True, "date": "", "results": []}))
            return

        if parsed.path == "/api/score-curves":
            """各评分维度的分段曲线，供评分明细弹窗标记当前位置。"""
            try:
                from fund_scoring import get_score_curves
                self._send(*_json_response({"ok": True, "curves": get_score_curves()}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/fund-table":
            """为自选基金生成完整数据富表格（含评分）—— 并行拉取数据"""
            _trigger_settle_estimates()  # 后台结算估算误差（幂等）
            # 检查是否有 fresh=1 参数强制跳过缓存（自动刷新用）
            _skip_cache = params.get("fresh", [""])[0] == "1"
            global _fund_table_cache
            now = time.time()
            if not _skip_cache and _fund_table_cache and now - _fund_table_cache[0] < _FUND_TABLE_CACHE_TTL:
                self._send(200, {"Content-Type": "text/html; charset=utf-8"}, _fund_table_cache[1].encode("utf-8"))
                return
            try:
                from fund_render import _web_rich_fund_table
                from fund_watch import get_scoring_data, _parse_real_time, _fetch_nav_from_lsjz
                from fund_scoring import calc_score_detail
                # 直接从文件读取基金列表（不使用缓存，因为页面可能刚增删过）
                fl_path = os.path.join(_PROJECT_ROOT, "data", "fund_list.json")
                if os.path.exists(fl_path):
                    with open(fl_path, encoding="utf-8") as _f:
                        fund_list = json.load(_f)
                else:
                    fund_list = []
                rows: list[dict] = []

                # ── 加载推荐缓存（避免每个基金重复拉取 ~200KB pingzhongdata）──
                _rec_cache_path = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
                _rec_cache: dict[str, dict] = {}
                if os.path.exists(_rec_cache_path):
                    try:
                        with open(_rec_cache_path, encoding="utf-8") as _f:
                            _rec_data = json.load(_f)
                        for _r in _rec_data.get("results", []):
                            _code = _r.get("code", "")
                            if _code:
                                _rec_cache[_code] = _r
                    except Exception:
                        pass

                # 内嵌走势的新鲜底线 = 最近一个已收盘交易日（其净值当晚已公布）。
                # 序列末点早于它说明缺最近收盘日，再拼"今天实时涨跌"会缺中间交易日出现断层。
                # 用别名局部导入：do_GET 其他分支里有同名局部 import，直接用会触发未绑定局部变量
                import datetime as _dt
                from fund_utils import is_trading_day as _is_trading_day
                _trend_min_date = _dt.date.today() - _dt.timedelta(days=1)
                for _ in range(30):
                    if _is_trading_day(_trend_min_date):
                        break
                    _trend_min_date -= _dt.timedelta(days=1)
                _trend_min_ok = _trend_min_date.isoformat()

                def _process_one(code: str, fallback_name: str = "") -> dict | None:
                    """拉取一只基金数据并计算评分（优先从推荐缓存复用）"""
                    import datetime

                    def _carry_window(row: dict, src: dict) -> dict:
                        """透传多窗口指标到 row，供表格列按窗口显示"""
                        for _wd in ("max_dd", "volatility", "max_loss_days", "sharpe", "sortino",
                                    "calmar", "recovery", "win_rate", "profit_ratio", "annual_return"):
                            for _lb in ("1y", "2y", "3y"):
                                _vk = src.get(f"{_wd}_{_lb}")
                                if _vk is not None:
                                    row[f"{_wd}_{_lb}"] = _vk
                        return row

                    try:
                        cached = _rec_cache.get(code)
                        if cached:
                            # 阶段收益重算：结果文件里的 m1/m3/y1/f5 冻结于最近一次全量评分，
                            # 剧烈波动基金数日即严重失真（如001437表格-33% vs 官方+15%）。共享净值
                            # 缓存覆盖最新收盘日时按官方口径(自然月/年)重算；未覆盖则沿用缓存值
                            from fund_utils import _fresh_period_returns as _fpr
                            _fresh_rets = _fpr(code)
                            if _fresh_rets:
                                for _rk in ("m1", "m3", "y1"):
                                    if _rk in _fresh_rets:
                                        cached[_rk] = _fresh_rets[_rk]
                                if "f5" in _fresh_rets:
                                    cached["f5"] = f"{_fresh_rets['f5']:+.1f}%"
                            # ── 推荐缓存命中：td值始终实时刷新，其他数据复用缓存 ──
                            _td, _td_src = _parse_real_time(code)
                            if _td is None:
                                # LSJZ/持仓估算均失败 → 尝试 _fetch_fund_estimate 兜底
                                from fund_utils import _fetch_fund_estimate
                                _fe = _fetch_fund_estimate(code)
                                if _fe and _fe[1] is not None:
                                    _td = round(_fe[1], 2)
                                    _td_src = _fe[2]
                            else:
                                cached["td"] = _td
                            # 实时数据失败或降级到"昨日"时，回退推荐缓存里的今日估算，避免显示昨日
                            if (_td is None or _td_src == "fallback") and isinstance(cached.get("td"), (int, float)):
                                _td = round(cached["td"], 2)
                                _td_src = cached.get("_td_src") or "holdings"
                            day_s = f"{_td:+.2f}%" if _td is not None else ""
                            name = cached.get("name", "")
                            row = {
                                "code": code, "name": name,
                                "name_short": name[:12],
                                "day": day_s, "f5": cached.get("f5", ""),
                                "m1": cached.get("m1"), "m3": cached.get("m3"), "y1": cached.get("y1"),
                                "_day": day_s, "_f5": cached.get("f5", ""),
                                "_m1": f"{cached['m1']:+.1f}%" if cached.get("m1") is not None else "",
                                "_m3": f"{cached['m3']:+.1f}%" if cached.get("m3") is not None else "",
                                "_y1": f"{cached['y1']:+.1f}%" if cached.get("y1") is not None else "",
                                "mgr": (cached.get("mgr", "") or ""),
                                "annual_return": cached.get("annual_return"),
                                "sharpe": cached.get("sharpe"), "sortino": cached.get("sortino"),
                                "max_dd": cached.get("max_dd"), "win_rate": cached.get("win_rate"),
                                "profit_ratio": cached.get("profit_ratio"),
                                "recovery": cached.get("recovery"),
                                "sy3": cached.get("sy3"), "sy6": cached.get("sy6"),
                                "sy2": cached.get("sy2"),
                                "volatility": cached.get("volatility"),
                                "calmar": cached.get("calmar"),
                                "max_loss_days": cached.get("max_loss_days"),
                                "sc": cached.get("sc"), "rate": cached.get("rate"),
                                "inst": cached.get("inst"),
                                "td": _td, "_td_src": _td_src,
                            }
                            # 净值走势：内嵌序列必须覆盖到最近收盘日(_trend_min_ok)才直接用——
                            # 推荐结果文件里的 _trend 可能缺最近收盘日甚至整月断尾
                            # （评分复用旧缓存/分页拉取丢最新页），原样画图再拼"今天"会出现断层。
                            # 不满足时依次：共享净值缓存按近3自然月重建 → 网络拉取后重建
                            from fund_utils import _calendar_pct_series as _cps, _get_fund_trend_navs as _gtn
                            _trend = cached.get("_trend")
                            if _trend and len(_trend) >= 55 and str(_trend[-1][0]) >= _trend_min_ok:
                                row["_trend"] = _trend
                            else:
                                # 本地库有旧数据也先用（allow_stale），避免 35 只基金各拉 4 页 LSJZ；
                                # 日期不新时由后台走势缓存预热/刷新补齐。
                                _db_navs = _gtn(code, allow_stale=True)
                                _rebuilt = _cps(_db_navs, 3) if _db_navs else None
                                if _rebuilt and len(_rebuilt) >= 2 and str(_rebuilt[-1][0]) >= _trend_min_ok:
                                    row["_trend"] = _rebuilt
                                elif code:
                                    try:
                                        _nav_data = _fetch_nav_from_lsjz(code, max_pages=4)  # 80条覆盖近3自然月
                                        if _nav_data and len(_nav_data) >= 2:
                                            row["_trend"] = _cps(_nav_data, 3)
                                    except Exception as _te:
                                        log.debug("拉取走势图失败 %s: %s", code, _te)
                            # 追加今日实时涨跌到走势图末尾（仅当序列已覆盖到最近收盘日，防缺中间日断层）
                            if _td is not None and row.get("_trend") and str(row["_trend"][-1][0]) >= _trend_min_ok:
                                row["_trend"].append((datetime.date.today().isoformat(), round(_td, 2)))
                            # 直接传完整缓存数据，使窗口维度键（如 max_dd_1y）能被取到
                            score, details, skipped = calc_score_detail(cached)
                            row["score"] = score
                            row["_score_detail"] = details
                            row["_skipped_weight"] = skipped
                            return _carry_window(row, cached)

                        # ── 推荐缓存未命中：全量拉取 pingzhongdata ──
                        d = get_scoring_data(code)
                        _name = d.get("n") or fallback_name
                        if not _name:
                            # 名称获取失败时降级显示代码，避免整行缺失
                            _name = code
                        _td, _td_src = _parse_real_time(code)
                        if _td is None:
                            from fund_utils import _fetch_fund_estimate
                            _fe = _fetch_fund_estimate(code)
                            if _fe and _fe[1] is not None:
                                _td = round(_fe[1], 2)
                                _td_src = _fe[2]
                        d["td"] = _td
                        navs = d.get("nav", [])
                        td = d.get("td")
                        day_s = f"{td:+.2f}%" if td is not None else ""
                        if len(navs) >= 6:
                            pct = (navs[-1]["v"] - navs[-6]["v"]) / navs[-6]["v"] * 100
                            d["f5"] = f"{pct:+.1f}%"
                        elif len(navs) >= 5:
                            pct = (navs[-1]["v"] - navs[-5]["v"]) / navs[-5]["v"] * 100
                            d["f5"] = f"{pct:+.1f}%"
                        row = {
                            "code": code, "name": _name,
                            "name_short": (_name or "")[:12],
                            "day": day_s, "f5": d.get("f5", ""),
                            "m1": d.get("m1"), "m3": d.get("m3"), "y1": d.get("y1"),
                            "_day": day_s, "_f5": d.get("f5", ""),
                            "_m1": f"{d['m1']:+.1f}%" if d.get("m1") is not None else "",
                            "_m3": f"{d['m3']:+.1f}%" if d.get("m3") is not None else "",
                            "_y1": f"{d['y1']:+.1f}%" if d.get("y1") is not None else "",
                            "mgr": (d.get("mgr", "") or ""),
                            "annual_return": d.get("annual_return"),
                            "sharpe": d.get("sharpe"), "sortino": d.get("sortino"),
                            "max_dd": d.get("max_dd"), "win_rate": d.get("win_rate"),
                            "profit_ratio": d.get("profit_ratio"),
                            "recovery": d.get("recovery"),
                            "sy3": d.get("sy3"), "sy6": d.get("sy6"),
                            "sy2": d.get("sy2"),
                            "volatility": d.get("volatility"),
                            "calmar": d.get("calmar"),
                            "max_loss_days": d.get("max_loss_days"),
                            "sc": d.get("sc"), "rate": d.get("rate"),
                            "inst": d.get("inst"),
                            "td": d.get("td"), "_td_src": _td_src,
                        }
                        # 近3自然月净值走势（与官方近3月口径一致，内嵌弹窗与周期按钮同源）
                        if len(navs) >= 2:
                            row["_trend"] = _calendar_pct_series(navs, 3)
                            # 追加今日实时涨跌到走势图末尾（仅当序列已覆盖到最近收盘日，防缺中间日断层）
                            if td is not None and row.get("_trend") and str(row["_trend"][-1][0]) >= _trend_min_ok:
                                row["_trend"].append((datetime.date.today().isoformat(), round(td, 2)))
                        # 直接传完整数据，窗口维度键（如 max_dd_1y）可被取到
                        score, details, skipped = calc_score_detail(d)
                        row["score"] = score
                        row["_score_detail"] = details
                        row["_skipped_weight"] = skipped
                        return _carry_window(row, d)
                    except Exception as _pe:
                        log.warning("_process_one(%s) 失败: %s", code, _pe, exc_info=True)
                        return None

                # 并行拉取所有基金数据
                _fund_list_for_progress = list(fund_list)
                # 预取合并行情：并行收集所有自选基金持仓，合并股票一次性批量拉取，
                # 填行情缓存（_fetch_stock_quotes_batch 60s缓存），各基金估算命中缓存不再重复请求
                try:
                    from fund_watch import (_parse_holdings, _fetch_stock_quotes_batch,
                                            _fetch_exchange_quotes, _is_exchange_fund)
                    _all_sina: list[str] = []
                    _all_codes = [f["code"] for f in _fund_list_for_progress]
                    _ex_codes = [c for c in _all_codes if _is_exchange_fund(c)]
                    if _ex_codes:
                        _fetch_exchange_quotes(_ex_codes)
                    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as _pe:
                        _hfs = {_pe.submit(_parse_holdings, _c): _c for _c in _all_codes}
                        for _hf in concurrent.futures.as_completed(_hfs):
                            try:
                                _hhs = _hf.result() or []
                                for _hh in _hhs:
                                    if _hh.get("c"):
                                        _all_sina.append(("sh" if _hh.get("m") == "sh" else "sz") + _hh["c"])
                            except Exception:
                                pass
                    if _all_sina:
                        _fetch_stock_quotes_batch(_all_sina)
                except Exception:
                    pass
                write_heartbeat("fund-td-refresh", total=len(_fund_list_for_progress),
                                progress=0, phase="刷新涨跌",
                                detail=f"0/{len(_fund_list_for_progress)} 只基金")
                _last_hb_pct = -1
                _fund_td_done = 0
                with concurrent.futures.ThreadPoolExecutor(max_workers=get_config("network", "max_workers", "server_fund_table", default=20)) as executor:
                    fut_map = {executor.submit(_process_one, f["code"], f.get("name", "")): f["code"] for f in _fund_list_for_progress}
                    try:
                        for fut in concurrent.futures.as_completed(fut_map, timeout=120):
                            try:
                                result = fut.result()
                            except Exception:
                                continue
                            _fund_td_done += 1
                            _pct = int(_fund_td_done / len(_fund_list_for_progress) * 100) if _fund_list_for_progress else 100
                            if _pct != _last_hb_pct or _fund_td_done == len(_fund_list_for_progress):
                                _last_hb_pct = _pct
                                update_heartbeat("fund-td-refresh", progress=_fund_td_done,
                                                 total=len(_fund_list_for_progress),
                                                 detail=f"{_fund_td_done}/{len(_fund_list_for_progress)} 只基金")
                            if result is not None:
                                rows.append(result)
                    except concurrent.futures.TimeoutError:
                        # 超时后取消剩余任务
                        for _f in fut_map:
                            _f.cancel()
                        log.warning("fund-table 超时: %d/%d 只完成", _fund_td_done, len(_fund_list_for_progress))
                clear_heartbeat("fund-td-refresh")

                # 收盘后实际净值已采集 → 进程内 td 缓存落盘，供跨进程/重启复用（首屏不再逐只请求）
                try:
                    from fund_utils import flush_td_cache
                    flush_td_cache()
                except Exception:
                    pass

                # 按 fund_list 原始顺序排序
                order = {f["code"]: i for i, f in enumerate(fund_list)}
                rows.sort(key=lambda r: order.get(r["code"], 999))

                html = _web_rich_fund_table(rows)
                _fund_table_cache = (now, html)
                self._send(200, {"Content-Type": "text/html; charset=utf-8"}, html.encode("utf-8"))
            except Exception as e:
                self._send(500, {"Content-Type": "text/html; charset=utf-8"},
                           f"<p style=\"color:#ef5350;\">获取基金表格失败: {e}</p>".encode("utf-8"))
            return

        if parsed.path == "/api/fund-intraday":
            """基金当天分时图（前十大持仓估算），供走势弹窗「今日分时」使用。"""
            try:
                _code = params.get("code", [""])[0].strip()
                if not re.fullmatch(r"\d{6}", _code):
                    self._send(*_json_response({"ok": False, "error": "code 格式错误"}, 400))
                    return
                from fund_api_intraday import api_fund_intraday
                self._send(*_json_response(api_fund_intraday(_code)))
            except Exception as e:
                log.error("/api/fund-intraday 异常", exc_info=True)
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/api/fund-trend":
            """按周期返回基金净值走势（日涨跌序列），供前端折线图切换周期。
            months=N → 最近N自然月（口径与官方近N月收益一致，累计=表格阶段收益）；
            days=N → 最近N个交易日（兼容旧调用）。"""
            try:
                code = params.get("code", [""])[0].strip()
                days = int(params.get("days", ["250"])[0] or 250)
                days = max(2, min(days, 800))
                _months = 0
                try:
                    _months = max(0, min(int(params.get("months", ["0"])[0] or 0), 36))
                except ValueError:
                    _months = 0
                if not re.fullmatch(r"\d{6}", code):
                    self._send(*_json_response({"ok": False, "error": "code 格式错误"}, 400))
                    return
                # 自然月窗口需要的历史行数（约21个交易日/月），不足则强制重拉
                _need_rows = max(days, _months * 21 + 2) if _months else days
                try:
                    from fund_watch import _is_exchange_fund
                    _is_ex = _is_exchange_fund(code)
                except Exception:
                    _is_ex = False
                navs = (_exchange_price_navs(code) if _is_ex else None) or _trend_full(code)
                _partial = len(navs) < _need_rows
                if _partial:
                    # 本地数据不足：先展示已有部分，后台补齐，不再同步等 10~20 秒
                    _refresh_trend_async(code)
                if not navs or len(navs) < 2:
                    self._send(*_json_response({"ok": True, "d": [], "v": [], "partial": True}))
                    return
                if _months:
                    _series = _calendar_pct_series(navs, _months)
                    if not _series or len(_series) < 2:
                        self._send(*_json_response({"ok": True, "d": [], "v": []}))
                        return
                    dates = [str(_p[0]) for _p in _series]
                    vals = [float(_p[1]) for _p in _series]
                else:
                    navs = navs[-days:]
                    dates = [n["d"] for n in navs]
                    vals: list[float] = [0.0]
                    for i in range(1, len(navs)):
                        _prev = navs[i - 1]["v"]
                        _cur = navs[i]["v"]
                        vals.append(round((_cur - _prev) / _prev * 100, 2) if _prev else 0.0)
                self._send(*_json_response({"ok": True, "d": dates, "v": vals,
                                            "period": len(dates), "partial": _partial}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if parsed.path == "/" or parsed.path == "/index.html":
            self._send_file("fund_manage.html")
            return

        if parsed.path == "/config.json":
            self._send_file("config.json", is_config=True)
            return

        # 尝试提供静态文件（JS/CSS）
        self._send_file(parsed.path.lstrip("/"))

    def _send_file(self, filename: str, is_config: bool = False):
        # 路径穿越防护：确保请求的文件在项目目录内
        if is_config:
            # 返回 data/ 下的 config.json（排除法，勿用于前端页面）
            path = os.path.normpath(os.path.join(_PROJECT_ROOT, "data", filename))
        else:
            # 优先在 templates/ 查找，降级到 src/
            tpl = os.path.normpath(os.path.join(_PROJECT_ROOT, "templates", filename))
            if os.path.exists(tpl):
                path = tpl
            else:
                path = os.path.normpath(os.path.join(_SCRIPT_DIR, filename))
        allowed = [
            os.path.normpath(_SCRIPT_DIR),
            os.path.normpath(os.path.join(_PROJECT_ROOT, "templates")),
        ]
        if not any(path.startswith(d + os.sep) or path == d for d in allowed):
            self._send(403, {"Content-Type": "text/plain"}, b"Forbidden")
            return
        if not os.path.exists(path):
            self._send(404, {"Content-Type": "text/plain"}, b"Not Found")
            return
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            self._send(500, {"Content-Type": "text/plain"}, f"Internal error: {e}".encode())
            return
        ext = os.path.splitext(filename)[1]
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
        }.get(ext, "application/octet-stream")
        self._send(200, {"Content-Type": ctype, "Cache-Control": "no-store"}, data)

    def do_POST(self):
        self._req_start = time.time()
        global _fund_table_cache
        length = 0
        try:
            length = int(self.headers.get("Content-Length", 0))
        except (ValueError, TypeError):
            pass
        raw = self.rfile.read(length)
        body = {}
        if raw:
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                self._send(*_json_response({"ok": False, "error": "JSON 格式错误"}, 400))
                return

        if self.path == "/api/add":
            try:
                codes = body.get("codes", [])
                if not isinstance(codes, list):
                    codes = [codes]
                funds = _load()
                existing = {f["code"] for f in funds}
                added = []
                skipped = []
                invalid = []
                for code in codes:
                    code = code.strip()
                    if not re.fullmatch(r"\d{6}", code):
                        # 输入的是名称 → 自动解析为代码（完全匹配优先，否则取第一个搜索结果）
                        parsed = _search_funds(code, limit=10)
                        hit = next((p for p in parsed if p["name"] == code), parsed[0] if parsed else None)
                        if hit:
                            code = hit["code"]
                        else:
                            invalid.append(code)
                            continue
                    if code in existing:
                        skipped.append(code)
                    else:
                        name = _fetch_fund_name(code)
                        funds.append({"code": code, "name": name})
                        existing.add(code)
                        added.append(f"{name}({code})" if name else code)
                _save(funds)
                _fund_table_cache = None
                self._send(*_json_response({
                    "ok": True,
                    "added": added,
                    "skipped": skipped,
                    "invalid": invalid,
                    "total": len(funds),
                }))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/remove":
            try:
                codes = body.get("codes", [])
                if not isinstance(codes, list):
                    codes = [codes]
                funds = _load()
                before = len(funds)
                remove_set = set(codes)
                removed = [f["code"] for f in funds if f["code"] in remove_set]
                funds = [f for f in funds if f["code"] not in remove_set]
                _save(funds)
                _fund_table_cache = None
                self._send(*_json_response({
                    "ok": True,
                    "removed": removed,
                    "total": len(funds),
                }))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/reorder-funds":
            try:
                codes = body.get("codes", [])
                if not isinstance(codes, list) or not codes:
                    self._send(*_json_response({"ok": False, "error": "codes 不能为空"}, 400))
                    return
                funds = _load()
                # 按新顺序重排，保留原名
                code_map = {f["code"]: f.get("name", "") for f in funds}
                new_funds = []
                for c in codes:
                    if c in code_map:
                        new_funds.append({"code": c, "name": code_map[c]})
                # 补上不在新顺序中的基金
                existing = set(codes)
                for f in funds:
                    if f["code"] not in existing:
                        new_funds.append(f)
                _save(new_funds)
                _fund_table_cache = None
                self._send(*_json_response({"ok": True, "total": len(new_funds)}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/dims":
            try:
                dims = body.get("dims", [])
                if not dims:
                    self._send(*_json_response({"ok": False, "error": "dims 不能为空"}, 400))
                    return
                with open(_CONFIG_PATH, encoding="utf-8") as _fcfg2:
                    cfg = json.load(_fcfg2)
                if "scoring" not in cfg:
                    cfg["scoring"] = {}
                cfg["scoring"]["dims"] = dims
                curve_mode = body.get("curve_mode")
                if curve_mode in {"absolute", "relative", "custom_absolute"}:
                    cfg["scoring"]["curve_mode"] = curve_mode
                _write_config(cfg)
                # 重新加载评分模块使新配置生效
                import importlib
                import fund_scoring
                importlib.reload(fund_scoring)
                import fund_render
                importlib.reload(fund_render)
                # 重新计算缓存中的评分（无需重新拉取数据）
                _recalc_cached_scores()
                # 窗口维度变更 → 后台补齐缺失的多窗口指标（只算受影响维度，不重跑推荐）
                threading.Thread(target=_backfill_window_metrics, daemon=True).start()
                # 预热推荐表缓存（从文件读取，不拉取实时 td，速度快）
                _fund_table_cache = None
                try:
                    from fund_render import _web_rich_recommend_table, _load_saved_recommend_data
                    _saved = _load_saved_recommend_data()
                    if _saved:
                        _rec_mtime = os.path.getmtime(os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json"))
                        _recommend_table_cache["data"] = {"html": _web_rich_recommend_table(_saved), "mtime": _rec_mtime, "time": time.time()}
                        log.info("推荐表缓存已预热 %d 只", len(_saved))
                    else:
                        _recommend_table_cache["data"] = None
                except Exception as ex:
                    log.warning("推荐表缓存预热失败", exc_info=True)
                    _recommend_table_cache["data"] = None
                self._send(*_json_response({"ok": True, "message": "权重已保存"}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/dims/curve-mode":
            try:
                curve_mode = body.get("mode")
                if curve_mode not in {"absolute", "relative", "custom_absolute"}:
                    self._send(*_json_response({"ok": False, "error": "无效的评分模式"}, 400))
                    return
                with open(_CONFIG_PATH, encoding="utf-8") as _fcfg:
                    cfg = json.load(_fcfg)
                cfg.setdefault("scoring", {})["curve_mode"] = curve_mode
                _write_config(cfg)
                import importlib
                import fund_scoring
                importlib.reload(fund_scoring)
                import fund_render
                importlib.reload(fund_render)
                _recalc_cached_scores()
                _fund_table_cache = None
                _recommend_table_cache["data"] = None
                self._send(*_json_response({"ok": True, "curve_mode": curve_mode}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/dims/calibrate":
            """基于推荐数据的百分位自动校准评分曲线"""
            try:
                rec_path = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
                if not os.path.exists(rec_path):
                    self._send(*_json_response({"ok": False, "error": "暂无推荐数据，请先运行推荐"}, 400))
                    return
                with open(rec_path, encoding="utf-8") as _fr:
                    rec_data = json.load(_fr).get("results", [])
                if not rec_data:
                    self._send(*_json_response({"ok": False, "error": "暂无推荐数据，请先运行推荐"}, 400))
                    return
                with open(_CONFIG_PATH, encoding="utf-8") as _fc:
                    cfg = json.load(_fc)
                dims = cfg.get("scoring", {}).get("dims", [])
                if not dims:
                    self._send(*_json_response({"ok": False, "error": "评分维度配置为空"}, 400))
                    return

                # 从推荐结果取维度值用于校准
                # "越低越好"的维度
                lower_better = {"波动率", "最大回撤", "最大连跌天数", "费率"}
                # 需要解析百分号字符串的字段
                pct_keys = {"f5"}
                # 窗口维度：校准数据用对应的窗口键（如 sharpe_1y），而非基础键 sharpe
                from fund_scoring import _WINDOW_KEYS

                # 校准数据：推荐缓存 + 自选基金（覆盖负收益等极端样本，使曲线
                # 在负收益/低值区间也有区分度，而非全部截断为0分）
                all_data = list(rec_data)
                try:
                    from fund_watch import get_scoring_data
                    _fl_path = os.path.join(_PROJECT_ROOT, "data", "fund_list.json")
                    if os.path.exists(_fl_path):
                        _fl = json.load(open(_fl_path, encoding="utf-8"))
                        _rec_codes = {r.get("code") for r in rec_data}
                        _self_codes = [f.get("code", "") for f in _fl if f.get("code") and f["code"] not in _rec_codes]
                        if _self_codes:
                            import concurrent.futures as _cf2
                            with _cf2.ThreadPoolExecutor(max_workers=8) as _ex2:
                                _futs2 = {_ex2.submit(get_scoring_data, c): c for c in _self_codes}
                                for _fut2 in _cf2.as_completed(_futs2):
                                    try:
                                        _d2 = _fut2.result()
                                        if _d2:
                                            all_data.append(_d2)
                                    except Exception:
                                        pass
                except Exception:
                    pass
                for dim in dims:
                    key = dim.get("key", "")
                    name = dim.get("name", "")
                    if key == "scale":
                        continue  # 基金规模是区间最优，不适用单调分位曲线
                    data_key = key
                    if key in _WINDOW_KEYS:
                        _lb = dim.get("lookback", "all")
                        if _lb in ("1y", "2y", "3y"):
                            data_key = f"{key}_{_lb}"
                    vals = []
                    for d in all_data:
                        v = d.get(data_key)
                        if key in pct_keys and isinstance(v, str) and "%" in v:
                            v = float(v.replace("%", "").replace("+", ""))
                        if v is not None and isinstance(v, (int, float)):
                            vals.append(float(v))
                    if len(vals) < 10:
                        continue  # 数据不足不校准
                    vals.sort()
                    is_lower = name in lower_better
                    # 收集唯一数据值（升序）
                    uniq_vals = sorted(set(vals))
                    if len(uniq_vals) < 2:
                        continue  # 数据不足不校准
                    # 点数过多时等距抽样（最多101点，保证0-100严格单调可行）
                    if len(uniq_vals) > 101:
                        _step = len(uniq_vals) / 100
                        uniq_vals = [uniq_vals[min(int(i * _step), len(uniq_vals) - 1)] for i in range(101)]
                        uniq_vals = sorted(set(uniq_vals))
                    m = len(uniq_vals)
                    # 每个唯一值一个分数，强制严格单调（数据不一样 → 分数不一样）
                    curve = []
                    prev_s = -1
                    for i, v in enumerate(uniq_vals):
                        s = round(i / (m - 1) * 100) if m > 1 else 50
                        if s <= prev_s:
                            s = min(100, prev_s + 1)
                        curve.append([v, s])
                        prev_s = s
                    # 值域外两端延伸，保持单调（低端覆盖负收益/低值，高端留余量）
                    span = curve[-1][0] - curve[0][0] if curve[-1][0] != curve[0][0] else max(abs(curve[0][0]) or 1, 1)
                    _ext_lo = round(curve[0][0] - span * 0.2, 2)
                    _ext_hi = round(curve[-1][0] + span * 0.2, 2)
                    if is_lower:
                        # 越低越好：值越小分越高（严格单调递减）
                        curve = [[v, 100 - s] for v, s in curve]
                        curve.insert(0, [_ext_lo, min(100, curve[0][1] + 5)])
                        curve.append([_ext_hi, max(0, curve[-1][1] - 5)])
                    else:
                        # 越高越好：值越大分越高（严格单调递增）
                        curve.insert(0, [_ext_lo, max(0, curve[0][1] - 5)])
                        curve.append([_ext_hi, min(100, curve[-1][1] + 5)])
                    dim["curve"] = {"points": curve}

                cfg.setdefault("scoring", {})["curve_mode"] = "relative"
                _write_config(cfg)
                import importlib
                import fund_scoring
                importlib.reload(fund_scoring)
                import fund_render
                importlib.reload(fund_render)
                # 重新计算缓存中的评分
                _recalc_cached_scores()
                # 预热推荐表缓存（从文件读取，不拉取实时 td，速度快）
                _fund_table_cache = None
                try:
                    from fund_render import _web_rich_recommend_table, _load_saved_recommend_data
                    _saved = _load_saved_recommend_data()
                    if _saved:
                        _rec_mtime = os.path.getmtime(os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json"))
                        _recommend_table_cache["data"] = {"html": _web_rich_recommend_table(_saved), "mtime": _rec_mtime, "time": time.time()}
                        log.info("推荐表缓存已预热(calibrate) %d 只", len(_saved))
                    else:
                        _recommend_table_cache["data"] = None
                except Exception as ex:
                    log.warning("推荐表缓存预热失败(calibrate)", exc_info=True)
                    _recommend_table_cache["data"] = None
                self._send(*_json_response({"ok": True, "message": "评分曲线已基于百分位自动校准"}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/monitor-config":
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as _fmc:
                    cfg = json.load(_fmc)
                # 保留已有键，再更新前端传回的阈值（不丢弃未回传的扩展项）
                fm = cfg.setdefault("fund_monitor", {})
                fm.update({
                    "alert_drop_once": float(body.get("alert_drop_once", fm.get("alert_drop_once", -3))),
                    "alert_jump_once": float(body.get("alert_jump_once", fm.get("alert_jump_once", 5))),
                    "alert_accum_drop": float(body.get("alert_accum_drop", fm.get("alert_accum_drop", -7))),
                    "accum_jump": float(body.get("accum_jump", fm.get("accum_jump", 10))),
                    "stock_alert_drop_red": float(body.get("stock_alert_drop_red", fm.get("stock_alert_drop_red", -5))),
                    "stock_alert_jump_red": float(body.get("stock_alert_jump_red", fm.get("stock_alert_jump_red", 7))),
                    "stock_alert_accum_drop_red": float(body.get("stock_alert_accum_drop_red", fm.get("stock_alert_accum_drop_red", -10))),
                    "stock_alert_accum_jump_red": float(body.get("stock_alert_accum_jump_red", fm.get("stock_alert_accum_jump_red", 12))),
                    "poll_interval_seconds": int(body.get("poll_interval_seconds", fm.get("poll_interval_seconds", 600))),
                })
                _write_config(cfg)
                self._send(*_json_response({"ok": True, "message": "监控配置已更新"}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/push-config":
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as _fpc:
                    cfg = json.load(_fpc)
                push = cfg.setdefault("push", {})
                _recs = body.get("email_recipients")
                if _recs is not None:
                    push["email_recipients"] = [str(r).strip() for r in _recs if str(r).strip()]
                if "wechat_webhook" in body:
                    push["wechat_webhook"] = str(body.get("wechat_webhook") or "").strip()
                _write_config(cfg)
                self._send(*_json_response({"ok": True, "message": "推送配置已保存"}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/push-config/test":
            try:
                from fund_utils import send_wechat, send_mail
                from config import get_secret
                _tests: list[dict] = []
                # 邮件测试：配置存在则实际发送一封
                _smtp_ok = bool(get_secret("QQ_EMAIL") and get_secret("QQ_MAIL_AUTH"))
                if _smtp_ok:
                    try:
                        send_mail("基金监控测试", "这是一条测试推送，用于验证收件邮箱配置。收到即表示邮件推送正常。")
                        _tests.append({"channel": "mail", "ok": True, "note": "已触发发送，请检查收件邮箱"})
                    except Exception as _e:
                        _tests.append({"channel": "mail", "ok": False, "error": str(_e)})
                else:
                    _tests.append({"channel": "mail", "ok": False, "error": "SMTP 未配置(QQ_EMAIL/QQ_MAIL_AUTH)"})
                # 微信测试：webhook 存在则实际发送
                _wc_ok = send_wechat("基金监控测试：微信推送配置验证成功 🎉")
                _tests.append({"channel": "wechat", "ok": _wc_ok,
                               "error": "" if _wc_ok else "webhook 未配置或推送失败"})
                self._send(*_json_response({"ok": True, "results": _tests}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/recommend-config":
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as _fcfg:
                    cfg = json.load(_fcfg)
                rec = cfg.setdefault("recommend", {})
                rec.update({
                    "top_n": int(body.get("top_n", rec.get("top_n", 200))),
                    "filter_conditions": body.get("filter_conditions", rec.get("filter_conditions", [])),
                    "show_top": int(body.get("show_top", rec.get("show_top", 20))),
                    "skip_missing_perf": bool(body.get("skip_missing_perf", rec.get("skip_missing_perf", False))),
                    "skip_limited": bool(body.get("skip_limited", rec.get("skip_limited", False))),
                    "rank_sort": str(body.get("rank_sort", rec.get("rank_sort", "1n"))),
                })
                _write_config(cfg)
                self._send(*_json_response({"ok": True, "message": "推荐配置已更新"}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/recommend/stop":
            try:
                _killed = 0
                with _proc_lock:
                    if _recommend_state["proc"] and _recommend_state["proc"].poll() is None:
                        _recommend_state["proc"].terminate()
                        _recommend_state["proc"] = None
                        _killed += 1
                # 终止所有 fund_recommend 进程（含孤儿/重复实例），取消更彻底
                for _pid in _find_recommend_pids():
                    _kill_pid(_pid)
                    _killed += 1
                clear_heartbeat("fund_recommend")
                if _killed:
                    self._send(*_json_response({"ok": True, "message": "推荐任务已取消"}))
                    log.info("用户取消推荐任务")
                else:
                    self._send(*_json_response({"ok": False, "error": "当前没有正在运行的推荐任务"}, 404))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/recommend":
            try:
                # 防重复强化：扫描实际运行的推荐进程（含孤儿/重复实例），有则拒绝
                if _find_recommend_pids():
                    self._send(*_json_response({"ok": False, "error": "推荐任务正在运行中"}))
                    return
                with _proc_lock:
                    if _recommend_state["proc"] and _recommend_state["proc"].poll() is None:
                        # 二次检查：心跳是否长时间未更新（说明进程可能真的挂死）
                        # 用心跳文件 mtime 判断，而不是 progress==total（初筛/排行阶段 progress 本来就等于 total，会误判误杀）
                        _hb_age = heartbeat_age("fund_recommend")
                        if _hb_age > 600:
                            log.warning("推荐心跳 %.0fs 未更新，判定进程挂死(PID=%s)，强制清理", _hb_age, _recommend_state['proc'].pid)
                            try: _recommend_state["proc"].kill()
                            except Exception: pass
                            _recommend_state["proc"] = None
                            clear_heartbeat("fund_recommend")
                        else:
                            self._send(*_json_response({"ok": False, "error": "推荐任务正在运行中"}))
                            return
                # 跨 server 重启的孤儿进程检测：心跳新鲜且未完成 → 有其它 server 启动的推荐在跑
                _hb2 = read_heartbeat("fund_recommend")
                if _hb2 and _hb2.get("phase") not in ("完成", "失败") and heartbeat_age("fund_recommend") < 600:
                    self._send(*_json_response({"ok": False, "error": "推荐任务正在运行中"}))
                    return
                if _spawn_recommend():
                    _minfo = _recommend_mode_info()
                    self._send(*_json_response({"ok": True, "message": "推荐任务已启动", **_minfo}))
                else:
                    self._send(*_json_response({"ok": False, "error": "推荐任务启动失败"}, 500))
            except Exception as e:
                log.error("/api/recommend 异常", exc_info=True)
                import traceback; traceback.print_exc()
                clear_heartbeat("fund_recommend")
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/task/start":
            task_id = body.get("task_id", "")
            if task_id not in _task_scripts:
                self._send(*_json_response({"ok": False, "error": f"未知任务: {task_id}"}, 400))
                return
            if _spawn_task(task_id):
                self._send(*_json_response({"ok": True, "message": f"任务 {task_id} 已启动"}))
            else:
                self._send(*_json_response({"ok": False, "error": f"启动任务 {task_id} 失败"}, 500))
            return

        if self.path == "/api/task/stop":
            task_id = body.get("task_id", "")
            if task_id not in _task_scripts:
                self._send(*_json_response({"ok": False, "error": f"未知任务: {task_id}"}, 400))
                return
            if _stop_task(task_id):
                self._send(*_json_response({"ok": True, "message": f"任务 {task_id} 已停止"}))
            else:
                self._send(*_json_response({"ok": False, "error": f"任务 {task_id} 未在运行"}, 404))
            return

        if self.path == "/api/dims-presets":
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    cfg = json.load(f)
                action = body.get("action")
                name = (body.get("name") or "").strip()
                presets = cfg.setdefault("scoring_presets", {})
                if not presets:
                    _init_builtin_presets(cfg)
                    presets = cfg["scoring_presets"]
                if action == "save":
                    if name == "系统默认":
                        self._send(*_json_response({"ok": False, "error": "系统默认预设不可覆盖"}, 400))
                        return
                    if name not in presets:
                        self._send(*_json_response({"ok": False, "error": f"预设「{name}」不存在"}, 404))
                        return
                    presets[name] = {"dims": cfg["scoring"]["dims"]}
                elif action == "save_as":
                    if not name:
                        self._send(*_json_response({"ok": False, "error": "预设名称不能为空"}, 400))
                        return
                    if name in presets:
                        self._send(*_json_response({"ok": False, "error": f"预设「{name}」已存在"}, 400))
                        return
                    if len(presets) >= 20:
                        self._send(*_json_response({"ok": False, "error": "预设数量已达上限（20）"}, 400))
                        return
                    presets[name] = {"dims": cfg["scoring"]["dims"]}
                elif action == "delete":
                    if name == "系统默认":
                        self._send(*_json_response({"ok": False, "error": "系统默认预设不可删除"}, 400))
                        return
                    if name not in presets:
                        self._send(*_json_response({"ok": False, "error": f"预设「{name}」不存在"}, 404))
                        return
                    del presets[name]
                elif action:
                    self._send(*_json_response({"ok": False, "error": "未知操作"}, 400))
                    return
                if action in ("save", "save_as"):
                    cfg.setdefault("scoring", {})["current_preset"] = name
                _write_config(cfg)
                current = cfg.get("scoring", {}).get("current_preset", "系统默认")
                self._send(*_json_response({"ok": True, "presets": presets, "current": current}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/holdings-col-order":
            """保存持仓表格列顺序"""
            try:
                order = body.get("order", [])
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    cfg = json.load(f)
                cfg["holdings_col_order"] = order
                _write_config(cfg)
                self._send(*_json_response({"ok": True}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/prefs":
            """保存用户偏好设置"""
            try:
                prefs = body.get("prefs", {})
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    cfg = json.load(f)
                cfg["user_prefs"] = prefs
                _write_config(cfg)
                self._send(*_json_response({"ok": True}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/holdings-dims/save":
            """保存持仓评分维度配置"""
            try:
                dims = body.get("dims")
                if not dims:
                    self._send(*_json_response({"ok": False, "error": "缺少dims参数"}, 400))
                    return
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    cfg = json.load(f)
                cfg.setdefault("holdings_scoring", {})["dims"] = dims
                _write_config(cfg)
                globals()["_HLD_DIMS_CACHE"] = None
                self._send(*_json_response({"ok": True}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/holdings-dims/reset":
            """重置持仓评分维度到默认"""
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    cfg = json.load(f)
                cfg.setdefault("holdings_scoring", {}).pop("dims", None)
                _write_config(cfg)
                globals()["_HLD_DIMS_CACHE"] = None
                self._send(*_json_response({"ok": True}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        if self.path == "/api/holdings-dims/calibrate":
            """自动校准持仓评分曲线"""
            try:
                code = body.get("code")
                if not code:
                    self._send(*_json_response({"ok": False, "error": "缺少code参数"}, 400))
                    return
                from fund_watch import _parse_holdings
                from fund_utils import fetch, _retry_fetch
                holds = _parse_holdings(code) or []
                # 去重
                _seen = set()
                _deduped = []
                for h in holds:
                    c = h.get("c", "")
                    if c and c not in _seen:
                        _seen.add(c)
                        _deduped.append(h)
                holds = _deduped
                if not holds:
                    self._send(*_json_response({"ok": False, "error": "无持仓数据"}, 400))
                    return
                codes_str = ",".join((h.get("m","sz")+h["c"]) for h in holds)
                try:
                    raw = _retry_fetch(api_url("tencent_realtime", code=codes_str))
                    for line in raw.strip().split(";"):
                        if not line: continue
                        parts = line.split("~")
                        if len(parts) > 67:
                            code_r = parts[2]; price = float(parts[3]) if parts[3] else 0
                            for h in holds:
                                if h["c"] == code_r:
                                    h["price"] = price
                                    h["mkt_cap"] = float(parts[45]) if len(parts)>45 and parts[45] else None
                                    h["pe"] = float(parts[39]) if len(parts)>39 and parts[39] else None
                                    h["pb"] = float(parts[46]) if len(parts)>46 and parts[46] else None
                                    h["turnover"] = float(parts[38]) if len(parts)>38 and parts[38] else None
                                    h["vol_ratio"] = float(parts[49]) if len(parts)>49 and parts[49] else None
                                    h["float_mkt_cap"] = float(parts[44]) if len(parts)>44 and parts[44] else None
                                    h["wk_high"] = float(parts[67]) if len(parts)>67 and parts[67] else None
                                    h["wk_low"] = float(parts[68]) if len(parts)>68 and parts[68] else None
                                    h["amplitude"] = float(parts[43]) if len(parts)>43 and parts[43] else None
                                    h["open"] = float(parts[5]) if len(parts)>5 and parts[5] else None
                                    wk_high = h.get("wk_high"); wk_low = h.get("wk_low")
                                    if wk_high and wk_low and wk_high > wk_low and price:
                                        h["wk_position"] = round((price - wk_low) / (wk_high - wk_low) * 100, 1)
                                    break
                except: pass
                import urllib.request as _cal_ur, re as _cal_re
                _cal_cache = globals().setdefault("_f10_cache", {})
                _cal_now = time.time()
                for h in holds:
                    sc = h.get("c", "")
                    if not sc or not h.get("mkt_cap"): continue
                    ck = f"fgl_{sc}"; cached = _cal_cache.get(ck)
                    if cached and _cal_now - cached[0] < 86400:
                        fgl_html = cached[1]
                    else:
                        try:
                            fgl_url = f"https://vip.stock.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine/stockid/{sc}/displaytype/4.phtml"
                            fgl_req = _cal_ur.Request(fgl_url, headers={"User-Agent": "Mozilla/5.0"})
                            with _cal_ur.urlopen(fgl_req, timeout=10) as fgl_r:
                                fgl_html = fgl_r.read().decode("gbk", errors="ignore")
                            _cal_cache[ck] = (_cal_now, fgl_html)
                        except: continue
                    fgl_rows = _cal_re.findall(r'<tr[^>]*><td[^>]*>(.*?)</td>\s*<td[^>]*>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>', fgl_html, _cal_re.DOTALL)
                    fin = {}
                    for nr, vl, _ in fgl_rows:
                        nc = _cal_re.sub(r'<[^>]+>', '', nr).strip()
                        try: fin[nc] = float(vl.strip()) if vl.strip() not in ["","--"] else None
                        except: pass
                    def _fg(*ks):
                        for k in ks:
                            for fk, fv in fin.items():
                                if k in fk and fv is not None: return fv
                        return None
                    roe = _fg("净资产收益率")
                    if roe: h["roe"] = round(roe, 2)
                    opm = _fg("营业利润率")
                    if opm: h["op_margin"] = round(opm, 2)
                    rg = _fg("主营业务收入增长率","营业收入增长率")
                    if rg: h["rev_growth"] = round(rg, 2)
                    dr = _fg("资产负债率")
                    if dr: h["debt_ratio"] = round(dr, 2)
                    cf = _fg("每股经营性现金流")
                    if cf: h["cf_ps"] = round(cf, 4)
                    nav = _fg("每股净资产")
                    if nav: h["nav_ps"] = round(nav, 2)
                    gm = _fg("销售毛利率")
                    if gm: h["gross_margin"] = round(gm, 2)
                    qr = _fg("速动比率")
                    if qr: h["quick_ratio"] = round(qr, 2)
                    npm = _fg("销售净利率")
                    if npm: h["net_profit_margin"] = round(npm, 2)
                for h in holds:
                    sc = h.get("c",""); mk = h.get("m","sz")
                    if not sc or mk == "hk": continue
                    ck = f"kline_{sc}"; cached = _cal_cache.get(ck)
                    if cached and len(cached[1] or []) >= 2:
                        kline = cached[1]
                    else:
                        try:
                            kl_url = f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={mk}{sc}&scale=240&ma=no&datalen=1023"
                            kl_req = _cal_ur.Request(kl_url, headers={"User-Agent": "Mozilla/5.0"})
                            with _cal_ur.urlopen(kl_req, timeout=10) as kl_r:
                                kline = json.loads(kl_r.read().decode())
                            _cal_cache[ck] = (_cal_now, kline)
                        except: continue
                    if not kline or len(kline) < 2: continue
                    closes = [float(p["close"]) for p in kline]
                    lc = closes[-1]
                    for days, key in [(22,"ret_1m"),(66,"ret_3m"),(126,"ret_6m"),(252,"ret_1y")]:
                        if len(closes) >= days+1: h[key] = round((lc-closes[-(days+1)])/closes[-(days+1)]*100, 2)
                    for pdays, key in [(252,"mdd_1y"),(504,"mdd_2y")]:
                        if len(closes) >= pdays:
                            pc = closes[-pdays:]; pk = pc[0]; md = 0
                            for c in pc:
                                if c > pk: pk = c
                                dd = (pk-c)/pk*100
                                if dd > md: md = dd
                            h[key] = round(md, 2)
                hld_dims = _load_hld_dims()
                sample_map = {d["key"]: [] for d in hld_dims}
                for d in hld_dims:
                    for h in holds:
                        v = h.get(d["key"])
                        if v is not None:
                            sample_map[d["key"]].append(v)
                new_dims = []
                for d in hld_dims:
                    # 锁定维度跳过校准，使用绝对标准曲线
                    if d.get("locked"):
                        new_dims.append(dict(d))
                        continue
                    samples = sample_map.get(d["key"], [])
                    if len(samples) < 3:
                        new_dims.append(dict(d))
                        continue
                    samples.sort()
                    n = len(samples)
                    pcts = [0, 20, 40, 60, 80, 100]
                    pts = []
                    for pi, pc in enumerate(pcts):
                        idx = int(n * pc / 100)
                        if idx >= n: idx = n - 1
                        x = round(samples[idx], 2)
                        y = round(pi * 20, 0)
                        pts.append([x, y])
                    unique = [pts[0]]
                    for p in pts[1:]:
                        if p[0] != unique[-1][0]:
                            unique.append(p)
                    if len(unique) < 2:
                        unique = [[0,0],[100,100]]
                    is_lower = d["key"] in ("debt_ratio", "mdd_1y", "wk_position", "pe")
                    curve = unique
                    data_range = curve[-1][0] - curve[0][0] if len(curve) >= 2 else 10
                    extend = max(round(data_range * 0.3, 2), round(abs(curve[0][0]) * 0.15, 2), 3)
                    if not is_lower and len(curve) >= 2 and curve[0][1] < 10:
                        bump = min(10, max(5, curve[1][1] / 2))
                        new_left = round(curve[0][0] - extend, 2)
                        curve.insert(0, [new_left, 0])
                        if len(curve) >= 3 and curve[2][1] > bump:
                            curve[1][1] = round(bump)
                    elif is_lower and len(curve) >= 2 and curve[-1][1] < 10:
                        bump = min(10, max(5, curve[-2][1] / 2))
                        new_right = round(curve[-1][0] + extend, 2)
                        curve.append([new_right, 0])
                        if len(curve) >= 3 and curve[-3][1] > bump:
                            curve[-2][1] = round(bump)
                    new_dims.append(dict(d, curve=curve))
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    cfg = json.load(f)
                cfg.setdefault("holdings_scoring", {})["dims"] = new_dims
                _write_config(cfg)
                globals()["_HLD_DIMS_CACHE"] = None
                self._send(*_json_response({"ok": True, "dims": new_dims, "message": f"基于{len(holds)}只持仓数据校准完成"}))
            except Exception as e:
                self._send(*_json_response({"ok": False, "error": str(e)}, 500))
            return

        self._send(*_json_response({"ok": False, "error": "未知接口"}, 404))


# ── 内置预设 ────────────────────────────────────
_BUILTIN_PRESETS = {
    "系统默认": {
        "dims": [
            {"name":"近3月收益","key":"m3","weight":0.12,"enabled":True,"desc":"近三个月涨跌幅，中期趋势","curve":{"points":[[0,0],[30,50],[60,80],[90,100]]},"category":"perf"},
            {"name":"近1月收益","key":"m1","weight":0.15,"enabled":True,"desc":"近一个月涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[15,50],[30,80],[45,100]]},"category":"perf"},
            {"name":"近1年收益","key":"y1","weight":0.09,"enabled":True,"desc":"最近一年的表现，反映基金近期赚钱能力","curve":{"points":[[0,0],[50,50],[100,80],[150,100]]},"category":"perf"},
            {"name":"近一周收益","key":"f5","weight":0.03,"enabled":True,"desc":"近五个交易日涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[5,40],[10,60],[15,80],[20,100]]},"category":"perf"},
            {"name":"近6月收益","key":"sy6","weight":0.06,"enabled":True,"desc":"近六个月表现，补充近1年的中短期维度","curve":{"points":[[0,10],[20,50],[50,75],[100,100]]},"category":"perf"},
            {"name":"近2年收益","key":"sy2","weight":0.05,"enabled":True,"desc":"近两年精确收益，填补中期维度","curve":{"points":[[0,0],[30,20],[60,40],[100,70],[200,100]]},"category":"perf"},
            {"name":"近3年收益","key":"sy3","weight":0.07,"enabled":True,"desc":"近3个自然年净值复利收益（约728个交易日），看穿越牛熊能力","curve":{"points":[[0,0],[50,20],[100,40],[150,70],[300,100]]},"category":"perf"},
            {"name":"年化收益率","key":"annual_return","weight":0.04,"enabled":True,"desc":"基金成立以来年化回报","curve":{"points":[[0,0],[10,20],[20,50],[30,80],[60,100]]},"category":"perf"},
            {"name":"最大回撤","key":"max_dd","weight":0.10,"enabled":True,"desc":"历史最大跌幅","curve":{"points":[[0,90],[16.67,90],[20,86],[50,50],[75,20],[91.67,0]]},"category":"risk"},
            {"name":"波动率","key":"volatility","weight":0.03,"enabled":True,"desc":"年化波动率，衡量基金震荡幅度","curve":{"points":[[10,100],[20,80],[40,40],[60,0]]},"category":"risk"},
            {"name":"最大连跌天数","key":"max_loss_days","weight":0.02,"enabled":True,"desc":"历史最长连续下跌天数","curve":{"points":[[3,100],[7,80],[15,40],[30,0]]},"category":"risk"},
            {"name":"夏普比率","key":"sharpe","weight":0.06,"enabled":True,"desc":"每承受 1 份波动能换来多少额外收益","curve":{"points":[[0,0],[0.5,30],[1,70],[1.5,100]]},"category":"quality"},
            {"name":"索提诺比率","key":"sortino","weight":0.06,"enabled":True,"desc":"只考虑下跌波动，更贴近真实风险感受","curve":{"points":[[0,0],[0.5,20],[1,60],[2,100]]},"category":"quality"},
            {"name":"盈亏比","key":"profit_ratio","weight":0.07,"enabled":True,"desc":"平均盈利÷平均亏损，>1说明赚比亏多","curve":{"points":[[0,0],[1,20],[2,100]]},"category":"quality"},
            {"name":"上行胜率","key":"win_rate","weight":0.07,"enabled":True,"desc":"赚钱天数占总交易天数的比例","curve":{"points":[[30,10],[50,40],[70,100]]},"category":"quality"},
            {"name":"修复系数","key":"recovery","weight":0.04,"enabled":True,"desc":"总收益÷最大回撤，衡量跌下去能不能涨回来","curve":{"points":[[0,0],[5,20],[20,60],[50,100]]},"category":"quality"},
            {"name":"卡玛比率","key":"calmar","weight":0.03,"enabled":True,"desc":"年化收益/最大回撤，衡量收益/风险比","curve":{"points":[[0,0],[0.3,20],[1,60],[3,100]]},"category":"quality"},
            {"name":"费率","key":"rate","weight":0.03,"enabled":True,"desc":"申购费越低越好","curve":{"points":[[0,100],[0.15,80],[0.5,40],[1.5,0]]},"category":"other"},
            {"name":"基金规模","key":"scale","weight":0.02,"enabled":True,"desc":"1~50亿最理想，太小不灵活、太大难操作","curve":{"points":[[0,0],[1,70],[20,100],[50,70],[100,30]]},"category":"other"},
            {"name":"机构持有比例","key":"institutional","weight":0.02,"enabled":True,"desc":"专业机构认可度，小幅参考","curve":{"points":[[5,10],[30,50],[60,90]]},"category":"other"},
        ]
    },
    "进攻型": {
        "dims": [
            {"name":"近1年收益","key":"y1","weight":0.20,"enabled":True,"desc":"最近一年的表现，反映基金近期赚钱能力","curve":{"points":[[0,0],[50,50],[100,80],[150,100]]},"category":"perf"},
            {"name":"近3月收益","key":"m3","weight":0.15,"enabled":True,"desc":"近三个月涨跌幅，中期趋势","curve":{"points":[[0,0],[30,50],[60,80],[90,100]]},"category":"perf"},
            {"name":"夏普比率","key":"sharpe","weight":0.12,"enabled":True,"desc":"每承受 1 份波动能换来多少额外收益","curve":{"points":[[0,0],[0.5,30],[1,70],[1.5,100]]},"category":"quality"},
            {"name":"盈亏比","key":"profit_ratio","weight":0.10,"enabled":True,"desc":"平均盈利÷平均亏损，>1说明赚比亏多","curve":{"points":[[0,0],[1,20],[2,100]]},"category":"quality"},
            {"name":"年化收益率","key":"annual_return","weight":0.10,"enabled":True,"desc":"基金成立以来年化回报","curve":{"points":[[0,0],[10,20],[20,50],[30,80],[60,100]]},"category":"perf"},
            {"name":"近1月收益","key":"m1","weight":0.08,"enabled":True,"desc":"近一个月涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[15,50],[30,80],[45,100]]},"category":"perf"},
            {"name":"近6月收益","key":"sy6","weight":0.06,"enabled":True,"desc":"近六个月表现，补充近1年的中短期维度","curve":{"points":[[0,10],[20,50],[50,75],[100,100]]},"category":"perf"},
            {"name":"近2年收益","key":"sy2","weight":0.05,"enabled":True,"desc":"近两年精确收益，填补中期维度","curve":{"points":[[0,0],[30,20],[60,40],[100,70],[200,100]]},"category":"perf"},
            {"name":"索提诺比率","key":"sortino","weight":0.05,"enabled":True,"desc":"只考虑下跌波动，更贴近真实风险感受","curve":{"points":[[0,0],[0.5,20],[1,60],[2,100]]},"category":"quality"},
            {"name":"基金规模","key":"scale","weight":0.03,"enabled":True,"desc":"1~50亿最理想，太小不灵活、太大难操作","curve":{"points":[[0,0],[1,70],[20,100],[50,70],[100,30]]},"category":"other"},
            {"name":"机构持有比例","key":"institutional","weight":0.03,"enabled":True,"desc":"专业机构认可度，小幅参考","curve":{"points":[[5,10],[30,50],[60,90]]},"category":"other"},
            {"name":"费率","key":"rate","weight":0.03,"enabled":True,"desc":"申购费越低越好","curve":{"points":[[0,100],[0.15,80],[0.5,40],[1.5,0]]},"category":"other"},
        ]
    },
    "防守型": {
        "dims": [
            {"name":"最大回撤","key":"max_dd","weight":0.20,"enabled":True,"desc":"历史最大跌幅","curve":{"points":[[0,90],[16.67,90],[20,86],[50,50],[75,20],[91.67,0]]},"category":"risk"},
            {"name":"波动率","key":"volatility","weight":0.15,"enabled":True,"desc":"年化波动率，衡量基金震荡幅度","curve":{"points":[[10,100],[20,80],[40,40],[60,0]]},"category":"risk"},
            {"name":"卡玛比率","key":"calmar","weight":0.12,"enabled":True,"desc":"年化收益/最大回撤，衡量收益/风险比","curve":{"points":[[0,0],[0.3,20],[1,60],[3,100]]},"category":"quality"},
            {"name":"最大连跌天数","key":"max_loss_days","weight":0.10,"enabled":True,"desc":"历史最长连续下跌天数","curve":{"points":[[3,100],[7,80],[15,40],[30,0]]},"category":"risk"},
            {"name":"索提诺比率","key":"sortino","weight":0.10,"enabled":True,"desc":"只考虑下跌波动，更贴近真实风险感受","curve":{"points":[[0,0],[0.5,20],[1,60],[2,100]]},"category":"quality"},
            {"name":"修复系数","key":"recovery","weight":0.08,"enabled":True,"desc":"总收益÷最大回撤，衡量跌下去能不能涨回来","curve":{"points":[[0,0],[5,20],[20,60],[50,100]]},"category":"quality"},
            {"name":"上行胜率","key":"win_rate","weight":0.06,"enabled":True,"desc":"赚钱天数占总交易天数的比例","curve":{"points":[[30,10],[50,40],[70,100]]},"category":"quality"},
            {"name":"年化收益率","key":"annual_return","weight":0.05,"enabled":True,"desc":"基金成立以来年化回报","curve":{"points":[[0,0],[10,20],[20,50],[30,80],[60,100]]},"category":"perf"},
            {"name":"近1月收益","key":"m1","weight":0.05,"enabled":True,"desc":"近一个月涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[15,50],[30,80],[45,100]]},"category":"perf"},
            {"name":"费率","key":"rate","weight":0.04,"enabled":True,"desc":"申购费越低越好","curve":{"points":[[0,100],[0.15,80],[0.5,40],[1.5,0]]},"category":"other"},
            {"name":"基金规模","key":"scale","weight":0.03,"enabled":True,"desc":"1~50亿最理想，太小不灵活、太大难操作","curve":{"points":[[0,0],[1,70],[20,100],[50,70],[100,30]]},"category":"other"},
            {"name":"机构持有比例","key":"institutional","weight":0.02,"enabled":True,"desc":"专业机构认可度，小幅参考","curve":{"points":[[5,10],[30,50],[60,90]]},"category":"other"},
        ]
    },
    "短炒型": {
        "dims": [
            {"name":"近一周收益","key":"f5","weight":0.25,"enabled":True,"desc":"近五个交易日涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[5,40],[10,60],[15,80],[20,100]]},"category":"perf"},
            {"name":"近1月收益","key":"m1","weight":0.20,"enabled":True,"desc":"近一个月涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[15,50],[30,80],[45,100]]},"category":"perf"},
            {"name":"近3月收益","key":"m3","weight":0.15,"enabled":True,"desc":"近三个月涨跌幅，中期趋势","curve":{"points":[[0,0],[30,50],[60,80],[90,100]]},"category":"perf"},
            {"name":"上行胜率","key":"win_rate","weight":0.10,"enabled":True,"desc":"赚钱天数占总交易天数的比例","curve":{"points":[[30,10],[50,40],[70,100]]},"category":"quality"},
            {"name":"修复系数","key":"recovery","weight":0.08,"enabled":True,"desc":"总收益÷最大回撤，衡量跌下去能不能涨回来","curve":{"points":[[0,0],[5,20],[20,60],[50,100]]},"category":"quality"},
            {"name":"盈亏比","key":"profit_ratio","weight":0.06,"enabled":True,"desc":"平均盈利÷平均亏损，>1说明赚比亏多","curve":{"points":[[0,0],[1,20],[2,100]]},"category":"quality"},
            {"name":"夏普比率","key":"sharpe","weight":0.05,"enabled":True,"desc":"每承受 1 份波动能换来多少额外收益","curve":{"points":[[0,0],[0.5,30],[1,70],[1.5,100]]},"category":"quality"},
            {"name":"最大回撤","key":"max_dd","weight":0.05,"enabled":True,"desc":"历史最大跌幅","curve":{"points":[[0,90],[16.67,90],[20,86],[50,50],[75,20],[91.67,0]]},"category":"risk"},
            {"name":"费率","key":"rate","weight":0.03,"enabled":True,"desc":"申购费越低越好","curve":{"points":[[0,100],[0.15,80],[0.5,40],[1.5,0]]},"category":"other"},
            {"name":"基金规模","key":"scale","weight":0.03,"enabled":True,"desc":"1~50亿最理想，太小不灵活、太大难操作","curve":{"points":[[0,0],[1,70],[20,100],[50,70],[100,30]]},"category":"other"},
        ]
    },
    "📈 短线进攻 A": {
        "dims": [
            {"name":"近一周收益","key":"f5","weight":0.25,"enabled":True,"desc":"近五个交易日涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[5,40],[10,60],[15,80],[20,100]]},"category":"perf"},
            {"name":"近1月收益","key":"m1","weight":0.20,"enabled":True,"desc":"近一个月涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[15,50],[30,80],[45,100]]},"category":"perf"},
            {"name":"当日涨跌","key":"td","weight":0.15,"enabled":True,"desc":"当日实时涨跌幅，捕捉盘中动量","curve":{"points":[[-5,0],[-2,40],[0,60],[2,80],[5,100]]},"category":"perf"},
            {"name":"近3月收益","key":"m3","weight":0.15,"enabled":True,"desc":"近三个月涨跌幅，中期趋势","curve":{"points":[[0,0],[30,50],[60,80],[90,100]]},"category":"perf"},
            {"name":"上行胜率","key":"win_rate","weight":0.10,"enabled":True,"desc":"赚钱天数占总交易天数的比例","curve":{"points":[[30,10],[50,40],[70,100]]},"category":"quality"},
            {"name":"盈亏比","key":"profit_ratio","weight":0.10,"enabled":True,"desc":"平均盈利÷平均亏损，>1说明赚比亏多","curve":{"points":[[0,0],[1,20],[2,100]]},"category":"quality"},
            {"name":"近6月收益","key":"sy6","weight":0.05,"enabled":True,"desc":"近六个月表现，补充中短期维度","curve":{"points":[[0,10],[20,50],[50,75],[100,100]]},"category":"perf"},
        ]
    },
    "🛡️ 短线平衡 B": {
        "dims": [
            {"name":"近1月收益","key":"m1","weight":0.20,"enabled":True,"desc":"近一个月涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[15,50],[30,80],[45,100]]},"category":"perf"},
            {"name":"近一周收益","key":"f5","weight":0.15,"enabled":True,"desc":"近五个交易日涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[5,40],[10,60],[15,80],[20,100]]},"category":"perf"},
            {"name":"近3月收益","key":"m3","weight":0.15,"enabled":True,"desc":"近三个月涨跌幅，中期趋势","curve":{"points":[[0,0],[30,50],[60,80],[90,100]]},"category":"perf"},
            {"name":"当日涨跌","key":"td","weight":0.10,"enabled":True,"desc":"当日实时涨跌幅，捕捉盘中动量","curve":{"points":[[-5,0],[-2,40],[0,60],[2,80],[5,100]]},"category":"perf"},
            {"name":"近6月收益","key":"sy6","weight":0.10,"enabled":True,"desc":"近六个月表现，补充中短期维度","curve":{"points":[[0,10],[20,50],[50,75],[100,100]]},"category":"perf"},
            {"name":"上行胜率","key":"win_rate","weight":0.10,"enabled":True,"desc":"赚钱天数占总交易天数的比例","curve":{"points":[[30,10],[50,40],[70,100]]},"category":"quality"},
            {"name":"盈亏比","key":"profit_ratio","weight":0.10,"enabled":True,"desc":"平均盈利÷平均亏损，>1说明赚比亏多","curve":{"points":[[0,0],[1,20],[2,100]]},"category":"quality"},
            {"name":"最大回撤","key":"max_dd","weight":0.05,"enabled":True,"desc":"历史最大跌幅","curve":{"points":[[0,90],[16.67,90],[20,86],[50,50],[75,20],[91.67,0]]},"category":"risk"},
            {"name":"基金规模","key":"scale","weight":0.05,"enabled":True,"desc":"1~50亿最理想，太小不灵活、太大难操作","curve":{"points":[[0,0],[1,70],[20,100],[50,70],[100,30]]},"category":"other"},
        ]
    },
    "⚡ 激进理性 C": {
        "dims": [
            {"name":"近1月收益","key":"m1","weight":0.20,"enabled":True,"desc":"近一个月涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[15,50],[30,80],[45,100]]},"category":"perf"},
            {"name":"近一周收益","key":"f5","weight":0.15,"enabled":True,"desc":"近五个交易日涨跌幅，捕捉短期动量","curve":{"points":[[0,0],[5,40],[10,60],[15,80],[20,100]]},"category":"perf"},
            {"name":"近3月收益","key":"m3","weight":0.15,"enabled":True,"desc":"近三个月涨跌幅，中期趋势","curve":{"points":[[0,0],[30,50],[60,80],[90,100]]},"category":"perf"},
            {"name":"盈亏比","key":"profit_ratio","weight":0.15,"enabled":True,"desc":"平均盈利÷平均亏损，>1说明赚比亏多","curve":{"points":[[0,0],[1,20],[2,100]]},"category":"quality"},
            {"name":"当日涨跌","key":"td","weight":0.10,"enabled":True,"desc":"当日实时涨跌幅，捕捉盘中动量","curve":{"points":[[-5,0],[-2,40],[0,60],[2,80],[5,100]]},"category":"perf"},
            {"name":"最大回撤","key":"max_dd","weight":0.10,"enabled":True,"desc":"历史最大跌幅","curve":{"points":[[0,90],[16.67,90],[20,86],[50,50],[75,20],[91.67,0]]},"category":"risk"},
            {"name":"上行胜率","key":"win_rate","weight":0.10,"enabled":True,"desc":"赚钱天数占总交易天数的比例","curve":{"points":[[30,10],[50,40],[70,100]]},"category":"quality"},
            {"name":"近6月收益","key":"sy6","weight":0.05,"enabled":True,"desc":"近六个月表现，补充中短期维度","curve":{"points":[[0,10],[20,50],[50,75],[100,100]]},"category":"perf"},
        ]
    },
}


_HLD_DEFAULT_DIMS = [
    {"key":"roe","name":"ROE","w":10,"curve":[[0,0],[5,20],[10,40],[15,60],[20,80],[30,100]],"locked":True},
    {"key":"main_biz_margin","name":"主营利润率","w":8,"curve":[[0,0],[10,10],[20,30],[40,60],[60,80],[80,100]]},
    {"key":"net_profit_margin","name":"销售净利率","w":6,"curve":[[0,0],[3,15],[8,40],[15,65],[25,85],[40,100]],"locked":True},
    {"key":"cost_profit_margin","name":"成本费用利润率","w":4,"curve":[[0,0],[20,15],[50,35],[100,60],[150,80],[300,100]]},
    {"key":"debt_ratio","name":"资产负债率","w":10,"curve":[[0,90],[20,85],[40,70],[60,50],[80,20],[95,0]],"locked":True},
    {"key":"rev_growth","name":"营收增长","w":6,"curve":[[-20,0],[0,30],[10,50],[30,75],[60,90],[100,100]]},
    {"key":"net_profit_growth","name":"净利润增长率","w":6,"curve":[[-50,0],[-20,15],[0,35],[15,60],[30,80],[60,100]]},
    {"key":"quick_ratio","name":"速动比率","w":6,"curve":[[0,0],[0.3,20],[0.6,40],[1,65],[1.5,85],[3,100]],"locked":True},
    {"key":"cf_ps","name":"每股现金流","w":3,"curve":[[-2,0],[0,25],[0.5,50],[1,70],[3,90],[5,100]]},
    {"key":"cashflow_to_profit","name":"现金流/净利润","w":4,"curve":[[-2,0],[0,10],[0.3,30],[0.5,50],[1,70],[2,85],[5,100]]},
    {"key":"mdd_1y","name":"1年回撤","w":8,"curve":[[0,100],[10,85],[20,65],[30,40],[50,15],[70,0]],"locked":True},
    {"key":"ret_1m","name":"近1月收益","w":5,"curve":[[-30,0],[-10,15],[0,35],[10,65],[20,85],[30,100]]},
    {"key":"ret_3m","name":"近3月收益","w":4,"curve":[[-40,0],[-15,15],[0,35],[15,60],[30,80],[60,100]]},
    {"key":"ret_1y","name":"近1年收益","w":6,"curve":[[-50,0],[-20,15],[0,35],[20,60],[50,85],[100,100]]},
    {"key":"pe","name":"PE","w":4,"curve":[[0,90],[10,70],[20,50],[40,30],[60,15],[80,5]],"locked":True},
    {"key":"pb","name":"市净率PB","w":4,"curve":[[0,90],[1,70],[3,50],[5,35],[10,20],[20,5]]},
    {"key":"wk_position","name":"52周位置","w":2,"curve":[[0,90],[20,70],[50,50],[70,30],[90,15],[100,5]]},
    {"key":"roa","name":"总资产利润率","w":5,"curve":[[0,0],[2,10],[5,30],[10,60],[15,80],[20,100]]},
]

_HLD_DIMS_CACHE: list | None = None

def _load_hld_dims() -> list:
    global _HLD_DIMS_CACHE
    if _HLD_DIMS_CACHE is not None:
        return _HLD_DIMS_CACHE
    # 直接从文件读取（绕过可能过时的 CFG 缓存）
    try:
        with open(_CONFIG_PATH, encoding="utf-8") as _f:
            _cfg = json.load(_f)
        raw = _cfg.get("holdings_scoring", {}).get("dims")
        if raw:
            # 为已保存的配置补充 locked 标记
            _locked_map = {"roe":1,"debt_ratio":1,"quick_ratio":1,"mdd_1y":1,"pe":1,"net_profit_margin":1}
            for d in raw:
                if d.get("key") in _locked_map:
                    d["locked"] = True
            _HLD_DIMS_CACHE = raw
            return _HLD_DIMS_CACHE
    except Exception:
        pass
    _HLD_DIMS_CACHE = _HLD_DEFAULT_DIMS
    return _HLD_DIMS_CACHE


def _hld_score(val, curve):
    if val is None or not curve or len(curve) < 2:
        return 0.0
    xs = [p[0] for p in curve]; ys = [p[1] for p in curve]
    if val <= xs[0]: return max(0.0, min(100.0, ys[0]))
    if val >= xs[-1]: return max(0.0, min(100.0, ys[-1]))
    for i in range(len(xs)-1):
        if xs[i] <= val <= xs[i+1]:
            if xs[i+1]==xs[i]: return float(ys[i])
            r = (val-xs[i])/(xs[i+1]-xs[i])
            return max(0.0, min(100.0, ys[i] + (ys[i+1]-ys[i])*r))
    return 0.0


def _init_builtin_presets(cfg: dict) -> None:
    """首次初始化内置预设"""
    cfg["scoring_presets"] = {}
    for name, data in _BUILTIN_PRESETS.items():
        cfg["scoring_presets"][name] = data


def _background_refresh_recommend_cache():
    """后台线程：启动立即预热关键缓存，之后每 60 秒刷新一次推荐表缓存确保温暖。
    预热内容：①磁盘缓存(名称索引/净值走势/估算误差)载入进程内
    ②自选基金持仓+合并行情填充行情缓存(60s复用,首屏不再逐只拉新浪)
    ③推荐表缓存(读文件渲染,快)。避免重启后首屏冷启动等 1-2 分钟。"""
    # 启动立即预热一次，不等 60s
    try:
        # 大盘K线落 SQLite 并后台预热，避免每次点开等 10~20 秒
        try:
            from fund_api_market import warm_market_kline_cache
            warm_market_kline_cache()
        except Exception:
            pass
        # 0. 个股详情缓存(618只×K线/FGL/概况)全量载入进程内，避免首次点击持仓解析130MB卡顿
        try:
            _f10_cache = globals().setdefault("_f10_cache", {})
            if not globals().get("_f10_disk_loaded"):
                _f10_cache.update(_load_f10_disk())
                globals()["_f10_disk_loaded"] = True
        except Exception:
            pass
        # 1. 磁盘缓存 → 进程内（秒级，避免首屏逐只读盘/首次下载）
        from fund_utils import _load_fund_name_index, _load_fund_trend_cache, _load_est_error
        _load_fund_name_index()
        _load_fund_trend_cache()
        _load_est_error()
        # 2. 自选基金持仓 + 合并行情，填充 _stock_quote_cache(60s)
        try:
            from fund_watch import _parse_holdings, _fetch_stock_quotes_batch
            _fl_path = os.path.join(_PROJECT_ROOT, "data", "fund_list.json")
            _codes: list[str] = []
            if os.path.exists(_fl_path):
                with open(_fl_path, encoding="utf-8") as _f:
                    _codes = [x.get("code") for x in json.load(_f) if x.get("code")]
            if _codes:
                _all_sina: list[str] = []
                with concurrent.futures.ThreadPoolExecutor(max_workers=20) as _pe:
                    _hfs = {_pe.submit(_parse_holdings, _c): _c for _c in _codes}
                    for _hf in concurrent.futures.as_completed(_hfs):
                        try:
                            for _hh in (_hf.result() or []):
                                if _hh.get("c"):
                                    _all_sina.append(("sh" if _hh.get("m") == "sh" else "sz") + _hh["c"])
                        except Exception:
                            pass
                if _all_sina:
                    _fetch_stock_quotes_batch(_all_sina)
        except Exception:
            log.warning("启动预热: 自选行情预取失败", exc_info=True)
        # 2b. 自选走势图：把近三年净值补齐到 SQLite（后台做，点走势图不再等 38 页）
        try:
            _nav_codes: list[str] = []
            _fl_path = os.path.join(_PROJECT_ROOT, "data", "fund_list.json")
            if os.path.exists(_fl_path):
                with open(_fl_path, encoding="utf-8") as _f:
                    _nav_codes = [x.get("code") for x in json.load(_f) if x.get("code")]

            def _warm_self_navs():
                from fund_watch import _fetch_nav_from_lsjz
                _today = datetime.date.today().isoformat()

                def _one(_c):
                    try:
                        _e = _get_fund_trend_entry(_c)
                        if (_e and _e.get("date") == _today
                                and len(_e.get("navs") or []) >= 750):
                            return
                        _navs = _fetch_nav_from_lsjz(_c, max_pages=38)
                        if _navs:
                            _set_fund_trend_navs(_c, _navs)
                    except Exception:
                        pass

                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as _ne:
                    list(_ne.map(_one, _nav_codes))
                log.info("启动预热: 自选走势图净值已补齐 %d 只", len(_nav_codes))

            if _nav_codes:
                threading.Thread(target=_warm_self_navs, name="warm-self-navs", daemon=True).start()
        except Exception:
            log.warning("启动预热: 自选走势图净值预取失败", exc_info=True)
        # 3. 预热推荐表缓存（读文件渲染，快）
        from fund_render import _web_rich_recommend_table, _load_saved_recommend_data
        _saved = _load_saved_recommend_data()
        if _saved:
            _rec_f = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
            _rec_mtime = os.path.getmtime(_rec_f) if os.path.exists(_rec_f) else 0
            _recommend_table_cache["data"] = {"html": _web_rich_recommend_table(_saved), "mtime": _rec_mtime, "time": time.time()}
            log.info("启动预热: 推荐表缓存 %d 只", len(_saved))
        else:
            _recommend_table_cache["data"] = None
        # 4. 收盘后(≥15:00)预取自选基金当日实际净值(lsjz)，写入 td 缓存，
        #    首屏 fund-table 直接命中缓存，不再每只实时请求 LSJZ
        try:
            from fund_watch import _parse_real_time
            from fund_utils import flush_td_cache
            import datetime as _dt
            if _dt.datetime.now().hour >= 15:
                _fl_path = os.path.join(_PROJECT_ROOT, "data", "fund_list.json")
                _codes2: list[str] = []
                if os.path.exists(_fl_path):
                    with open(_fl_path, encoding="utf-8") as _f:
                        _codes2 = [x.get("code") for x in json.load(_f) if x.get("code")]
                if _codes2:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as _pe2:
                        list(_pe2.map(_parse_real_time, _codes2))
                    flush_td_cache()  # 进程内缓存落盘，供跨进程/重启复用
                    log.info("启动预热: 自选 td 已预取 %d 只并落盘", len(_codes2))
        except Exception:
            log.warning("启动预热: 自选 td 预取失败", exc_info=True)
        log.info("启动预热完成")
    except Exception:
        log.warning("启动预热失败", exc_info=True)
    # 之后每 60 秒刷新推荐表缓存
    while True:
        time.sleep(60)
        try:
            from fund_render import _web_rich_recommend_table, _load_saved_recommend_data
            _saved = _load_saved_recommend_data()
            if _saved:
                _rec_f = os.path.join(_PROJECT_ROOT, ".fund_recommend_result.json")
                _rec_mtime = os.path.getmtime(_rec_f) if os.path.exists(_rec_f) else 0
                _recommend_table_cache["data"] = {"html": _web_rich_recommend_table(_saved), "mtime": _rec_mtime, "time": time.time()}
        except Exception:
            pass


_MONITOR_STALE_SECONDS = 1800  # 盘中时段监控心跳超过 30 分钟未更新 → 判定卡死


def _find_recommend_pids() -> list[int]:
    """扫描正在运行的 fund_recommend 进程 PID（含不被 _recommend_state 跟踪的孤儿/重复实例）"""
    pids: list[int] = []
    try:
        if os.name == "nt":
            _r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
                 "Where-Object { $_.CommandLine -match 'fund_recommend' } | Select-Object -ExpandProperty ProcessId"],
                capture_output=True, text=True, timeout=10, **_hidden_run_kw())
            for _line in _r.stdout.splitlines():
                _line = _line.strip()
                if _line.isdigit():
                    pids.append(int(_line))
        else:
            _r = subprocess.run(["pgrep", "-f", "fund_recommend"], capture_output=True, text=True, timeout=10)
            for _line in _r.stdout.splitlines():
                _line = _line.strip()
                if _line.isdigit():
                    pids.append(int(_line))
    except Exception:
        pass
    return pids


def _kill_pid(pid: int) -> None:
    """强制结束指定进程（Windows taskkill / Linux kill）"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, timeout=10, **_hidden_run_kw())
        else:
            import signal as _sig
            os.kill(pid, _sig.SIGKILL)
    except Exception:
        pass


def _watch_monitor_task() -> None:
    """守护盘中监控：进程消失则拉起；盘中时段心跳长期不更新则判定卡死并重启。

    仅监控"进程消失"会漏掉卡死（进程还在但已不工作），因此结合心跳年龄判断：
    监控盘中每轮更新心跳（fund_monitor 主循环 update_heartbeat），心跳 mtime
    长时间不动说明监控卡死。只查交易活跃时段（9:30-11:30, 13:00-15:00），
    避开午休/盘前盘后监控合法的长睡眠（wait_until_next_trading 不更新心跳）。
    """
    # Docker/云部署下 monitor 是独立容器(PID 不在本容器 namespace)，不守护/拉起
    if os.getenv("AUTO_SPAWN_MONITOR", "1") == "0":
        return
    while True:
        time.sleep(60)
        try:
            if not _task_pid_alive("fund_monitor"):
                _spawn_task("fund_monitor")
                continue
            # 进程存活：仅交易活跃时段检查心跳卡死
            _now = datetime.datetime.now()
            if not is_trading_day(_now.date()):
                continue
            _t = _now.time()
            _active = (datetime.time(9, 30) <= _t < datetime.time(11, 30)) or \
                      (datetime.time(13, 0) <= _t < datetime.time(15, 0))
            if not _active:
                continue
            _age = heartbeat_age("fund_monitor")
            if _age > _MONITOR_STALE_SECONDS:
                _hb = read_heartbeat("fund_monitor")
                _pid = int(_hb["pid"]) if _hb and _hb.get("pid") else 0
                log.warning("监控心跳 %.0f 秒未更新(盘中活跃时段), 判定卡死, 重启(PID=%s)...", _age, _pid)
                if _pid:
                    _kill_pid(_pid)
                time.sleep(3)
                if not _task_pid_alive("fund_monitor"):
                    _spawn_task("fund_monitor")
        except Exception:
            pass


def main():
    setup_log("server.log")
    # 清理上次残留的心跳（monitor 心跳保留，用于防重复启动判断）。
    # 若 fund_recommend 仍有实际进程在跑(跨 server 重启的推荐)，保留其心跳，
    # 避免前端误判"已停止"（实际还在跑）；且 /api/recommend 的进程扫描仍能防重复。
    _rec_alive = bool(_find_recommend_pids())
    for _hb_name in ["fund_recommend", "fund_watch", "fund_briefing"]:
        if _hb_name == "fund_recommend" and _rec_alive:
            log.info("检测到推荐进程仍在运行，保留其心跳(避免前端误判停止)")
            continue
        clear_heartbeat(_hb_name)
    # 自动启动盘中监控（Docker/云部署下 monitor 是独立容器，用 AUTO_SPAWN_MONITOR=0 关闭）
    if os.getenv("AUTO_SPAWN_MONITOR", "1") != "0" and not _task_pid_alive("fund_monitor"):
        _spawn_task("fund_monitor")
    # 守护盘中监控（进程消失/盘中心跳卡死自动拉起）
    threading.Thread(target=_watch_monitor_task, daemon=True).start()
    # 后台线程刷新推荐表缓存
    threading.Thread(target=_background_refresh_recommend_cache, daemon=True).start()
    host = get_config("server", "host", default="0.0.0.0")
    port = int(sys.argv[1]) if len(sys.argv) > 1 else _PORT
    # 启动前检查端口是否已被占用，有则杀掉旧进程
    _check_port_and_kill(host, port)
    # Windows 子进程有时会向父进程传播 Ctrl+C，忽略 SIGINT 避免被误杀
    import signal as _sig
    _sig.signal(_sig.SIGINT, _sig.SIG_IGN)
    server = http.server.ThreadingHTTPServer((host, port), Handler)
    print(f"🌐 基金优选页面：http://{host}:{port}")
    print("   按 Ctrl+C 停止服务")
    log.info("服务启动: http://%s:%s (PID=%d)", host, port, os.getpid())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")
        log.info("服务已停止")
        server.server_close()


def _check_port_and_kill(host: str, port: int) -> None:
    """检查端口是否已被占用，有则杀掉所有占用进程（仅Windows）"""
    import subprocess as _sp, socket as _socket
    # 试连接端口，通则说明被占
    try:
        with _socket.create_connection((host, port), timeout=1):
            pass
    except (ConnectionRefusedError, OSError):
        return  # 端口空闲
    # 端口被占，查找并杀掉所有占用进程
    try:
        if os.name == "nt":
            _r = _sp.run(["netstat", "-ano"], capture_output=True, text=True, timeout=10, **_hidden_run_kw())
            for _line in _r.stdout.splitlines():
                if f":{port}" in _line and "LISTENING" in _line:
                    _parts = _line.strip().split()
                    _pid = _parts[-1]
                    if _pid.isdigit():
                        _sp.run(["taskkill", "/F", "/PID", _pid], capture_output=True, timeout=10, **_hidden_run_kw())
        else:
            _sp.run(["fuser", "-k", f"{port}/tcp"], capture_output=True, timeout=10)
    except Exception:
        pass


if __name__ == "__main__":
    main()