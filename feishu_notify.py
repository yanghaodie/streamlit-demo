import requests

FEISHU_WEBHOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/68f95ddf-1fd3-4f1d-a831-b0e5c1f7dc14"

def send_to_feishu(text):
    payload = {
        "msg_type": "text",
        "content": {"text": text}
    }
    resp = requests.post(FEISHU_WEBHOOK, json=payload)
    return resp.json()

if __name__ == "__main__":
    res = send_to_feishu("分析完成：昨日订单量 87，低于阈值 100")
    print(res)
