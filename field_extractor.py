# -*- coding: utf-8 -*-
"""LLM 合同字段提取：走 OpenAI 兼容接口（默认智谱 GLM）。"""
import json
import re
import requests

DEFAULT_SUBMITTER = "杨昊"

PROMPT = """你是合同信息抽取助手（我方为砼联科技及其关联公司）。请从下面的合同全文中提取字段，严格输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。字段定义：
- contract_name: 合同名称/标题（优先取合同首页标题）
- project_id: 项目编号/合同编号（合同编号、项目编号等原文标识；没有则输出 null）
- counterparty: 合同相对方公司全称（甲乙双方中不属于砼联科技/我方的那一方；双方都不是砼联时取甲方；没有则输出 null）
- sign_date: 合同签署时间，保留原文写法（如"2024年3月15日"）；签署栏为空或全文未出现签署日期则输出 null
- expire_date: 合同到期/终止时间原文；没有明确到期时间则输出 null
- amount: 合同总金额，纯数字（单位：元，去掉千分位逗号、￥和"元"等单位符号）；合同按单价×数量结算或金额无法确定则输出 null
- payment_terms: 付款周期/结算付款方式，用一句话概括原文约定；没有则输出 null
- payment_days: 付款周期折算成天数（数字：从应付款到实际付款的间隔天数，按"每月20-25日申报、收到发票后10个工作日付款"这类约定估算，如 25；无法折算则输出 null）
- volume: 合同总签约量/供货量原文（保留单位，如"5000方"、"12000吨"、"约3万方"；没有则输出 null）
- breach_terms: 违约责任内容，摘取关键违约条款要点（违约金比例、赔偿上限等），多条用分号连接；没有则输出 null

合同全文：
"""


def extract_fields(text: str, base_url: str, api_key: str, model: str, timeout: int = 90) -> dict:
    """调用 LLM 提取合同字段，返回统一字段 dict；失败抛 RuntimeError。"""
    if not api_key:
        raise RuntimeError("未配置 LLM API Key，请在 Streamlit secrets 的 [llm] 段填写 api_key")

    # 截断超长合同，避免超出模型上下文
    content = text[:30000]
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你只输出 JSON，不输出任何其他内容。"},
            {"role": "user", "content": PROMPT + content},
        ],
        "temperature": 0.1,
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except requests.Timeout as e:
        raise RuntimeError(f"LLM 请求超时（{timeout}s），请稍后重试") from e
    except Exception as e:
        raise RuntimeError(f"LLM 接口调用失败：{e}") from e

    try:
        raw = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as e:
        raise RuntimeError(f"LLM 返回格式异常：{json.dumps(data, ensure_ascii=False)[:300]}") from e

    parsed = _parse_json(raw)
    if parsed is None:
        raise RuntimeError(f"LLM 未返回有效 JSON：{raw[:300]}")

    fields = {
        "contract_name": _clean(parsed.get("contract_name")),
        "project_id": _clean(parsed.get("project_id")),
        "counterparty": _clean(parsed.get("counterparty")),
        "sign_date": _clean(parsed.get("sign_date")),
        "expire_date": _clean(parsed.get("expire_date")),
        "amount": _to_number(parsed.get("amount")),
        "payment_terms": _clean(parsed.get("payment_terms")),
        "payment_days": _to_number(parsed.get("payment_days")),
        "volume": _clean(parsed.get("volume")),
        "breach_terms": _clean(parsed.get("breach_terms")),
        "submitter": DEFAULT_SUBMITTER,
    }
    return fields


def _parse_json(raw: str):
    """从模型输出中提取 JSON 对象，兼容 markdown 代码块包裹。"""
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", raw)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                return None
    return None


def _clean(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def _to_number(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        v = v.replace(",", "").replace("，", "").replace("￥", "").replace("¥", "").strip()
        m = re.search(r"-?\d+(?:\.\d+)?", v)
        if m:
            return float(m.group(0))
    return None
