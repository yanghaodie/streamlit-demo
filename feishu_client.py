# -*- coding: utf-8 -*-
"""飞书交互：多维表格（Base）读写 + 群机器人 Webhook 推送。

Base 读写使用自建应用身份（tenant_access_token），需要：
1. 在飞书开发者后台为自建应用开通「多维表格」相关权限（base:app 读写、base:record 读写）
2. 把该应用添加为目标 Base 的协作者（可编辑）
"""
import time
import requests

OPEN_BASE = "https://open.feishu.cn/open-apis"

# token 进程内缓存（Streamlit 同一进程内跨 rerun 复用）
_token_cache = {"token": None, "expire_at": 0}


# ---------------- tenant_access_token ----------------
def get_tenant_token(app_id: str, app_secret: str) -> str:
    if not app_id or not app_secret:
        raise RuntimeError("未配置飞书自建应用凭证，请在 secrets [feishu] 段填写 app_id / app_secret")
    now = time.time()
    if _token_cache["token"] and now < _token_cache["expire_at"] - 60:
        return _token_cache["token"]

    resp = requests.post(
        f"{OPEN_BASE}/auth/v3/tenant_access_token/internal",
        json={"app_id": app_id, "app_secret": app_secret},
        timeout=15,
    )
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"获取 tenant_access_token 失败：{data.get('msg')}（请检查 app_id/app_secret）")
    _token_cache["token"] = data["tenant_access_token"]
    _token_cache["expire_at"] = now + data.get("expire", 7200)
    return _token_cache["token"]


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


# ---------------- Base 记录读写（bitable v1） ----------------
def list_records(app_token: str, table_id: str, token: str, page_size: int = 500) -> list:
    """读取表格全部记录，返回 [{record_id, fields:{...}}, ...]。"""
    records, page_token = [], None
    while True:
        url = f"{OPEN_BASE}/bitable/v1/apps/{app_token}/tables/{table_id}/records/search"
        body = {"page_size": page_size}
        if page_token:
            body["page_token"] = page_token
        resp = requests.post(url, headers=_headers(token), json=body, timeout=20)
        data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"读取台账失败：{data.get('msg')}")
        items = (data.get("data") or {}).get("items") or []
        records.extend({"record_id": it.get("record_id"), "fields": it.get("fields") or {}} for it in items)
        if not data.get("data", {}).get("has_more"):
            break
        page_token = data["data"].get("page_token")
    return records


def create_record(app_token: str, table_id: str, token: str, fields: dict) -> str:
    """新增一条记录，返回 record_id。"""
    url = f"{OPEN_BASE}/bitable/v1/apps/{app_token}/tables/{table_id}/records"
    resp = requests.post(url, headers=_headers(token), json={"fields": fields}, timeout=20)
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"写入台账失败：{data.get('msg')}")
    return (data.get("data") or {}).get("record", {}).get("record_id")


def update_record(app_token: str, table_id: str, token: str, record_id: str, fields: dict) -> None:
    """更新指定记录的部分字段。"""
    url = f"{OPEN_BASE}/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}"
    resp = requests.put(url, headers=_headers(token), json={"fields": fields}, timeout=20)
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"更新记录失败：{data.get('msg')}")


# ---------------- Webhook 机器人推送 ----------------
def send_webhook(webhook_url: str, title: str, lines: list) -> None:
    """发送富文本（post）消息到群机器人。lines 为多行文本列表，每行一个段落。"""
    if not webhook_url:
        raise RuntimeError("未配置群机器人 Webhook，请在 secrets [feishu] 段填写 webhook")
    content = [[{"tag": "text", "text": line}] for line in lines]
    payload = {
        "msg_type": "post",
        "content": {"post": {"zh_cn": {"title": title, "content": content}}},
    }
    resp = requests.post(webhook_url, json=payload, timeout=15)
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"机器人推送失败：{data.get('msg')}")
