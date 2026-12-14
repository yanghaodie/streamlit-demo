# -*- coding: utf-8 -*-
"""规则版合同字段提取（不依赖 LLM）：正则 + 启发式，适配常见供货/采购类合同。

与 field_extractor.extract_fields 返回同构的字段 dict，可作为
LLM 不可用（未配置 / 网络不通）时的降级方案。
"""
import re

DEFAULT_SUBMITTER = "杨昊"
OUR_SIDE = "砼联"  # 我方公司关键字

COMPANY_RE = r"[\u4e00-\u9fa5A-Za-z0-9（）()]{2,40}?(?:有限公司|有限责任公司|股份[有限]*公司|集团[^，。；\n]{0,20}|合伙企业|[厂矿场站院]|事业部)"
DATE_RE = r"\d{4}\s*[年\-/.]\s*\d{1,2}\s*[月\-/.]\s*\d{1,2}\s*日?"
MONEY_RE = re.compile(r"[￥¥]?\s*([\d,，]+(?:\.\d+)?)\s*(万元|元)")
UNIT_LINE_RE = re.compile(r"^(m3|m³|方|吨|立方米|kg|千克|t)$", re.I)
NUM_LINE_RE = re.compile(r"^[\d,，.]+$")


def extract_fields(text: str) -> dict:
    """从合同全文提取字段，返回与 LLM 版同构的 dict。"""
    lines = [l.strip() for l in (text or "").split("\n") if l.strip()]
    return {
        "contract_name": _contract_name(lines),
        "project_id": _project_id(lines),
        "counterparty": _counterparty(lines),
        "sign_date": _sign_date(text),
        "expire_date": _expire_date(text),
        "amount": _amount(lines),
        "payment_terms": _payment_terms(text),
        "payment_days": _payment_days(text),
        "volume": _volume(lines),
        "breach_terms": _breach_terms(text),
        "submitter": DEFAULT_SUBMITTER,
    }


# ---------------- 合同名称：取标题区第一个含 合同/协议 的行 ----------------
def _contract_name(lines):
    for l in lines[:15]:
        if re.search(r"(合同|协议|订单)", l) and 4 <= len(l) <= 50:
            return l
    for l in lines[:5]:
        if len(l) >= 4:
            return l[:50]
    return None


# ---------------- 项目/合同编号：只认文档头部的编号 ----------------
def _project_id(lines):
    for l in lines[:20]:
        m = re.search(r"(?:合同|项目)\s*(?:编号|号码|流水号)\s*[:：]?\s*([A-Za-z0-9\-—_/]{5,})", l)
        if m:
            return m.group(1)
        m = re.match(r"(?:合同|项目)编号\s*[:：]?\s*([A-Za-z0-9\-—_/]{5,})$", l)
        if m:
            return m.group(1)
    return None


# ---------------- 相对方：解析甲方/乙方，取非我方 ----------------
def _counterparty(lines):
    parties = {}
    for l in lines:
        m = re.search(
            r"(?:需方|供方|买方|卖方)?[（(]?\s*(甲方|乙方)\s*[)）]?\s*(?:单位)?\s*[:：]\s*(.+)$", l
        )
        if not m:
            continue
        role, name = m.group(1), m.group(2).strip()
        name = re.split(r"[（(]\s*以下简称|[（(]\s*即", name)[0].strip()
        if not re.search(COMPANY_RE, name):
            continue
        # 取首次出现的甲方/乙方
        parties.setdefault(role, name)
    if not parties:
        return None
    for role in ("甲方", "乙方"):
        name = parties.get(role)
        if name and OUR_SIDE not in name:
            return name
    # 都不是/都是我方：取甲方
    return parties.get("甲方") or parties.get("乙方")


# ---------------- 签署日期：须有真实数字（空栏不匹配） ----------------
def _sign_date(text):
    m = re.search(r"(?:签订|签署|签字|订立)\s*(?:日)?\s*期?\s*[:：]?\s*(" + DATE_RE + r")", text)
    if m:
        return m.group(1)
    return None


# ---------------- 到期/终止时间：保留原文写法 ----------------
def _expire_date(text):
    for pat in (
        r"(?:到期|终止|截止|履行期限|有效期)[^\n。；]{0,25}?(?P<d>" + DATE_RE + r")",
        r"[至到]\s*(?P<d>" + DATE_RE + r")",
        r"有效期[^\n。；]{0,15}?(?P<y>\d+)\s*年",
    ):
        m = re.search(pat, text)
        if m:
            return m.group("d") or f"有效期{m.group('y')}年"
    return None


# ---------------- 合同金额：优先含"合同金额/总金额/合计/价款"的行 ----------------
def _amount(lines):
    kw = re.compile(r"(合同金额|总金额|货款总额|总?价[款格]|合计|暂定总价)")
    noise = re.compile(r"(单价|/吨|/方|/m3|/m³|每方|每吨|罚款|违约金|赔偿|扣减|调差|信息价)")
    candidates = []
    for l in lines:
        money = MONEY_RE.search(l)
        if not money or noise.search(l):
            continue
        val = float(money.group(1).replace(",", "").replace("，", ""))
        if money.group(2) == "万元":
            val *= 10000
        if val < 100:  # 过滤税费/小额违约金等噪音
            continue
        candidates.append((1 if kw.search(l) else 0, val))
    if not candidates:
        return None
    candidates.sort(key=lambda x: -x[0])  # 关键词行优先
    return round(candidates[0][1], 2)


# ---------------- 付款方式：摘取含 付款/结算/支付 的句子 ----------------
def _payment_terms(text):
    sents = re.split(r"[。；;\n]", text)
    picked, kw_first = [], re.compile(r"(结算付款|付款约定|付款方式|支付方式)")
    for s in sents:
        s = s.strip()
        if not s or not re.search(r"(付款|支付|结算)", s) or len(s) < 15:
            continue
        picked.append((1 if kw_first.search(s) else 0, s))
    if not picked:
        return None
    picked.sort(key=lambda x: -x[0])
    out = "；".join(s for _, s in picked[:3])
    return out[:220] or None


# ---------------- 付款周期折算天数：工作日×1.4，月度申报再+5 ----------------
def _payment_days(text):
    m = re.search(r"(?:结算|发票|确认|对账)[^\d\n]{0,30}?(\d+)\s*个?\s*工作日", text)
    if not m:
        m = re.search(r"(\d+)\s*个?\s*工作日[^\n。；]{0,15}?(?:内)?(?:付款|支付)", text)
    if not m:
        return None
    days = int(m.group(1)) * 1.4
    if re.search(r"每月\s*[【\[]?\s*\d+\s*[】\]]?\s*[日号]\s*[至到\-—~]\s*[【\[]?\s*\d+\s*[】\]]?\s*[日号]", text):
        days += 5  # 申报到结算的月度窗口
    return round(days)


# ---------------- 签约量：表格"单位列+数字列"求和，或正文约X万方 ----------------
def _volume(lines):
    # 优先：合计/总计 行后的第一个数字（表格常见「合计 | 总数量 | 总金额」）
    last_unit = None
    for i, l in enumerate(lines):
        if re.match(r"^(合\s*计|总\s*计|总合计|小计)$", l):
            for j in range(i + 1, min(i + 4, len(lines))):
                if NUM_LINE_RE.match(lines[j]):
                    t = float(lines[j].replace(",", "").replace("，", ""))
                    if last_unit:
                        t = int(t) if t == int(t) else t
                        return f"{t}{last_unit}"
                    return str(int(t)) if t == int(t) else str(t)
        if UNIT_LINE_RE.match(l):
            last_unit = l
    # 兜底：单位列下一行是数字，逐行求和
    unit, total = None, 0.0
    for i, l in enumerate(lines):
        if UNIT_LINE_RE.match(l):
            unit = l
            if i + 1 < len(lines) and NUM_LINE_RE.match(lines[i + 1]):
                total += float(lines[i + 1].replace(",", "").replace("，", ""))
    if unit and total > 0:
        t = int(total) if total == int(total) else total
        return f"{t}{unit}"
    m = re.search(r"(?:约|共计?|总)?\s*([\d,，.]+)\s*万?\s*(方|立方[米]?|m3|m³|吨|t)", text_of(lines))
    if m:
        return m.group(0).strip()
    return None


def text_of(lines):
    return "\n".join(lines)


# ---------------- 违约责任：摘取含违约金/罚款/赔偿的句子 ----------------
def _breach_terms(text):
    sents = re.split(r"[。；;\n]", text)
    picked = []
    for s in sents:
        s = s.strip()
        if not re.search(r"(违约金|罚款|倍扣减|赔偿)", s) or len(s) < 15:
            continue
        picked.append(s[:90])
        if len(picked) >= 4:
            break
    if not picked:
        return None
    return "；".join(picked)[:320]
