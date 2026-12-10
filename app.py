import streamlit as st
import pandas as pd
import requests

# ---------------- 飞书推送函数 ----------------
def send_to_feishu(text):
    FEISHU_WEBHOOK_URL = "https://open.feishu.cn/open-apis/bot/v2/hook/68f95ddf-1fd3-4f1d-a831-b0e5c1f7dc14"
    payload = {
        "msg_type": "text",
        "content": {
            "text": text
        }
    }
    try:
        resp = requests.post(FEISHU_WEBHOOK_URL, json=payload)
        return resp.json()
    except Exception as e:
        return f"推送失败：{e}"

# ---------------- 页面主体 ----------------
st.title("表格上传 + 订单量预警")

uploaded_file = st.file_uploader("上传 Excel 文件", type=["xlsx", "csv"])

if uploaded_file is not None:
    if uploaded_file.name.endswith(".csv"):
        df = pd.read_csv(uploaded_file)
    else:
        df = pd.read_excel(uploaded_file)

    st.subheader("数据预览")
    st.dataframe(df)

    # 业务分析逻辑
    total = df["订单量"].sum()
    threshold = 100

    st.metric("总订单量", total)

    if total < threshold:
        result_text = f"⚠️ 分析预警：总订单量 {total}，低于阈值 {threshold}"
        st.warning(result_text)
        send_to_feishu(result_text)
    else:
        result_text = f"✅ 正常：总订单量 {total}"
        st.success(result_text)
