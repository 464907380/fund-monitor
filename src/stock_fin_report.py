"""个股财报详细分析（基于新浪 F10 财务指标）。

输入：FGL 页面 HTML（含最近 4 个报告期）、公司概况 HTML、腾讯实时行情。
输出：结构化的财务趋势 + 多维度评分 + 中文分析结论。

注意：这是基于公开财报的自动分析，不构成投资建议。FGL 的利润/现金流类
指标是年初至今累计口径，季度间不可直接当作单季环比。
"""
from __future__ import annotations

import html as _html
import re

# 指标名 → FGL 表格里的可能名称（精确优先，其次模糊包含）
FIELDS: dict[str, tuple[str, ...]] = {
    "eps": ("摊薄每股收益(元)", "加权每股收益(元)"),
    "bps": ("每股净资产_调整前(元)", "每股净资产_调整后(元)"),
    "cfps": ("每股经营性现金流(元)",),
    "roe": ("净资产收益率(%)", "加权净资产收益率(%)"),
    "net_margin": ("销售净利率(%)",),
    "main_margin": ("主营业务利润率(%)",),
    "cost_margin": ("成本费用利润率(%)",),
    "rev_growth": ("主营业务收入增长率(%)",),
    "profit_growth": ("净利润增长率(%)",),
    "debt_ratio": ("资产负债率(%)",),
    "current_ratio": ("流动比率",),
    "quick_ratio": ("速动比率",),
    "cash_ratio": ("现金比率(%)",),
    "cash_to_profit": ("经营现金净流量与净利润的比率(%)",),
    "total_assets": ("总资产(元)",),
    "net_profit": ("扣除非经常性损益后的净利润(元)",),
    "main_profit": ("主营业务利润(元)",),
    "asset_turnover": ("总资产周转率(次)",),
    "inventory_days": ("存货周转天数(天)",),
    "receivable_days": ("应收账款周转天数(天)",),
}

_SECTION_NAMES = {"每股指标", "盈利能力", "成长能力", "营运能力",
                  "偿债及资本结构", "现金流量", "其他指标"}

_CORP_FIELDS = (
    ("company_name", "公司名称"),
    ("main_business", "主营业务"),
    ("listing_date", "上市日期"),
    ("establish_date", "成立日期"),
    ("registered_capital", "注册资本"),
    ("website", "公司网址"),
    ("organization_form", "组织形式"),
    ("industry", "机构类型"),
)

# 给非金融读者看的“人话”名词解释
GLOSSARY = [
    {"term": "自有资本赚钱效率",
     "desc": "公司用股东投入的每 100 元，在一个报告期内赚回多少利润；越高说明赚钱能力越强。"},
    {"term": "每 100 元收入净赚",
     "desc": "每 100 元营业收入，扣掉成本、费用和税之后，最终剩下多少元利润。"},
    {"term": "收入 / 利润比去年",
     "desc": "最新一期累计收入或利润，和去年同一时期相比增长或下降了多少。"},
    {"term": "借来的钱占资产",
     "desc": "公司每 100 元资产里，有多少是借来的；比例越高，还债压力通常越大。"},
    {"term": "短期还债倍数",
     "desc": "手头能快速变现的资产，是短期要还债务的几倍；大于 1 说明够还。"},
    {"term": "利润收到现金",
     "desc": "账面上每赚 1 元利润，实际收到了多少元现金；大于 1 说明利润有现金支撑。"},
    {"term": "大约几年回本",
     "desc": "按现在的利润水平，股价大约多少年能回本；数字越大，通常说明价格越贵。"},
    {"term": "股价相对净资产",
     "desc": "股价是公司每股净资产的几倍；倍数越高，通常说明价格越贵。"},
    {"term": "价格和增速比较",
     "desc": "把价格和利润增速放在一起看；小于 1 通常不算贵，越高越依赖高增长。"},
    {"term": "资产周转次数",
     "desc": "公司全部资产在报告期内转了几圈；越高说明资产利用得越充分。"},
    {"term": "年初至今累计",
     "desc": "一季报、半年报、三季报的数据是“年初到报告期末”的累计数，不是单个季度。"},
]


def _clean_cell(raw: str) -> str:
    text = re.sub(r"<[^>]+>", "", raw or "")
    text = _html.unescape(text).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _to_float(raw: str) -> float | None:
    text = _clean_cell(raw).replace(",", "").replace("%", "").strip()
    if text in ("", "--", "-", "—", "N/A", "nan"):
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def parse_fgl(html: str) -> tuple[list[str], dict[str, list[float | None]]]:
    """解析 FGL 表格，返回 (报告期列表, {指标名: [各期值]})，报告期最新在前。"""
    if not html:
        return [], {}
    header = re.search(
        r"<strong>\s*报告日期\s*</strong>\s*</td>(.*?)</tr>", html, re.S)
    periods = re.findall(r"<td[^>]*>\s*(\d{4}-\d{2}-\d{2})\s*</td>",
                         header.group(1)) if header else []
    if not periods:
        return [], {}

    series: dict[str, list[float | None]] = {}
    for row_html in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)
        if len(cells) < 2:
            continue  # 分组标题行只有一格
        label = _clean_cell(cells[0])
        if not label or label == "报告日期" or label in _SECTION_NAMES:
            continue
        values = [_to_float(cell) for cell in cells[1:1 + len(periods)]]
        if len(values) < len(periods):
            values += [None] * (len(periods) - len(values))
        if not any(value is not None for value in values):
            continue
        if label not in series:  # 同名指标保留第一行
            series[label] = values
    return periods, series


def parse_corp(html: str) -> dict[str, str]:
    """从公司概况页提取公司名/主营业务/上市日期等。"""
    if not html:
        return {}
    out: dict[str, str] = {}
    for key, label in _CORP_FIELDS:
        match = re.search(
            rf"{re.escape(label)}\s*[：:]\s*</td>\s*<td[^>]*>(.*?)</td>",
            html, re.S)
        if not match:
            continue
        value = _clean_cell(match.group(1))
        if value:
            out[key] = value[:200]
    return out


def _values(series: dict[str, list[float | None]], aliases: tuple[str, ...],
            count: int) -> list[float | None]:
    for alias in aliases:
        if alias in series:
            return series[alias][:count]
    for alias in aliases:
        for label, values in series.items():
            if alias in label:
                return values[:count]
    return [None] * count


def _latest(values: list[float | None]) -> float | None:
    for value in values:
        if value is not None:
            return value
    return None


def _score_high(value: float | None, bands: list[tuple[float, float]]) -> float:
    """数值越高越好；bands 必须按阈值从高到低排列，最后一项兜底。"""
    if value is None:
        return 50.0
    for threshold, score in bands:
        if value >= threshold:
            return float(score)
    return float(bands[-1][1])


def _score_low(value: float | None, bands: list[tuple[float, float]]) -> float:
    """数值越低越好（如资产负债率）。"""
    if value is None:
        return 50.0
    for threshold, score in bands:
        if value <= threshold:
            return float(score)
    return float(bands[-1][1])


def _score_pe(value: float | None) -> float | None:
    if value is None or value <= 0:
        return None
    return _score_low(value, [(12, 90), (20, 80), (30, 65), (45, 50), (60, 38), (9999, 25)])


def _score_pb(value: float | None) -> float | None:
    if value is None or value <= 0:
        return None
    return _score_low(value, [(1, 85), (2, 75), (3, 65), (5, 50), (8, 38), (9999, 25)])


def _score_peg(pe: float | None, growth: float | None) -> float | None:
    if pe is None or pe <= 0 or growth is None or growth <= 0:
        return None
    return _score_low(pe / growth, [(0.7, 92), (1.0, 80), (1.5, 65), (2, 50), (3, 38), (9999, 25)])


def _weighted(parts: list[tuple[float | None, float]]) -> float:
    valid = [(score, weight) for score, weight in parts if score is not None]
    if not valid:
        return 50.0
    total = sum(weight for _, weight in valid)
    return sum(score * weight for score, weight in valid) / total if total else 50.0


def _pct(value: float | None, digits: int = 2, signed: bool = False) -> str:
    if value is None:
        return "-"
    sign = "+" if signed and value > 0 else ""
    return f"{sign}{value:.{digits}f}%"


def _num(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _yuan(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}元"


def _quarter_label(period: str) -> str:
    """把报告期转成人话：2026年半年报、2026年三季报、2025年报。"""
    try:
        year, month = int(period[:4]), int(period[5:7])
    except (TypeError, ValueError):
        return period
    if month <= 3:
        return f"{year}年一季报"
    if month <= 6:
        return f"{year}年半年报"
    if month <= 9:
        return f"{year}年三季报"
    return f"{year}年报"


def _comment(score: float, good: str, normal: str, weak: str) -> str:
    if score >= 80:
        return good
    if score >= 60:
        return normal
    return weak


def analyze_financials(periods: list[str], series: dict[str, list[float | None]],
                       quote: dict | None = None) -> dict:
    """根据 FGL 指标生成评分、结论、趋势表和风险提示。"""
    if not periods:
        raise ValueError("没有可用的财报报告期")
    count = len(periods)
    data = {key: _values(series, aliases, count) for key, aliases in FIELDS.items()}
    latest = {key: _latest(values) for key, values in data.items()}

    # 营业收入 = 主营业务利润 ÷ 主营业务利润率（FGL 没有直接营收绝对值）
    revenue: list[float | None] = []
    for profit, margin in zip(data["main_profit"], data["main_margin"]):
        if profit is not None and margin is not None and margin > 0:
            revenue.append(profit * 100 / margin / 1e8)  # 亿
        else:
            revenue.append(None)
    data["revenue"] = revenue
    latest["revenue"] = _latest(revenue)

    roe = latest["roe"]
    net_margin = latest["net_margin"]
    main_margin = latest["main_margin"]
    rev_growth = latest["rev_growth"]
    profit_growth = latest["profit_growth"]
    debt = latest["debt_ratio"]
    current = latest["current_ratio"]
    quick = latest["quick_ratio"]
    cash_ratio = latest["cash_ratio"]
    cash_to_profit = latest["cash_to_profit"]
    cfps = latest["cfps"]
    eps = latest["eps"]
    pe = (quote or {}).get("pe")
    pb = (quote or {}).get("pb")
    peg = (pe / profit_growth) if (pe and pe > 0 and profit_growth and profit_growth > 0) else None

    # ── 六维评分 ──
    profit_score = _weighted([
        (_score_high(roe, [(25, 95), (20, 88), (15, 78), (10, 65), (5, 50), (-999, 20)]), 0.40),
        (_score_high(net_margin, [(30, 95), (20, 85), (10, 70), (5, 55), (0, 40), (-999, 20)]), 0.35),
        (_score_high(main_margin, [(40, 95), (25, 85), (15, 72), (8, 60), (0, 45), (-999, 25)]), 0.25),
    ])

    if rev_growth is None or profit_growth is None:
        consistency = 50.0
    elif rev_growth > 0 and profit_growth > 0:
        consistency = 80.0
    elif rev_growth > 0 and profit_growth < 0:
        consistency = 35.0  # 增收不增利
    elif rev_growth < 0 and profit_growth > 0:
        consistency = 45.0
    else:
        consistency = 25.0
    growth_score = _weighted([
        (_score_high(rev_growth, [(30, 95), (15, 82), (5, 70), (0, 55), (-10, 40), (-999, 20)]), 0.40),
        (_score_high(profit_growth, [(30, 95), (15, 82), (5, 70), (0, 55), (-10, 40), (-999, 20)]), 0.40),
        (consistency, 0.20),
    ])

    solvency_score = _weighted([
        (_score_low(debt, [(30, 95), (50, 80), (65, 60), (80, 35), (9999, 15)]), 0.50),
        (_score_high(current, [(2, 90), (1.5, 78), (1, 62), (0.8, 45), (-999, 25)]), 0.25),
        (_score_high(quick, [(1.5, 90), (1, 75), (0.7, 58), (0.5, 42), (-999, 25)]), 0.25),
    ])

    cfps_eps = (cfps / eps) if (cfps is not None and eps is not None and eps > 0) else None
    # 注意：FGL 这一行虽然标了 (%)，实际返回的是 1.54 这类“倍数”，不是 154%
    cash_score = _weighted([
        (_score_high(cash_to_profit, [(1.2, 95), (1.0, 88), (0.8, 78), (0.6, 65), (0.4, 50), (0.2, 35), (-999, 20)]), 0.70),
        (_score_high(cfps_eps, [(1.1, 90), (0.9, 78), (0.7, 65), (0.5, 50), (-999, 30)]), 0.30),
    ])

    efficiency_score = _weighted([
        (_score_high(latest["asset_turnover"], [(1, 90), (0.7, 80), (0.5, 70), (0.3, 58), (0.1, 45), (-999, 30)]), 0.50),
        (_score_low(latest["inventory_days"], [(60, 90), (120, 75), (180, 60), (365, 40), (99999, 25)]), 0.25),
        (_score_low(latest["receivable_days"], [(30, 90), (60, 75), (90, 60), (180, 40), (99999, 25)]), 0.25),
    ])

    pe_score = _score_pe(pe)
    pb_score = _score_pb(pb)
    peg_score = _score_peg(pe, profit_growth)
    valuation_score = _weighted([(pe_score, 0.40), (peg_score, 0.35), (pb_score, 0.25)])

    dimensions: list[dict] = [
        {"key": "profit", "name": "赚钱能力", "icon": "💰", "weight": 25,
         "score": round(profit_score, 1),
         "text": (f"最新一期（{_quarter_label(periods[0])}）：公司用自有资本赚钱的效率 {_pct(roe)}；"
                  f"每 100 元营业收入，扣掉成本费用后净赚 {_yuan(net_margin)}；"
                  f"主营业务每 100 元收入赚 {_yuan(main_margin)}。"
                  + _comment(profit_score, "赚钱能力较强，利润率处于较高水平。",
                             "赚钱能力良好，主业有稳定利润。",
                             "赚钱能力偏弱，收入和利润的转化效率不高。")),
         "metrics": [["自有资本赚钱效率", _pct(roe)],
                     ["每100元收入净赚", _yuan(net_margin)],
                     ["主营每100元收入赚", _yuan(main_margin)]]},
        {"key": "growth", "name": "成长速度", "icon": "📈", "weight": 25,
         "score": round(growth_score, 1),
         "text": (f"收入比去年同期 {_pct(rev_growth, signed=True)}，利润比去年同期 {_pct(profit_growth, signed=True)}。"
                  + (("收入和利润都在增长，成长质量较好。" if rev_growth is not None and profit_growth is not None
                      and rev_growth > 0 and profit_growth > 0 else
                      "收入在增长，但利润反而下降，成本或费用吃掉了新增收入，需留意。" if rev_growth is not None
                      and profit_growth is not None and rev_growth > 0 > profit_growth else
                      "收入和利润都在下降，经营压力较大。" if rev_growth is not None and profit_growth is not None
                      and rev_growth < 0 and profit_growth < 0 else
                      "收入和利润的变化不一致，需结合后续财报继续观察。"))),
         "metrics": [["收入比去年", _pct(rev_growth, signed=True)],
                     ["利润比去年", _pct(profit_growth, signed=True)]]},
        {"key": "solvency", "name": "还债能力", "icon": "🛡️", "weight": 15,
         "score": round(solvency_score, 1),
         "text": (f"借来的钱占全部资产 {_pct(debt)}；手头能快速变现的资产是短期债务的 {_num(current)} 倍，"
                  f"扣除存货后是 {_num(quick)} 倍。"
                  + _comment(solvency_score, "还债压力较小，财务结构比较稳。",
                             "还债能力处于正常范围。",
                             "借的钱偏多，或手头流动资金偏紧，需留意还债压力。")),
         "metrics": [["借来的钱占资产", _pct(debt)],
                     ["短期还债倍数", _num(current) + "倍"],
                     ["扣除存货后", _num(quick) + "倍"]]},
        {"key": "cash", "name": "现金含量", "icon": "💵", "weight": 15,
         "score": round(cash_score, 1),
         "text": (f"账面上每赚 1 元利润，实际收到现金 {_num(cash_to_profit, 2)} 元；"
                  f"每股经营现金 {_num(cfps, 2)} 元。"
                  + _comment(cash_score, "利润的现金含量高，赚到的是真金白银。",
                             "利润的现金含量一般，需持续观察。",
                             "利润里实际收到的现金偏少，利润质量需留意。")),
         "metrics": [["利润收到现金", _num(cash_to_profit, 2) + "倍"],
                     ["每股收到现金", _num(cfps, 2) + "元"]]},
        {"key": "efficiency", "name": "经营效率", "icon": "⚙️", "weight": 10,
         "score": round(efficiency_score, 1),
         "text": (f"公司全部资产在报告期内周转 {_num(latest['asset_turnover'], 2)} 次"
                  f"（年初至今累计），存货平均 {_num(latest['inventory_days'], 1)} 天卖出，"
                  f"货款平均 {_num(latest['receivable_days'], 1)} 天收回。"
                  + _comment(efficiency_score, "资产利用效率较高。",
                             "资产利用效率一般。",
                             "资产利用效率偏低，存货或货款占用时间较长。")),
         "metrics": [["资产周转次数", _num(latest["asset_turnover"], 2) + "次"],
                     ["存货卖出天数", _num(latest["inventory_days"], 1) + "天"],
                     ["货款收回天数", _num(latest["receivable_days"], 1) + "天"]]},
        {"key": "valuation", "name": "价格贵不贵", "icon": "⚖️", "weight": 10,
         "score": round(valuation_score, 1),
         "text": (f"按现在的利润水平，大约 {_num(pe)} 年回本；"
                  f"股价是每股净资产的 {_num(pb)} 倍。"
                  + ("公司当前利润为负或缺少数据，无法计算回本年限；主要看股价相对净资产贵不贵。"
                     if pe is None or pe <= 0 else
                     "利润在下降，价格和增速的匹配关系暂不适用，需结合行业判断。"
                     if peg is None else
                     _comment(valuation_score, "价格相对利润增速不算贵。",
                              "价格处于合理范围。",
                              "价格偏贵，需警惕业绩不达预期时的下跌风险。"))),
         "metrics": [["大约几年回本", (_num(pe) + "年") if pe is not None and pe > 0 else "-"],
                     ["股价相对净资产", (_num(pb) + "倍") if pb is not None else "-"],
                     ["价格和增速比较", _num(peg)]]},
    ]

    overall = sum(dim["score"] * dim["weight"] for dim in dimensions) / 100
    grade = "优秀" if overall >= 80 else "良好" if overall >= 65 else "一般" if overall >= 50 else "偏弱"
    strongest = max(dimensions, key=lambda d: d["score"])
    weakest = min(dimensions, key=lambda d: d["score"])
    summary = (f"综合评分 {overall:.1f} 分（{grade}）。"
               f"六个方面里，{strongest['name']}表现最好（{strongest['score']:.0f} 分），"
               f"{weakest['name']}相对偏弱（{weakest['score']:.0f} 分）。"
               f"最新一期（{_quarter_label(periods[0])}）：自有资本赚钱效率 {_pct(roe)}，"
               f"收入比去年同期 {_pct(rev_growth, signed=True)}，"
               f"利润比去年同期 {_pct(profit_growth, signed=True)}，"
               f"借来的钱占资产 {_pct(debt)}。")

    risks: list[str] = []
    if net_margin is not None and net_margin < 0:
        risks.append("公司当前处于亏损状态，每 100 元收入没有净赚到钱")
    if roe is not None and roe < 5:
        risks.append("用自有资本赚钱的效率偏低，股东投入的回报不强")
    if rev_growth is not None and profit_growth is not None:
        if rev_growth < 0 and profit_growth < 0:
            risks.append("收入和利润都在下降，经营压力较大")
        elif rev_growth > 0 > profit_growth:
            risks.append("收入增长但利润下降，赚的钱反而变少")
    if debt is not None and debt > 70:
        risks.append("借来的钱占资产比例偏高，还债和融资压力需关注")
    if current is not None and current < 1:
        risks.append("手头能快速变现的资产不够覆盖短期债务")
    if cash_ratio is not None and cash_ratio < 50:
        risks.append("现金储备偏低，遇到突发支出时缓冲有限")
    if cash_to_profit is not None and cash_to_profit < 0.5:
        risks.append("账面利润里实际收到的现金偏少，利润质量需观察")
    if pe is not None and pe > 60:
        risks.append("按当前利润算，回本时间偏长，价格偏贵")
    if peg is not None and peg > 2:
        risks.append("价格相对利润增速偏贵，未来需要更高增长来支撑")
    if latest["inventory_days"] is not None and latest["inventory_days"] > 365:
        risks.append("存货平均超过一年才卖出，需关注库存积压")
    if not risks:
        risks.append("暂未发现明显财务风险信号，仍需结合行业和经营情况判断")

    # ── 趋势表（最新报告期在前）──
    trend_specs = [
        ("roe", "自有资本赚钱效率", "%"), ("net_margin", "每100元收入净赚", "元/100元"),
        ("rev_growth", "收入比去年", "%"), ("profit_growth", "利润比去年", "%"),
        ("debt_ratio", "借来的钱占资产", "%"), ("cash_to_profit", "利润收到现金", "倍"),
        ("eps", "每股赚的钱", "元"), ("revenue", "营业收入", "亿"),
    ]
    trend = []
    for key, name, unit in trend_specs:
        values = data.get(key, [])
        trend.append({"key": key, "name": name, "unit": unit,
                      "values": [round(v, 2) if v is not None else None for v in values]})

    return {
        "periods": periods,
        "period_labels": [_quarter_label(p) for p in periods],
        "latest": {key: (round(value, 4) if isinstance(value, float) else value)
                   for key, value in latest.items()},
        "score": round(overall, 1),
        "grade": grade,
        "summary": summary,
        "dimensions": dimensions,
        "trend": trend,
        "risks": risks[:5],
        "glossary": GLOSSARY,
        "peg": round(peg, 2) if peg is not None else None,
    }


def build_fin_report(code: str, market: str, fgl_html: str,
                     corp_html: str = "", quote: dict | None = None) -> dict:
    """组装前端可直接渲染的财报分析响应。"""
    periods, series = parse_fgl(fgl_html)
    if not periods:
        return {"ok": False, "code": code, "error": "未解析到财报报告期，数据源可能异常"}
    corp = parse_corp(corp_html)
    fgl_name_match = re.search(r"<th[^>]*>\s*([^<(]+?)\s*\(\d{6}\)", fgl_html)
    fgl_name = fgl_name_match.group(1).strip() if fgl_name_match else ""
    quote = quote or {}
    analysis = analyze_financials(periods, series, quote)
    return {
        "ok": True,
        "code": code,
        "market": market,
        "name": quote.get("name") or corp.get("company_name") or fgl_name or code,
        "report_date": periods[0],
        "company": {
            "name": corp.get("company_name") or fgl_name or quote.get("name") or code,
            "main_business": corp.get("main_business", ""),
            "listing_date": corp.get("listing_date", ""),
            "establish_date": corp.get("establish_date", ""),
            "registered_capital": corp.get("registered_capital", ""),
            "website": corp.get("website", ""),
            "industry": corp.get("industry", ""),
        },
        "quote": {
            "price": quote.get("price"),
            "change_pct": quote.get("change_pct"),
            "pe": quote.get("pe"),
            "pb": quote.get("pb"),
            "market_cap": quote.get("market_cap"),
            "float_market_cap": quote.get("float_market_cap"),
            "as_of": quote.get("as_of", ""),
        },
        "periods": analysis["periods"],
        "period_labels": analysis["period_labels"],
        "score": analysis["score"],
        "grade": analysis["grade"],
        "summary": analysis["summary"],
        "dimensions": analysis["dimensions"],
        "trend": analysis["trend"],
        "risks": analysis["risks"],
        "glossary": analysis["glossary"],
        "source": "sina_fgl",
    }
