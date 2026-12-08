"""
基金渲染模块 — Web 表格渲染
"""
import datetime
import json
import os
import html as _html

from config import CFG, get_config
from fund_scoring import SCORE_DIMS, _score_piecewise
import sys as _sys
from fund_utils import HISTORY_DIR, log, _color_inline
from fund_predict import reversal_signal_from_trend

_show_top = CFG.get("recommend", {}).get("show_top", 20)


# ── 推荐结果文件 ──
_RECOMMEND_RESULT_FILE = os.path.join(HISTORY_DIR, ".fund_recommend_result.json")

# ── 数据获取 ──────────────────────────────────


def _est_err_badge(code: str) -> str:
    """估算差异图标：好坏与大小都基于总体误差（累计 Σerr=“总共好/差多少”，正=实际总体好于估算）。
    勾✓=好、叉✗=差；颜色=|累计误差|分档(绿<1%/黄1~3%/红>3%)。纯展示，点击由涨跌列触发。"""
    # 场内基金主口径是交易所价格，不再展示“持仓估算 vs 净值”误差，避免和表格涨跌混淆
    try:
        from fund_watch import _is_exchange_fund
        if _is_exchange_fund(code):
            return ""
    except Exception:
        pass
    try:
        from fund_utils import get_est_error_summary
        s = get_est_error_summary(code)
    except Exception:
        return ""
    if not s or not s.get("count"):
        return ""
    # 总体误差：累计 Σerr（正=实际总体好于估算，负=差于估算）+ 平均每天
    _detail = s.get("detail") or []
    _total = sum(_d.get("err", 0) for _d in _detail)
    _n = len(_detail)
    _mean = _total / _n if _n else 0.0
    _abs = abs(_total)
    # 颜色 = |累计误差(总共好/差多少)|：<1%绿，1~3%黄，>3%红
    if _abs < 1.0:
        color = "#4caf50"
    elif _abs <= 3.0:
        color = "#ff9800"
    else:
        color = "#f44336"
    # 好坏（勾/叉）
    _good = _total >= 0
    _tip = f"近{_n}天实际总体好于估算" if _good else f"近{_n}天实际总体差于估算"
    if _good:
        _inner = (f'<path d="M3.5 8.5 L7 12.5 L12.5 4" stroke="{color}" stroke-width="2.6" '
                  f'fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
    else:
        _inner = (f'<path d="M4 4 L12 12 M12 4 L4 12" stroke="{color}" stroke-width="2.6" '
                  f'stroke-linecap="round"/>')
    return (f'<svg width="13" height="13" viewBox="0 0 16 16" '
            f'style="vertical-align:middle;margin-left:3px;" '
            f'title="{_tip} · 总共 {_total:+.2f}%（平均每天 {_mean:+.2f}%） · 点击查看每日明细">{_inner}</svg>')


def _web_rich_fund_table(rows: list[dict]) -> str:
    """生成自选基金完整数据 HTML 表格（Web 版，维度列动态跟随 SCORE_DIMS）"""
    from fund_scoring import SCORE_DIMS
    dim_names = [d[0] for d in sorted(SCORE_DIMS, key=lambda x: -x[2]) if d[0] != "当日涨跌"]
    _dim_desc = {d[0]: d[3] for d in SCORE_DIMS}
    parts = ['<div style="margin-top:16px;padding:0 10px;">'
             '<div id="fundTableScroll" style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:12px;">'
             '<thead><tr style="background:#2a2a2a;">'
             '<th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #333;white-space:nowrap;">代码</th>'
             '<th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #333;white-space:nowrap;">基金名</th>'
             '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #333;white-space:nowrap;font-size:11px;">走势</th>'
             '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #333;white-space:nowrap;">涨跌</th>'
             '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #333;white-space:nowrap;">评分</th>']
    # 动态维度列（带维度说明 title）
    for dn in dim_names:
        _d = _html.escape(_dim_desc.get(dn, ""))
        _t = f' title="{_d}"' if _d else ''
        parts.append(f'<th{_t} style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #333;white-space:nowrap;cursor:help;">{_html.escape(dn)}</th>')
    parts.append('</tr></thead><tbody>')
    for r in rows:
        parts.append(f'<tr data-fund-code="{_html.escape(str(r.get("code","")))}">')
        parts.append(f'<td style="padding:3px 6px;border-bottom:1px solid #333;font-family:Consolas;color:#888;white-space:nowrap;">{_html.escape(str(r.get("code","")))}</td>')
        _warn = _skipped_icon(r.get("_skipped_weight", 0))
        _warn_title = ""
        if _warn:
            _missing_dims = []
            for _d in (r.get("_score_detail") or []):
                if len(_d) >= 4 and _d[3] is None:
                    _missing_dims.append(f"{_d[0]}({_d[2]*100:.0f}%)")
            if _missing_dims:
                _neutral = r.get("_skipped_weight", 0) * 50
                _warn_title = 'title="缺失: ' + ', '.join(_missing_dims) + f' | 中性分贡献+{_neutral:.1f}分"'
            _warn = f'<span style="cursor:help;" {_warn_title}>{_warn}</span>'
        _fcode = r.get("code", "")
        _fname_js = str(r.get("name_short", "")).replace("\\", "\\\\").replace("'", "\\'")
        _fname_html = _html.escape(str(r.get("name_short", "")))
        _fmgr = str(r.get("mgr", "") or "").strip()
        _fmgr_html = ' <span style="color:#666;font-size:11px;">👤 ' + _html.escape(_fmgr) + '</span>' if _fmgr else ''
        # 走势图SVG
        _trend_html = ""
        _trend_data = r.get("_trend")
        if _trend_data and len(_trend_data) >= 2:
            try:
                _dates = [str(d) for d, _v in _trend_data]
                _day_vals = [float(v) for _d, v in _trend_data]  # 日环比
                # 算累计值用于画线
                _cum_vals = []
                _cum = 0.0
                for _v in _day_vals:
                    _cum += _v
                    _cum_vals.append(_cum)
                _min_v = min(_cum_vals)
                _max_v = max(_cum_vals)
                _range = _max_v - _min_v if _max_v != _min_v else 1
                _svg_w = 90
                _svg_h = 20
                _pts = []
                _n = len(_cum_vals)
                for _i, _cv in enumerate(_cum_vals):
                    _x = round(_i / (_n - 1) * (_svg_w - 2) + 1, 1)
                    _y = round((1 - (_cv - _min_v) / _range) * (_svg_h - 4) + 2, 1)
                    _pts.append(f"{_x},{_y}")
                _line_color = "#ef5350" if _cum_vals[-1] >= _cum_vals[0] else "#4caf50"
                _poly_pts = " ".join(_pts)
                _trend_json = _html.escape('{"d":' + __import__('json').dumps(_dates) + ',"v":' + __import__('json').dumps([round(v,2) for v in _day_vals]) + '}')
                _trend_html = f'<svg width="{_svg_w}" height="{_svg_h}" viewBox="0 0 {_svg_w} {_svg_h}" style="vertical-align:middle;margin-right:4px;cursor:pointer;" onclick="showTrendChart(this)" data-trend=\'{_trend_json}\' data-name=\'{_fname_html}\' data-code=\'{_fcode}\'><polyline fill="none" stroke="{_line_color}" stroke-width="1.2" points="{_poly_pts}"/><polygon fill="{_line_color}" fill-opacity="0.08" points="{_poly_pts} {_svg_w-1},{_svg_h-2} 1,{_svg_h-2}"/></svg>'
            except (ValueError, ZeroDivisionError):
                pass
        # 超跌反弹提醒图标（仅超跌基金显示：🟠 跌超8% / 🔴 跌超15%）
        _rev = reversal_signal_from_trend(r.get("_trend"))
        _rev_badge = ""
        if _rev["level"] == "strong":
            _m60 = _rev["mom60"]
            _rev_badge = f' <span style="cursor:help;font-size:13px;" title="近60日跌{_m60}% · 深度超跌状态；仅作历史形态参考，不代表未来收益">🔴</span>'
        elif _rev["level"] == "mild":
            _m60 = _rev["mom60"]
            _rev_badge = f' <span style="cursor:help;font-size:13px;" title="近60日跌{_m60}% · 超跌观察状态；仅作历史形态参考，不代表未来收益">🟠</span>'
        parts.append('<td style="padding:3px 6px;border-bottom:1px solid #333;white-space:nowrap;color:#ccc;"><span onclick="showHoldings(\'' + _fcode + '\',\'' + _fname_js + '\')" style="cursor:pointer;border-bottom:1px dashed rgba(255,255,255,0.15);" title="点击查看持仓">' + _fname_html + '</span>' + _rev_badge + _fmgr_html + _warn + '</td>')
        parts.append('<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:center;white-space:nowrap;">' + _trend_html + '</td>')
        _v = r.get("_day", "")
        _src = r.get("_td_src", "")
        _etf_na = (not str(_v).strip()
                   and ("ETF联接" in str(_fname) or "联接" in str(_fname)))
        _src_badge = ""
        if _etf_na:
            _v = "—"
            _src_badge = ('<span style="font-size:10px;color:#888;margin-left:3px;" '
                          'title="ETF联接基金主要持有目标ETF，前十大股票持仓占比太低，无法用股票持仓估算当日涨跌">不适用</span>')
        elif _src == "lsjz":
            _src_badge = '<span style="font-size:10px;color:#4caf50;margin-left:3px;">净值</span>'
        elif _src == "holdings":
            _src_badge = '<span style="font-size:10px;color:#ff9800;margin-left:3px;">估算</span>'
        elif _src == "index":
            _src_badge = ('<span style="font-size:10px;color:#42a5f5;margin-left:3px;" '
                          'title="ETF联接基金：按跟踪指数实时涨跌估算，不是持仓估算">指数</span>')
        elif _src == "exchange":
            _src_badge = ('<span style="font-size:10px;color:#26a69a;margin-left:3px;" '
                          'title="场内基金：按交易所实时价格计算涨跌">场内</span>')
        elif _src == "fallback" or not _src:
            _src_badge = '<span style="font-size:10px;color:#888;margin-left:3px;">昨日</span>'
        _err_badge = _est_err_badge(_fcode)
        _err_click = _err_title = ''
        _err_cur = ''
        if _err_badge:
            # 整个涨跌列可点击查看估算差异详情（方便鼠标点击）
            _err_click = f'onclick="showEstError(\'{_fcode}\')"'
            _err_title = 'title="点击查看估算 vs 实际净值差异"'
            _err_cur = 'cursor:pointer;'
        parts.append(f'<td data-role="day" {_err_click} {_err_title} style="padding:3px 6px;border-bottom:1px solid #333;text-align:right;font-family:Consolas;white-space:nowrap;{_err_cur}{_color_inline(_v)}">{_html.escape(str(_v))}{_src_badge}{_err_badge}</td>')
        # 评分（带明细弹窗）
        _v_detail = r.get("_score_detail", [])
        _detail_json = json.dumps(_v_detail, ensure_ascii=False) if _v_detail else "[]"
        parts.append(f"<td style=\"padding:3px 6px;border-bottom:1px solid #333;text-align:right;font-family:Consolas;font-weight:600;color:{_score_color(r.get('score',0))};cursor:pointer;font-size:13px;white-space:nowrap;\" onclick='showScoreDetail({_detail_json})'>{r.get('score','')}</td>")
        # 动态维度列
        for dim_name in dim_names:
            val = _get_dim_value(r, dim_name)
            raw_val = r.get(_dim_value_to_key(dim_name))
            if val in ("-", ""):
                color = "#666"
                style_extra = "font-style:italic;"
                title_attr = 'title="数据缺失"'
                display_val = "—"
            else:
                color = "#bbb"
                style_extra = ""
                title_attr = ""
                display_val = val
                if raw_val is not None and raw_val != "":
                    color = _curve_color(dim_name, raw_val)
            parts.append(f'<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:right;font-family:Consolas;color:{color};{style_extra}white-space:nowrap;" {title_attr}>{display_val}</td>')

        parts.append('</tr>')
    parts.append('</tbody></table></div></div>')
    return "\n".join(parts)


def _apply_filter_conditions(rows: list[dict]) -> list[dict]:
    """按当前筛选条件(评分口径指标值)过滤市场优选TOP表展示。
    结果文件仍持久化自选基金(commit 964482e 供 refresh 缓存命中)，但 TOP 表只展示
    符合筛选条件的(如 m1>=10)——不达标的自选基金仍显示在自选表，不进市场优选TOP。
    实时读 config.json，保证与最近一次推荐所用的筛选条件一致。"""
    try:
        import json as _json
        with open(os.path.join(HISTORY_DIR, "data", "config.json"), encoding="utf-8") as _f:
            _conds = _json.load(_f).get("recommend", {}).get("filter_conditions", [])
    except Exception:
        _conds = []
    if not _conds:
        return rows
    _known = ("y1", "sy6", "m3", "m1", "sy2", "sy3", "f5", "sc")
    out: list[dict] = []
    for r in rows:
        ok = True
        for c in _conds:
            field = c.get("field", "")
            op = c.get("op", "gte")
            val = c.get("value")
            if val is None or field not in _known:
                continue
            raw = r.get(field)
            if raw is None:
                ok = False
                break
            try:
                num = float(str(raw).replace("%", "").replace("+", ""))
            except (ValueError, TypeError):
                ok = False
                break
            if op == "gte" and not (num >= val):
                ok = False
            elif op == "lte" and not (num <= val):
                ok = False
            elif op == "eq" and not (abs(num - val) < 0.01):
                ok = False
            if not ok:
                break
        if ok:
            out.append(r)
    return out


def _web_rich_recommend_table(fresh: list[dict] | None = None) -> str:
    """生成推荐 TOP 10 完整维度数据 HTML 表格（Web 版）
    
    可传入已准备好的数据，否则实时拉取。
    """
    if fresh is None:
        fresh = _load_saved_recommend_data()
    if not fresh:
        return ""
    # 展示时按当前筛选条件(评分口径)过滤——结果文件仍持久化自选基金供 refresh 缓存，
    # 但市场优选TOP表只展示符合筛选条件的(如 m1>=10)。
    fresh = _apply_filter_conditions(fresh)
    from fund_scoring import SCORE_DIMS
    dim_names = [d[0] for d in sorted(SCORE_DIMS, key=lambda x: -x[2]) if d[0] != "当日涨跌"]
    dims_shown = dim_names
    _dim_desc = {d[0]: d[3] for d in SCORE_DIMS}
    parts = ['<div style="margin-top:16px;padding:0 10px;">'
             f'<p style="margin:8px 0;font-size:13px;font-weight:600;color:#ccc;">\U0001f3c6 \u5e02\u573a\u4f18\u9009 TOP {_show_top} \uff08\u5168\u7ef4\u5ea6\uff09</p>'
             '<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:12px;">'
             '<thead><tr style="background:#2a2a2a;">'
             '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #333;white-space:nowrap;">#</th>'
             '<th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #333;white-space:nowrap;">基金</th>'
             '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #333;white-space:nowrap;">涨跌</th>'
             '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #333;white-space:nowrap;">总分</th>']
    # 动态维度列（带维度说明 title）
    for dn in dims_shown:
        _d = _html.escape(_dim_desc.get(dn, ""))
        _t = f' title="{_d}"' if _d else ''
        parts.append(f'<th{_t} style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #333;white-space:nowrap;cursor:help;">{_html.escape(dn)}</th>')
    parts.append('</tr></thead><tbody>')
    medals = ["\U0001f947", "\U0001f948", "\U0001f949"]
    for i, r in enumerate(fresh[:_show_top]):
        badge = medals[i] if i < 3 else f'{i+1}.'
        detail = r.get("score_detail", [])
        detail_json = json.dumps(detail, ensure_ascii=False)
        parts.append('<tr>')
        parts.append(f'<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;font-size:13px;white-space:nowrap;">{badge}</td>')
        warn = _skipped_icon(r.get("_skipped_weight", 0))
        warn_title = ""
        if warn:
            missing_dims = []
            for d_item in detail:
                if len(d_item) >= 4 and d_item[3] is None:
                    missing_dims.append(f"{d_item[0]}({d_item[2]*100:.0f}%)")
            if missing_dims:
                neutral_contrib = r.get("_skipped_weight", 0) * 50
                warn_title = 'title="缺失维度: ' + ', '.join(missing_dims) + f' | 均取中性分50, 贡献+{neutral_contrib:.1f}分"'
            warn = f'<span style="cursor:help;" {warn_title}>{warn}</span>'
        _fund_name = str(r.get("n", "")).replace("\\", "\\\\").replace("'", "\\'")
        _fund_code = r.get("code", "")
        _fund_mgr = str(r.get("mgr", "") or "").strip()
        _mgr_html = f' <span style="color:#666;font-size:11px;">👤 {_html.escape(_fund_mgr)}</span>' if _fund_mgr else ''
        # 超跌反弹提醒图标（仅超跌基金显示）
        _rev = reversal_signal_from_trend(r.get("_trend"))
        _rev_badge = ""
        if _rev["level"] == "strong":
            _m60 = _rev["mom60"]
            _rev_badge = f' <span style="cursor:help;font-size:13px;" title="近60日跌{_m60}% · 深度超跌状态；仅作历史形态参考，不代表未来收益">🔴</span>'
        elif _rev["level"] == "mild":
            _m60 = _rev["mom60"]
            _rev_badge = f' <span style="cursor:help;font-size:13px;" title="近60日跌{_m60}% · 超跌观察状态；仅作历史形态参考，不代表未来收益">🟠</span>'
        parts.append(f'<td style="padding:3px 6px;border-bottom:1px solid #333;color:#e0e0e0;white-space:nowrap;"><span onclick="showHoldings(\'{_fund_code}\',\'{_fund_name}\')" style="cursor:pointer;border-bottom:1px dashed rgba(255,255,255,0.15);" title="点击查看持仓">{_html.escape(str(r.get("n","")))}</span>{_rev_badge}{_mgr_html}{warn} <span style="color:#666;font-family:Consolas;font-size:12px;">{_fund_code}</span></td>')
        # 涨跌（当日实时涨跌幅）
        day_raw = r.get("day", "")
        day_color = "#ef5350" if day_raw.startswith("+") else ("#66bb6a" if day_raw.startswith("-") else "#888")
        _src = r.get("_td_src", "")
        _src_badge = ""
        if _src == "lsjz":
            _src_badge = '<span style="font-size:10px;color:#4caf50;margin-left:3px;">净值</span>'
        elif _src == "holdings":
            _src_badge = '<span style="font-size:10px;color:#ff9800;margin-left:3px;">估算</span>'
        elif _src == "index":
            _src_badge = ('<span style="font-size:10px;color:#42a5f5;margin-left:3px;" '
                          'title="ETF联接基金：按跟踪指数实时涨跌估算，不是持仓估算">指数</span>')
        elif _src == "exchange":
            _src_badge = ('<span style="font-size:10px;color:#26a69a;margin-left:3px;" '
                          'title="场内基金：按交易所实时价格计算涨跌">场内</span>')
        elif _src == "fallback" or not _src:
            _src_badge = '<span style="font-size:10px;color:#888;margin-left:3px;">昨日</span>'
        _err_badge = _est_err_badge(_fund_code)
        _err_click = _err_title = ''
        _err_cur = ''
        if _err_badge:
            # 整个涨跌列可点击查看估算差异详情（方便鼠标点击）
            _err_click = f'onclick="showEstError(\'{_fund_code}\')"'
            _err_title = 'title="点击查看估算 vs 实际净值差异"'
            _err_cur = 'cursor:pointer;'
        parts.append(f'<td {_err_click} {_err_title} style="padding:3px 6px;border-bottom:1px solid #333;text-align:right;font-family:Consolas;color:{day_color};white-space:nowrap;{_err_cur}">{_html.escape(day_raw)}{_src_badge}{_err_badge}</td>')
        parts.append(f"<td style=\"padding:3px 6px;border-bottom:1px solid #333;text-align:right;font-family:Consolas;font-weight:600;color:{_score_color(r.get('score',0))};cursor:pointer;font-size:13px;white-space:nowrap;\" onclick='showScoreDetail({detail_json})'>{r.get('score',0):.1f}</td>")
        for dim_name in dims_shown:
            val = _get_dim_value(r, dim_name)
            raw_val = r.get(_dim_value_to_key(dim_name))
            if val in ("-", ""):
                color = "#666"
                style_extra = 'font-style:italic;'
                title_attr = 'title="数据缺失"'
                display_val = "—"
            else:
                color = "#bbb"
                style_extra = ""
                title_attr = ""
                display_val = val
                if raw_val is not None and raw_val != "":
                    color = _curve_color(dim_name, raw_val)
            parts.append(f'<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:right;font-family:Consolas;color:{color};{style_extra}white-space:nowrap;" {title_attr}>{display_val}</td>')
        parts.append('</tr>')
    parts.append('</tbody></table></div></div>')
    return "\n".join(parts)





def _fmt(v) -> str:
    """格式化数值，None/空返回 '-'"""
    if v is None or v == "":
        return "-"
    if isinstance(v, (int, float)):
        return f"{v:.2f}"
    return str(v)


def _skipped_icon(weight: float) -> str:
    """根据缺失权重返回分级提示图标"""
    if weight > 0.30:
        return " 🚫"  # 严重缺失
    if weight > 0.15:
        return " ⚠️"  # 中等缺失
    if weight > 0:
        return " ℹ️"  # 少量缺失
    return ""

def _dim_value_to_key(dim_name: str) -> str | None:
    """维度中文名 → 数据字典 key（窗口维度按当前 SCORE_DIMS 动态，如 max_dd_1y）"""
    try:
        from fund_scoring import _DIM_DATA_KEYS
        dk = _DIM_DATA_KEYS.get(dim_name)
        if dk:
            return dk
    except Exception:
        pass
    m = {
        "\u8fd11\u5e74\u6536\u76ca": "y1", "\u8fd13\u6708\u6536\u76ca": "m3",
        "\u8fd11\u6708\u6536\u76ca": "m1", "\u8fd1\u4e00\u5468\u6536\u76ca": "f5",
        "\u8fd12\u5e74\u6536\u76ca": "sy2", "\u8fd13\u5e74\u6536\u76ca": "sy3",
        "\u8fd16\u6708\u6536\u76ca": "sy6",
        "\u590f\u666e\u6bd4\u7387": "sharpe", "\u7d22\u63d0\u8bfa\u6bd4\u7387": "sortino",
        "\u76c8\u4e8f\u6bd4": "profit_ratio", "\u4e0a\u884c\u80dc\u7387": "win_rate",
        "\u4fee\u590d\u7cfb\u6570": "recovery", "\u5361\u739b\u6bd4\u7387": "calmar",
        "\u5e74\u5316\u6536\u76ca\u7387": "annual_return",
        "\u6ce2\u52a8\u7387": "volatility", "\u6700\u5927\u56de\u64a4": "max_dd",
        "\u6700\u5927\u8fde\u8dcc\u5929\u6570": "max_loss_days",
        "\u8d39\u7387": "rate", "\u57fa\u91d1\u89c4\u6a21": "sc",
        "\u673a\u6784\u6301\u6709\u6bd4\u4f8b": "inst",
        "\u5f53\u65e5\u6da8\u8dcc": "td",
    }
    return m.get(dim_name)


def _get_dim_value(r: dict, dim_name: str) -> str:
    """根据维度名称从推荐结果中取值（窗口维度按配置动态取键），缺失统一返回 '-'"""
    def _v(key, decimals=1):
        v = r.get(key)
        if v is None or v == "":
            return "-"
        if isinstance(v, (int, float)):
            return f"{v:.{decimals}f}"
        return str(v)
    key = _dim_value_to_key(dim_name)
    if not key:
        return "-"
    decimals = {
        "\u590f\u666e\u6bd4\u7387": 2, "\u7d22\u63d0\u8bfa\u6bd4\u7387": 2,
        "\u76c8\u4e8f\u6bd4": 2, "\u4e0a\u884c\u80dc\u7387": 2,
        "\u6ce2\u52a8\u7387": 2, "\u5361\u739b\u6bd4\u7387": 2,
        "\u6700\u5927\u56de\u64a4": 2, "\u8d39\u7387": 2,
        "\u57fa\u91d1\u89c4\u6a21": 2, "\u673a\u6784\u6301\u6709\u6bd4\u4f8b": 2,
        "\u6700\u5927\u8fde\u8dcc\u5929\u6570": 1, "\u5f53\u65e5\u6da8\u8dcc": 2,
    }.get(dim_name, 1)
    return _v(key, decimals)


def _score_color(score: float | int | str) -> str:
    """评分颜色：高分(≥80)绿、中分(40~80)橙、低分(<40)红"""
    try:
        s = float(score)
    except (ValueError, TypeError):
        return "#bbb"
    return "#66bb6a" if s >= 80 else "#ffa726" if s >= 40 else "#ef5350"


def _curve_color(dim_name: str, raw_val) -> str:
    """基于评分曲线返回颜色：高分(≥80)绿、中分(40~80)橙、低分(<40)红"""
    # 处理百分比字符串 "+3.5%" → 3.5
    if isinstance(raw_val, str):
        raw_val = raw_val.strip()
        if raw_val.endswith("%"):
            try:
                raw_val = float(raw_val.rstrip("%").lstrip("+"))
            except (ValueError, TypeError):
                return "#bbb"
    if not isinstance(raw_val, (int, float)):
        return "#bbb"
    # dim_name → curve_key（部分维度的数据key和曲线key不同）
    _CURVE_KEY_MAP = {"基金规模": "scale"}
    curve_key = _CURVE_KEY_MAP.get(dim_name) or _dim_value_to_key(dim_name)
    # 窗口维度：数据键带窗口后缀(max_dd_1y)，但曲线按基础键(max_dd)存储，需回退
    if curve_key and curve_key.rsplit("_", 1)[-1] in ("1y", "2y", "3y"):
        curve_key = curve_key.rsplit("_", 1)[0]
    curves = _sys.modules.get("fund_scoring")
    if curves is None:
        return "#bbb"
    dim_curves = getattr(curves, "_DIM_CURVES", None)
    if curve_key and dim_curves and curve_key in dim_curves:
        points = dim_curves[curve_key].get("points", [])
        if points and len(points) >= 2:
            score = _score_piecewise(raw_val, points)
            if score >= 80:
                return "#66bb6a"   # 绿 - 优秀
            elif score >= 40:
                return "#ffa726"   # 橙 - 中等
            else:
                return "#ef5350"   # 红 - 偏差
    return "#bbb"


def _load_saved_recommend_data() -> list[dict]:
    """从保存的结果文件读取推荐数据，并用当前 SCORE_DIMS 重新评分。"""
    try:
        from fund_scoring import calc_score_detail
        data = _load_recommend_data()
        if not data:
            return []
        results = data.get("results", [])
        if not results:
            return []
        out = []
        for r in results:
            entry = {
                "n": r.get("name", ""),
                "code": r.get("code", ""),
                "annual_return": r.get("annual_return", 0),
                "m1": r.get("m1"), "m3": r.get("m3"), "y1": r.get("y1"),
                "sharpe": r.get("sharpe"), "sortino": r.get("sortino"),
                "max_dd": r.get("max_dd"), "win_rate": r.get("win_rate"),
                "inst": r.get("inst"), "sc": r.get("sc"), "rate": r.get("rate"),
                "profit_ratio": r.get("profit_ratio"),
                "recovery": r.get("recovery"), "sy3": r.get("sy3"),
                "f5": r.get("f5"), "sy2": r.get("sy2"),
                "sy6": r.get("sy6"),
                "volatility": r.get("volatility"), "calmar": r.get("calmar"),
                "max_loss_days": r.get("max_loss_days"),
                "mgr": r.get("mgr", ""), "day": r.get("day", ""),
                "td": r.get("td"),
            }
            # 从原始数据透传 _td_src
            _src = r.get("_td_src", "")
            if _src:
                entry["_td_src"] = _src
            # 阶段收益重算：结果文件里的 m1/m3/y1/f5 冻结于最近一次全量评分，剧烈波动
            # 基金数日即严重失真；共享净值缓存覆盖最新收盘日时按官方口径(自然月/年)重算，
            # 下方的展示时重评分也随之使用新值（评分+展示同源）。未覆盖则沿用缓存值
            try:
                from fund_utils import _fresh_period_returns as _fpr
                _fresh_rets = _fpr(r.get("code", ""))
                if _fresh_rets:
                    for _rk in ("m1", "m3", "y1"):
                        if _rk in _fresh_rets:
                            entry[_rk] = _fresh_rets[_rk]
                    if "f5" in _fresh_rets:
                        entry["f5"] = f"{_fresh_rets['f5']:+.1f}%"
            except Exception:
                pass
            # 透传多窗口指标（供维度按窗口评分/展示：max_dd_1y 等）
            for _wd in ("max_dd", "volatility", "max_loss_days", "sharpe", "sortino",
                        "calmar", "recovery", "win_rate", "profit_ratio", "annual_return"):
                for _lb in ("1y", "2y", "3y"):
                    _vk = r.get(f"{_wd}_{_lb}")
                    if _vk is not None:
                        entry[f"{_wd}_{_lb}"] = _vk
            # 直接用完整 entry 评分（窗口维度键可被取到）
            score, details, skipped = calc_score_detail(entry)
            entry["score"] = score
            entry["score_detail"] = details
            entry["_skipped_weight"] = skipped
            out.append(entry)
        out.sort(key=lambda x: x.get("score", 0), reverse=True)
        return out  # 返回全部，由调用方决定截取数量
    except Exception:
        return []


def _fetch_fresh_recommend_data() -> list[dict]:
    """从缓存推荐数据刷新实时涨跌，返回最新 TOP 表格数据
    
    推荐结果文件中已保存所有评分维度数据，无需重复拉取 pingzhongdata。
    只需并行获取各基金的实时涨跌即可。
    """
    try:
        from fund_watch import _parse_real_time
        from fund_utils import write_heartbeat, update_heartbeat, clear_heartbeat
        from concurrent.futures import ThreadPoolExecutor, as_completed

        fresh = _load_saved_recommend_data()
        if not fresh:
            return []

        codes = [r.get("code", "") for r in fresh if r.get("code")]
        if not codes:
            return fresh

        total = len(codes)
        _hb_name = "recommend-td-refresh"
        write_heartbeat(_hb_name, total=total, progress=0, phase="刷新实时涨跌",
                        detail=f"0/{total} 只基金")
        _last_hb_pct = -1

        # 刷新实时涨跌，同时更新td值和评分
        from fund_scoring import calc_score_detail
        day_map: dict[str, str] = {}
        td_map: dict[str, float] = {}
        src_map: dict[str, str] = {}
        _done = 0

        def _fetch_one(code: str) -> tuple[str, float | None, str]:
            try:
                td, src = _parse_real_time(code)
                if td is not None:
                    return (code, td, src)
                return (code, None, "")
            except Exception:
                return (code, None, "")

        with ThreadPoolExecutor(max_workers=get_config("network", "max_workers", "render_recommend", default=20)) as ex:
            futs = {ex.submit(_fetch_one, code): code for code in codes}
            for fut in as_completed(futs):
                code, td_val, td_src = fut.result()
                _done += 1
                # 每 5% 或最后一条时更新心跳
                _pct = int(_done / total * 100) if total else 100
                if _pct != _last_hb_pct or _done == total:
                    _last_hb_pct = _pct
                    update_heartbeat(_hb_name, progress=_done, total=total,
                                     detail=f"{_done}/{total} 只基金")
                if td_val is not None:
                    day_map[code] = f"{td_val:+.2f}%"
                    td_map[code] = td_val
                    src_map[code] = td_src

        # td 刷新完成，清理心跳
        clear_heartbeat(_hb_name)

        for r in fresh:
            code = r.get("code", "")
            if code in day_map:
                r["day"] = day_map[code]
            if code in td_map:
                r["td"] = td_map[code]
                # 同步更新来源标注（净值/估算/昨日），与自选表一致
                if code in src_map and src_map[code]:
                    r["_td_src"] = src_map[code]
                # 用新td值重算评分（传完整数据，窗口维度键 max_dd_1y 等可被取到）
                score, details, skipped = calc_score_detail(r)
                r["score"] = score
                r["score_detail"] = details
                r["_skipped_weight"] = skipped

        # 重算评分后排序列会乱，重新排序
        fresh.sort(key=lambda x: x.get("score", 0), reverse=True)
        return fresh[:_show_top]
    except Exception:
        return []


def _load_recommend_data() -> dict | None:
    """加载推荐结果完整数据（含日期和结果列表），合并文件读取"""
    if not os.path.exists(_RECOMMEND_RESULT_FILE):
        return None
    try:
        with open(_RECOMMEND_RESULT_FILE, encoding="utf-8") as f:
            return json.load(f)  # type: ignore[no-any-return]
    except (json.JSONDecodeError, OSError):
        return None







# ── 主程序 ────────────────────────────────────


