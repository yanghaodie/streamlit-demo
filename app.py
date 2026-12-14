# -*- coding: utf-8 -*-
"""合同管理后台：上传识别 → 字段提取 → 飞书台账 → 基线比对 → 机器人预警。"""
import hashlib
import re
from datetime import datetime

import streamlit as st
import pandas as pd

import contract_parser
import field_extractor
import rule_extractor
import feishu_client
from baseline import check_baseline

# ---------------- 页面配置 ----------------
st.set_page_config(page_title="合同管理后台", page_icon="📑", layout="wide")


# ---------------- 配置读取 ----------------
def _sec(section: str, key: str, default=None):
    try:
        return st.secrets[section][key]
    except Exception:
        return default


# 台账所在的飞书 Base（可被 secrets 覆盖）
BASE_APP_TOKEN = _sec("feishu", "base_app_token", "GRYLb7xSiaAVuIsa2xXc9vCcnJf")
LEDGER_TABLE_ID = _sec("feishu", "ledger_table_id", "tblpRgIR25AfkSpf")
CONFIG_TABLE_ID = _sec("feishu", "config_table_id", "tbleeeOaasauB5WP")

FEISHU_APP_ID = _sec("feishu", "app_id")
FEISHU_APP_SECRET = _sec("feishu", "app_secret")
FEISHU_WEBHOOK = _sec("feishu", "webhook")

LLM_BASE_URL = _sec("llm", "base_url", "https://open.bigmodel.cn/api/paas/v4")
LLM_API_KEY = _sec("llm", "api_key")
LLM_MODEL = _sec("llm", "model", "glm-4-flash")


def _txt(v):
    """Base 字段值规整为文本（兼容富文本 segments / str / number）。"""
    if v is None:
        return None
    if isinstance(v, list):
        parts = []
        for x in v:
            if isinstance(x, dict):
                parts.append(str(x.get("text") or x.get("name") or ""))
            else:
                parts.append(str(x))
        v = "".join(parts)
    s = str(v).strip()
    return s or None


# ---------------- 基线比对（见 baseline.py） ----------------


# ---------------- 飞书数据访问 ----------------
def _token():
    return feishu_client.get_tenant_token(FEISHU_APP_ID, FEISHU_APP_SECRET)


@st.cache_data(ttl=30, show_spinner=False)
def load_rules() -> dict:
    token = _token()
    recs = feishu_client.list_records(BASE_APP_TOKEN, CONFIG_TABLE_ID, token)
    rules = {}
    for r in recs:
        f = r["fields"]
        name = _txt(f.get("规则名称"))
        if not name:
            continue
        rules[name] = {
            "record_id": r["record_id"],
            "enabled": bool(f.get("是否启用")),
            "threshold": f.get("阈值"),
            "unit": _txt(f.get("单位")),
            "desc": _txt(f.get("说明")),
        }
    return rules


@st.cache_data(ttl=30, show_spinner=False)
def load_ledger() -> list:
    token = _token()
    recs = feishu_client.list_records(BASE_APP_TOKEN, LEDGER_TABLE_ID, token)
    rows = []
    for r in recs:
        f = r["fields"]
        rows.append({
            "标准项目名称": _txt(f.get("标准项目名称")) or "（未命名）",
            "项目ID": _txt(f.get("项目ID")) or "—",
            "标准团队": _txt(f.get("标准团队")) or "—",
            "商业模式": _txt(f.get("商业模式")) or "—",
            "合同首见发起人": _txt(f.get("合同首见发起人")) or "—",
            "状态": _txt(f.get("状态")) or "—",
            "合同数": f.get("合同数"),
            "销售合同数": f.get("销售合同数"),
            "采购合同数": f.get("采购合同数"),
            "合同金额(万·已纳入)": f.get("合同金额(万·已纳入)"),
            "最早签约日": _txt(f.get("最早签约日")) or "—",
            "最晚签约日": _txt(f.get("最晚签约日")) or "—",
            "签订年月": _txt(f.get("签订年月")) or "—",
            "签约量(方/吨)": _txt(f.get("签约量(方/吨)")) or "—",
            "相对方(首见)": _txt(f.get("相对方(首见)")) or "—",
            "最早执行日": _txt(f.get("最早执行日")) or "—",
            "用印率": _txt(f.get("用印率")) or "—",
            "付款方式(首见)": _txt(f.get("付款方式(首见)")) or "—",
            "合同截止日": _txt(f.get("合同截止日")) or "—",
            "结算用章(首见)": _txt(f.get("结算用章(首见)")) or "—",
            "结算明细数": f.get("结算明细数"),
            "销售额(元·待核)": f.get("销售额(元·待核)"),
            "毛利(元·待核)": f.get("毛利(元·待核)"),
            "采购额(元)": f.get("采购额(元)"),
            "销售数量(吨/方)": _txt(f.get("销售数量(吨/方)")) or "—",
            "客户数": f.get("客户数"),
            "供方数": f.get("供方数"),
            "收入明细数": f.get("收入明细数"),
            "营业收入(万)": f.get("营业收入(万)"),
            "采购额不含税(元)": f.get("采购额不含税(元)"),
            "销售额含税(元)": f.get("销售额含税(元)"),
            "客户数(去重)": f.get("客户数(去重)"),
            "违约责任(首见)": _txt(f.get("违约责任(首见)")) or "—",
            "文件名": _txt(f.get("文件名")) or "—",
            "录入时间": _txt(f.get("录入时间")) or "—",
            "风险等级": _txt(f.get("风险等级")) or "未评估",
            "预警详情": _txt(f.get("预警详情")) or "",
            "record_id": r["record_id"],
        })
    rows.sort(key=lambda x: x["录入时间"], reverse=True)
    return rows


def sign_ym(s):
    """从签署时间提取签订年月（YYYY-MM），失败返回 None。"""
    s = _txt(s)
    if not s:
        return None
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})", s) or re.search(r"(\d{4})[-./](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return None


# ---------------- 消息推送 / 结果渲染 ----------------
def push_message(fields: dict, level: str, details: list):
    """拼接并推送飞书机器人消息。"""
    emoji = {"预警": "🚨", "关注": "⚠️", "正常": "✅"}[level]
    amount = fields.get("amount")
    amount_str = f"{amount / 10000:,.2f} 万元" if amount else "未明确"
    lines = [
        f"📑 合同名称：{fields.get('contract_name') or '（未识别）'}",
        f"🏷 项目编号：{fields.get('project_id') or '—'}",
        f"🤝 相对方：{fields.get('counterparty') or '—'}",
        f"👤 提交人：{fields.get('submitter') or '—'}",
        f"📅 签约日：{fields.get('sign_date') or '未填写'}",
        f"💰 合同金额：{amount_str}",
        f"📦 签约量：{fields.get('volume') or '—'}",
        f"💳 付款方式：{fields.get('payment_terms') or '未明确'}",
        f"⏰ 合同截止日：{fields.get('expire_date') or '未明确'}",
        "",
        f"{emoji} 风险等级：{level}",
    ]
    lines += [f"· {d}" for d in details] if details else ["· 未触发任何基线规则"]
    title = {"预警": "🚨 合同风险预警", "关注": "⚠️ 合同风险提醒", "正常": "✅ 合同识别完成"}[level]
    try:
        feishu_client.send_webhook(FEISHU_WEBHOOK, title, lines)
    except Exception as e:
        st.warning(f"机器人消息推送失败：{e}")


def render_result(res: dict):
    """识别结果卡片。"""
    f, level, details = res["fields"], res["level"], res["details"]
    st.subheader("识别结果")
    amount = f.get("amount")

    c1, c2 = st.columns([3, 2])
    with c1:
        st.markdown(
            f"""
| 字段 | 识别内容 |
|---|---|
| 合同名称 | {f.get('contract_name') or '—'} |
| 项目编号 | {f.get('project_id') or '—'} |
| 相对方 | {f.get('counterparty') or '—'} |
| 签约日 | {f.get('sign_date') or '—'} |
| 合同金额 | {f'{amount / 10000:,.2f} 万元' if amount else '—'} |
| 签约量 | {f.get('volume') or '—'} |
| 付款方式 | {f.get('payment_terms') or '—'} |
| 合同截止日 | {f.get('expire_date') or '—'} |
| 提交人 | {f.get('submitter') or '—'} |
            """
        )
        with st.expander("违约责任条款（点击展开）"):
            st.write(f.get("breach_terms") or "未识别到违约责任条款")
    with c2:
        if level == "预警":
            st.error(f"**风险等级：{level}**")
        elif level == "关注":
            st.warning(f"**风险等级：{level}**")
        else:
            st.success(f"**风险等级：{level}**")
        if details:
            st.markdown("**触发规则：**")
            for d in details:
                st.markdown(f"- {d}")
        else:
            st.caption("未触发任何基线规则")


# ---------------- 样式 ----------------
st.markdown("""
<style>
    .block-container {padding-top: 1.5rem; max-width: 1200px;}
    h1 {padding-bottom: 0.2rem;}
    div[data-testid="stMetric"] {
        background: linear-gradient(135deg, rgba(80,130,255,.06), rgba(80,130,255,.02));
        border: 1px solid rgba(80,130,255,.15);
        border-radius: 12px; padding: 14px 18px;
    }
    div[data-testid="stFileUploaderDropzone"] {
        border-radius: 12px; border: 2px dashed rgba(120,120,140,.4);
    }
    .cfg-badge {display:inline-block; margin-right:14px; font-size:.85rem;}
    .cfg-ok {color:#1a9850;} .cfg-miss {color:#d73027;}
</style>
""", unsafe_allow_html=True)

# ---------------- 页头 ----------------
st.title("📑 合同管理后台")
st.caption("上传合同自动识别 → 关键字段提取 → 飞书台账沉淀 → 基线风险比对 → 机器人消息预警")

cfg = [
    ("LLM 智能提取（可选，未配置走规则）", bool(LLM_API_KEY)),
    ("飞书应用（台账读写）", bool(FEISHU_APP_ID and FEISHU_APP_SECRET)),
    ("机器人 Webhook", bool(FEISHU_WEBHOOK)),
]
st.markdown(
    " ".join(
        f'<span class="cfg-badge {"cfg-ok" if ok else "cfg-miss"}">{"● " if ok else "○ "}{name}'
        f'{" 已连接" if ok else " 未配置"}</span>'
        for name, ok in cfg
    ),
    unsafe_allow_html=True,
)
st.divider()

tab_upload, tab_ledger, tab_rules = st.tabs(["📤 合同上传", "📚 台账总览", "⚙️ 基线设置"])

# ================= Tab 1：合同上传 =================
with tab_upload:
    st.subheader("上传合同文件")
    uploaded = st.file_uploader("支持 PDF / Word（.docx）合同文件，上传后自动识别并入库", type=["pdf", "docx"])
    submitter = st.text_input("合同提交人（默认杨昊）", value=field_extractor.DEFAULT_SUBMITTER, max_chars=20)

    if uploaded is not None:
        file_bytes = uploaded.getvalue()
        file_hash = hashlib.md5(file_bytes).hexdigest()
        new_key = f"{uploaded.name}:{file_hash}"

        if st.session_state.get("processed_key") == new_key:
            st.info("该文件已处理完成（下方为识别结果）。上传新文件后会自动重新识别。")
        else:
            st.session_state["processed_key"] = new_key
            try:
                rules = load_rules()
            except Exception as e:
                rules = {}
                st.warning(f"基线规则读取失败，本次跳过比对：{e}")

            try:
                with st.status("合同处理中…", expanded=True) as status:
                    st.write("📄 第 1 步：解析文件文本…")
                    text = contract_parser.extract_text(file_bytes, uploaded.name)
                    st.write(f"   提取到 {len(text)} 字文本")

                    if LLM_API_KEY:
                        st.write("🤖 第 2 步：LLM 提取合同关键字段…")
                        try:
                            fields = field_extractor.extract_fields(
                                text, LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
                            )
                        except Exception as e:
                            st.warning(f"LLM 提取失败（{e}），已降级为内置规则提取")
                            fields = rule_extractor.extract_fields(text)
                    else:
                        st.write("🔍 第 2 步：规则提取合同关键字段（未配置 LLM，走内置规则）…")
                        fields = rule_extractor.extract_fields(text)
                    fields["submitter"] = submitter.strip() or field_extractor.DEFAULT_SUBMITTER

                    st.write("📏 第 3 步：基线风险比对…")
                    level, details = check_baseline(fields, rules)

                    st.write("💾 第 4 步：写入飞书台账…")
                    amount = fields.get("amount")
                    sign = fields.get("sign_date")
                    record_fields = {
                        "项目ID": fields.get("project_id"),
                        "标准项目名称": fields.get("contract_name") or uploaded.name.rsplit(".", 1)[0],
                        "合同首见发起人": fields["submitter"],
                        "合同金额(万·已纳入)": round(amount / 10000, 2) if amount else None,
                        "最早签约日": sign,
                        "最晚签约日": sign,
                        "签订年月": sign_ym(sign),
                        "签约量(方/吨)": fields.get("volume"),
                        "相对方(首见)": fields.get("counterparty"),
                        "付款方式(首见)": fields.get("payment_terms"),
                        "合同截止日": fields.get("expire_date"),
                        "违约责任(首见)": fields.get("breach_terms"),
                        "文件名": uploaded.name,
                        "录入时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "风险等级": level,
                        "预警详情": "；".join(details) if details else None,
                    }
                    record_id = feishu_client.create_record(
                        BASE_APP_TOKEN, LEDGER_TABLE_ID, _token(), record_fields
                    )
                    st.write(f"   已入库（{record_id}）")
                    load_ledger.clear()

                    st.write("📣 第 5 步：机器人推送识别结果…")
                    push_message(fields, level, details)
                    status.update(label="✅ 合同处理完成", state="complete", expanded=False)

                st.session_state["last_result"] = {
                    "fields": fields, "level": level, "details": details, "filename": uploaded.name,
                }
            except Exception as e:
                st.session_state["last_result"] = None
                st.error(f"处理失败：{e}")

    # 展示最近一次识别结果
    res = st.session_state.get("last_result")
    if res:
        st.divider()
        render_result(res)


# ================= Tab 2：台账总览 =================
with tab_ledger:
    st.subheader("合同台账（飞书多维表格）")
    if st.button("🔄 刷新台账"):
        load_ledger.clear()
        load_rules.clear()
    if not (FEISHU_APP_ID and FEISHU_APP_SECRET):
        st.warning("尚未配置飞书自建应用凭证（app_id / app_secret），无法读取台账。请先在 Streamlit secrets 中完成配置。")
    else:
        try:
            rows = load_ledger()
        except Exception as e:
            rows = None
            st.error(f"台账读取失败：{e}")

        if rows is not None:
            if not rows:
                st.info("台账暂无记录，去「合同上传」页上传第一份合同吧。")
            else:
                levels = [r["风险等级"] for r in rows]
                amounts = [r["合同金额(万·已纳入)"] or 0 for r in rows]
                m1, m2, m3, m4, m5 = st.columns(5)
                m1.metric("项目总数", len(rows))
                m2.metric("🚨 预警", levels.count("预警"))
                m3.metric("⚠️ 关注", levels.count("关注"))
                m4.metric("✅ 正常", levels.count("正常"))
                m5.metric("累计合同金额(万元)", f"{sum(amounts):,.1f}")

                df = pd.DataFrame(rows).drop(columns=["record_id"])
                st.dataframe(df, use_container_width=True, hide_index=True)
                st.caption("台账源数据：飞书多维表格「合同标准字段 / 合同台账」")


# ================= Tab 3：基线设置 =================
with tab_rules:
    st.subheader("基线规则设置（保存在飞书，全局生效）")
    if not (FEISHU_APP_ID and FEISHU_APP_SECRET):
        st.warning("尚未配置飞书自建应用凭证，无法读取基线。请先在 Streamlit secrets 中完成配置。")
    else:
        try:
            rules = load_rules()
        except Exception as e:
            rules = None
            st.error(f"基线读取失败：{e}")

        if rules is not None:
            if not rules:
                st.info("基线配置表为空，请在飞书 Base「基线配置」表中添加规则。")
            else:
                edited = {}
                with st.form("baseline_form"):
                    for name, r in rules.items():
                        c1, c2, c3 = st.columns([4, 1, 2])
                        desc_html = f'<br><span style="color:gray;font-size:.85em">{r["desc"]}</span>' if r["desc"] else ""
                        c1.markdown(f"**{name}**{desc_html}", unsafe_allow_html=True)
                        enabled = c2.checkbox("启用", value=r["enabled"], key=f"en_{r['record_id']}")
                        if r["threshold"] is not None:
                            th = c3.number_input(
                                f"阈值（{r['unit'] or '—'}）", min_value=0.0,
                                value=float(r["threshold"]), step=1.0, key=f"th_{r['record_id']}",
                            )
                        else:
                            c3.caption("无阈值")
                            th = None
                        edited[name] = {"record_id": r["record_id"], "enabled": enabled, "threshold": th}
                    submitted = st.form_submit_button("💾 保存基线设置", use_container_width=True)

                if submitted:
                    try:
                        token = _token()
                        for v in edited.values():
                            update = {"是否启用": v["enabled"]}
                            if v["threshold"] is not None:
                                update["阈值"] = v["threshold"]
                            feishu_client.update_record(BASE_APP_TOKEN, CONFIG_TABLE_ID, token, v["record_id"], update)
                        load_rules.clear()
                        st.toast("基线设置已保存", icon="✅")
                    except Exception as e:
                        st.error(f"保存失败：{e}")
