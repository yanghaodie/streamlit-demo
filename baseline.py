# -*- coding: utf-8 -*-
"""基线规则比对：解析合同日期 + 依据基线规则判定风险等级。"""
import re
from datetime import date


def _txt(v):
    if v is None:
        return None
    if isinstance(v, list):
        v = "".join(str(x) for x in v)
    s = str(v).strip()
    return s or None


def parse_cn_date(s):
    """解析合同里的中文/常见日期写法，失败返回 None。"""
    s = _txt(s)
    if not s:
        return None
    m = re.search(r"(\d{4})\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.search(r"(\d{4})\s*[年./\-]\s*(\d{1,2})\s*月?", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), 1)
        except ValueError:
            return None
    return None


def check_baseline(f: dict, rules: dict):
    """基于基线规则比对，返回 (风险等级, 触发明细列表)。

    f: field_extractor 输出的字段 dict
    rules: {"规则名称": {"enabled": bool, "threshold": num|None, ...}}
    """
    alerts, watches = [], []

    r = rules.get("金额超阈值")
    if r and r["enabled"] and r["threshold"] and f.get("amount"):
        if f["amount"] > r["threshold"] * 10000:
            alerts.append(f"合同金额 {f['amount']:,.0f} 元，超过基线阈值 {r['threshold']:,.0f} 万元")

    r = rules.get("付款周期过长")
    if r and r["enabled"] and r["threshold"] and f.get("payment_days"):
        if f["payment_days"] > r["threshold"]:
            alerts.append(f"付款周期约 {f['payment_days']:.0f} 天，超过基线阈值 {r['threshold']:.0f} 天")

    r = rules.get("到期临近提醒")
    if r and r["enabled"] and r["threshold"]:
        exp = parse_cn_date(f.get("expire_date"))
        if exp:
            days_left = (exp - date.today()).days
            if days_left < 0:
                alerts.append(f"合同已过到期日（{f['expire_date']}）")
            elif days_left <= r["threshold"]:
                watches.append(f"距到期仅 {days_left} 天（{f['expire_date']}），不足基线 {r['threshold']:.0f} 天")

    r = rules.get("签署状态异常")
    if r and r["enabled"] and not f.get("sign_date"):
        alerts.append("合同未填写签署时间，签署状态异常")

    if alerts:
        return "预警", alerts + watches
    if watches:
        return "关注", watches
    return "正常", []
