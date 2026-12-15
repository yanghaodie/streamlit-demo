# -*- coding: utf-8 -*-
"""合同管理后台：上传识别 → 字段提取 → 飞书台账 → 基线比对 → 机器人预警。"""
import base64
import hashlib
import re
from datetime import datetime
from pathlib import Path

import streamlit as st
import pandas as pd
from PIL import Image

import contract_parser
import field_extractor
import rule_extractor
import feishu_client
from baseline import check_baseline

# ---------------- 页面配置 ----------------
ASSETS_DIR = Path(__file__).parent / "assets"
BACKGROUND_PNG = ASSETS_DIR / "background.png"  # 页面背景原图
BACKGROUND_JPG = ASSETS_DIR / "background.jpg"  # 压缩版（用于内联平铺）

if not BACKGROUND_JPG.exists():
    Image.open(BACKGROUND_PNG).convert("RGB").save(BACKGROUND_JPG, "JPEG", quality=80, optimize=True)

st.set_page_config(page_title="合同管理后台", layout="wide")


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


# ---------------- 样式：简约 iOS 风 + 背景平铺 ----------------
_bg_uri = "data:image/jpeg;base64," + base64.b64encode(BACKGROUND_JPG.read_bytes()).decode()

_CSS = """
.stApp {
    background-image: url("__BG_URI__");
    background-size: 1920px auto;
    background-repeat: repeat;
    background-attachment: fixed;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display",
                 "Helvetica Neue", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    color: #1c1c1e;
}
/* 布局：内容整体在屏幕居中 */
.block-container {
    display: flex;
    flex-direction: column;
    align-items: center;
    min-height: calc(100vh - 5.5rem);
    padding-top: 1.1rem;
    padding-bottom: 4rem;
}
.stHeader { background-color: transparent; }

/* Tab 及其内容：整体卡片，屏幕居中 */
[data-testid="stTabs"] {
    width: min(960px, 100%);
    background: rgba(255, 255, 255, .93);
    -webkit-backdrop-filter: blur(24px) saturate(180%);
    backdrop-filter: blur(24px) saturate(180%);
    border: 1px solid rgba(255, 255, 255, .8);
    border-radius: 24px;
    box-shadow: 0 10px 40px rgba(31, 45, 92, .14);
    padding: 16px 20px 24px;
    margin: auto;
}

/* Tab 切换栏：iOS 分段控件风格（卡片内） */
.stTabs [data-baseweb="tab-list"] {
    gap: 4px; width: fit-content; padding: 4px;
    background: rgba(118, 118, 128, .14);
    border-radius: 13px;
}
.stTabs [data-baseweb="tab"] {
    border-radius: 10px; background: transparent; color: #3a3a3c;
    font-size: .92rem; font-weight: 600; padding: 8px 24px; line-height: 1.2;
}
.stTabs [data-baseweb="tab"]:hover { color: #007aff; }
.stTabs [data-baseweb="tab"][aria-selected="true"] {
    background: #ffffff; color: #007aff;
    box-shadow: 0 2px 8px rgba(0, 0, 0, .14);
}
.stTabs [data-baseweb="tab-highlight"] { display: none; }
.stTabs [data-baseweb="tab-border"] { display: none; }

/* 合同预警数据：iOS 卡片 */
.ios-cards { display: flex; flex-wrap: wrap; gap: 14px; margin: .2rem 0 1.1rem; }
.ios-card {
    flex: 1 1 150px; min-width: 148px;
    background: rgba(255, 255, 255, .92);
    -webkit-backdrop-filter: blur(20px) saturate(180%);
    backdrop-filter: blur(20px) saturate(180%);
    border: 1px solid rgba(255, 255, 255, .75);
    border-radius: 20px;
    padding: 16px 18px 13px;
    box-shadow: 0 8px 24px rgba(31, 45, 92, .10);
    transition: transform .2s ease, box-shadow .2s ease;
}
.ios-card:hover { transform: translateY(-3px); box-shadow: 0 14px 32px rgba(31, 45, 92, .16); }
.ios-card .k { font-size: .78rem; font-weight: 600; color: #8e8e93; letter-spacing: .3px; }
.ios-card .v { font-size: 1.7rem; font-weight: 700; letter-spacing: -.6px; margin-top: 3px; line-height: 1.15; }

/* 台账表格卡片化 */
[data-testid="stDataFrame"], [data-testid="stDataFrameContainer"], .stDataFrame {
    border-radius: 18px !important;
    border: 1px solid rgba(255, 255, 255, .8);
    box-shadow: 0 8px 24px rgba(31, 45, 92, .09);
    overflow: hidden;
    background: rgba(255, 255, 255, .95);
}

/* 通用控件 iOS 化 */
div[data-testid="stButton"] > button,
div[data-testid="stFormSubmitButton"] > button {
    background: #007aff; color: #ffffff; border: none;
    border-radius: 12px; font-weight: 600; letter-spacing: .2px;
    padding: 9px 22px; box-shadow: 0 5px 16px rgba(0, 122, 255, .30);
    transition: all .18s ease;
}
div[data-testid="stButton"] > button:hover,
div[data-testid="stFormSubmitButton"] > button:hover {
    background: #0066d6; color: #ffffff;
    box-shadow: 0 8px 22px rgba(0, 122, 255, .38); transform: translateY(-1px);
}
.stApp .stTextInput input, .stApp .stNumberInput input,
.stApp div[data-testid="stTextInput"] input, .stApp div[data-testid="stNumberInput"] input {
    border-radius: 12px !important; border: 1.5px solid #dcdce0 !important;
    background: rgba(255, 255, 255, .92) !important;
}
.stApp .stTextInput input:focus, .stApp .stNumberInput input:focus,
.stApp div[data-testid="stTextInput"] input:focus, .stApp div[data-testid="stNumberInput"] input:focus {
    border-color: #007aff !important; box-shadow: 0 0 0 4px rgba(0, 122, 255, .14) !important;
}
div[data-testid="stFileUploaderDropzone"] {
    background: rgba(255, 255, 255, .78);
    -webkit-backdrop-filter: blur(18px); backdrop-filter: blur(18px);
    border: 2px dashed rgba(0, 122, 255, .35) !important;
    border-radius: 18px !important;
}
div[data-testid="stFileUploaderDropzone"]:hover {
    border-color: rgba(0, 122, 255, .65) !important; background: rgba(255, 255, 255, .9);
}
details[data-testid="stExpander"] {
    border: 1px solid rgba(255, 255, 255, .8) !important;
    border-radius: 16px !important;
    background: rgba(255, 255, 255, .92);
    box-shadow: 0 6px 18px rgba(31, 45, 92, .08);
    overflow: hidden;
}
[data-testid="stStatusWidget"] {
    border-radius: 16px !important;
    background: rgba(255, 255, 255, .92) !important;
    border: 1px solid rgba(255, 255, 255, .8) !important;
    box-shadow: 0 8px 22px rgba(31, 45, 92, .09);
}
[data-testid="stAlert"] { border-radius: 14px !important; }

/* Markdown 表格卡片化 */
.stMarkdown table {
    border-collapse: separate; border-spacing: 0;
    background: rgba(255, 255, 255, .92);
    border-radius: 14px; overflow: hidden;
    box-shadow: 0 6px 18px rgba(31, 45, 92, .08);
}
.stMarkdown th { background: rgba(242, 242, 247, .95); color: #3a3a3c; }
.stMarkdown th, .stMarkdown td { border: 1px solid #e5e5ea !important; padding: 8px 14px !important; font-size: .9rem; }
"""
st.markdown("<style>" + _CSS.replace("__BG_URI__", _bg_uri) + "</style>", unsafe_allow_html=True)

# ---------------- Tab 切换栏（置于页面顶部） ----------------
tab_upload, tab_ledger, tab_rules = st.tabs(["合同上传", "台账总览", "基线设置"])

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
                    st.write("第 1 步：解析文件文本…")
                    text = contract_parser.extract_text(file_bytes, uploaded.name)
                    st.write(f"   提取到 {len(text)} 字文本")

                    if LLM_API_KEY:
                        st.write("第 2 步：LLM 提取合同关键字段…")
                        try:
                            fields = field_extractor.extract_fields(
                                text, LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
                            )
                        except Exception as e:
                            st.warning(f"LLM 提取失败（{e}），已降级为内置规则提取")
                            fields = rule_extractor.extract_fields(text)
                    else:
                        st.write("第 2 步：规则提取合同关键字段（未配置 LLM，走内置规则）…")
                        fields = rule_extractor.extract_fields(text)
                    fields["submitter"] = submitter.strip() or field_extractor.DEFAULT_SUBMITTER

                    st.write("第 3 步：基线风险比对…")
                    level, details = check_baseline(fields, rules)

                    st.write("第 4 步：写入飞书台账…")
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

                    st.write("第 5 步：机器人推送识别结果…")
                    push_message(fields, level, details)
                    status.update(label="合同处理完成", state="complete", expanded=False)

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
    if st.button("刷新台账"):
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
                cards = [
                    ("项目总数", str(len(rows)), "#007AFF"),
                    ("预警", str(levels.count("预警")), "#FF3B30"),
                    ("关注", str(levels.count("关注")), "#FF9500"),
                    ("正常", str(levels.count("正常")), "#34C759"),
                    ("累计合同金额(万元)", f"{sum(amounts):,.1f}", "#AF52DE"),
                ]
                st.markdown(
                    '<div class="ios-cards">'
                    + "".join(
                        f'<div class="ios-card"><div class="k">{k}</div>'
                        f'<div class="v" style="color:{c}">{v}</div></div>'
                        for k, v, c in cards
                    )
                    + "</div>",
                    unsafe_allow_html=True,
                )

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
                    submitted = st.form_submit_button("保存基线设置", use_container_width=True)

                if submitted:
                    try:
                        token = _token()
                        for v in edited.values():
                            update = {"是否启用": v["enabled"]}
                            if v["threshold"] is not None:
                                update["阈值"] = v["threshold"]
                            feishu_client.update_record(BASE_APP_TOKEN, CONFIG_TABLE_ID, token, v["record_id"], update)
                        load_rules.clear()
                        st.toast("基线设置已保存")
                    except Exception as e:
                        st.error(f"保存失败：{e}")
