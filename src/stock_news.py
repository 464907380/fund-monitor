# -*- coding: utf-8 -*-
"""个股消息面：抓取东财个股新闻+公告，关键词情绪标注，综合情绪分。"""
from __future__ import annotations

import datetime
import json
import re
from config import get_timeout
from fund_utils import fetch, log

# 时间窗口：新闻近30天，公告近60天（扩大覆盖，避免“暂无相关消息”）
_NEWS_DAYS = 30
_ANN_DAYS = 60
_NEWS_URL = ("https://np-listapi.eastmoney.com/comm/web/getListInfo"
             "?client=web&mTypeAndCode=0.{code}&pageSize=50&type=1")
_ANN_URL = ("https://np-anotice-stock.eastmoney.com/api/security/ann"
            "?sr=-1&page_size=20&page_index=1&ann_type=A&stock_list={code}")


# (正则, 方向+1/-1, 强度0~1, 类别)
_RULES = [
    (r"(被立案|遭立案|立案调查)", -1, 0.9, "监管"),
    (r"(预亏|大幅亏损|商誉减值)", -1, 0.8, "业绩"),
    (r"(业绩不及预期|低于预期)", -1, 0.6, "业绩"),
    (r"(大股东|实控人).{0,6}(减持|卖出)", -1, 0.5, "股东行为"),
    (r"(质押爆仓|强制平仓)", -1, 0.7, "风险"),
    (r"(处罚|罚款)", -1, 0.4, "监管"),
    (r"(下调评级|目标价下调)", -1, 0.4, "研报"),
    (r"(业绩预增|超预期|创新高)", 1, 0.6, "业绩"),
    (r"(中标|签订).{0,10}(合同|协议|订单)", 1, 0.5, "经营"),
    (r"回购股份", 1, 0.45, "管理层信心"),
    (r"(获|拿下).{0,8}(大额|重大).{0,4}订单", 1, 0.55, "经营"),
    (r"(增持|买入).{0,4}(股份|股票)", 1, 0.35, "股东行为"),
    (r"(获批|通过审批|准产)", 1, 0.55, "研发"),
    (r"(产能扩张|新产线|投产)", 1, 0.3, "经营"),
    (r"(政策利好|补贴|税收优惠)", 1, 0.45, "行业政策"),
]

_LONG_WORDS = ("规划", "五年", "中长期", "战略", "转型")


def _parse_ts(s):
    try:
        return datetime.datetime.fromisoformat(s.replace("T", " ")[:19])
    except Exception:
        return None



def fetch_stock_news(code: str) -> list[dict]:
    """抓取单只个股近期新闻和公告，返回带标注的列表。"""
    items = []
    hdr = {"User-Agent": "Mozilla/5.0"}
    timeout = get_timeout("sina_quote", 12)
    now = datetime.datetime.now()
    # 新闻
    try:
        raw = fetch(_NEWS_URL.format(code=code), headers=hdr, timeout=timeout)
        data = json.loads(raw)
        for it in ((data.get("data") or {}).get("list") or []):
            t = str(it.get("Art_Title") or "").strip()
            ts = _parse_ts(str(it.get("Art_ShowTime") or ""))
            if not t or ts is None:
                continue
            if (now - ts).days <= _NEWS_DAYS:
                items.append({"source": "news", "title": t,
                              "published_at": ts.isoformat(timespec="seconds"),
                              "url": str(it.get("Art_Url") or "")})
    except Exception:
        log.warning("stock news fetch fail code=%s", code, exc_info=True)
    # 公告
    try:
        raw = fetch(_ANN_URL.format(code=code), headers=hdr, timeout=timeout)
        data = json.loads(raw)
        for it in (((data.get("data") or {}).get("list")) or [])[:20]:
            t = str(it.get("title") or "").strip()
            nd = str(it.get("notice_date") or "")[:10]
            if not t or not nd:
                continue
            try:
                pub_dt = datetime.datetime.fromisoformat(f"{nd}T00:00:00")
            except ValueError:
                continue
            if (now - pub_dt).days <= _ANN_DAYS:
                items.append({"source": "announce", "title": t,
                              "published_at": f"{nd}T00:00:00", "url": ""})
    except Exception:
        log.warning("公告拉取失败 code=%s", code, exc_info=True)
    # 按时间倒序去重
    seen = set()
    uniq = []
    for it in sorted(items, key=lambda x: x.get("published_at") or "", reverse=True):
        key = re.sub(r"\s+", "", it["title"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(it)
    # 标注
    for it in uniq:
        sc = score_item(it["title"], it["source"])
        it.update(sc)
    return uniq



def score_item(title: str, source: str) -> dict:
    blob = title
    direction = 0
    strength = 0.0
    cats = []
    for pat, dv, imp, cat in _RULES:
        if re.search(pat, blob):
            direction += dv * imp
            strength += imp
            cats.append(cat)
    n = len(cats)
    if n == 0:
        sentiment = 0.0
        cats_out = ["未匹配"]
        confidence = 0.2
    else:
        sentiment = max(-1.0, min(1.0, direction / max(strength, 0.5)))
        cats_out = list(set(cats))
        confidence = min(1.0, 0.4 + 0.15 * n)
    impact = min(1.0, 0.3 + 0.25 * n)
    horizon = "long" if any(w in blob for w in _LONG_HINTS()) else "short"
    return {"sentiment": round(sentiment, 2), "impact": round(impact, 2),
            "confidence": round(confidence, 2), "cats": cats_out,
            "horizon": horizon}


def _LONG_HINTS():
    return ("规划", "五年", "中长期", "战略", "转型")


def composite_sentiment(items: list[dict]) -> dict | None:
    """多条消息合成综合情绪分 [-100,+100]。"""
    now = datetime.datetime.now()
    pos = neg = den = 0.0
    for it in items:
        try:
            age_h = max(0.0, (now - datetime.datetime.fromisoformat(
                it["published_at"])).total_seconds() / 3600.0)
        except (ValueError, TypeError):
            continue
        # 30 天衰减窗口
        decay = max(0.0, 1.0 - age_h / (24.0 * _NEWS_DAYS))
        if decay <= 0:
            continue
        w = it.get("impact", 0.3) * it.get("confidence", 0.5) * decay
        s = it.get("sentiment", 0.0)
        if s > 0:
            pos += s * w
        elif s < 0:
            neg += abs(s) * w * 1.3              # 利空放大
        den += w
    if den <= 0:
        # 有消息但全是中性时返回中性分，避免前端误判“无消息”
        if items:
            return {"score": 0.0, "pos_weight": 0.0, "neg_weight": 0.0,
                    "total_items": len(items)}
        return None

    raw = (pos - neg) / den                      # -1 ~ +1（不对称）
    score = max(-100.0, min(100.0, raw * 100.0))
    return {"score": round(score, 1), "pos_weight": round(pos, 2),
            "neg_weight": round(neg, 2), "total_items": len(items)}