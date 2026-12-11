import json
import os
from getpass import getpass
from pathlib import Path

import requests

API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODEL = "minimaxai/minimax-m3.1-flash"
MAX_STEPS = 5
URLS = ("https://example.com", "https://example.org")
TASK = (
    "請分兩輪使用 http_get。第一輪只抓 https://example.com，等收到工具結果，"
    "第二輪才抓 https://example.org。收到兩筆結果後，停止呼叫工具，"
    "用繁體中文各用一句話說明兩個網頁的內容。"
)
HTTP_GET_TOOL = {
    "type": "function",
    "function": {
        "name": "http_get",
        "description": "Fetch one of the two example pages and return a short summary.",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string", "enum": list(URLS)}},
            "required": ["url"],
        },
    },
}


def call_model(messages, api_key):
    response = requests.post(
        API_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": MODEL,
            "messages": messages,
            "tools": [HTTP_GET_TOOL],
            "temperature": 1,
            "top_p": 0.95,
            "max_tokens": 512,
        },
        timeout=90,
    )
    print("status:", response.status_code)
    if not response.ok:
        raise ValueError(f"模型 API 回傳 {response.status_code}：{response.text[:500]}")
    data = response.json()
    choice = data["choices"][0]
    if choice.get("finish_reason") == "length":
        raise ValueError("回答達到長度上限。請提高 max_tokens 後再執行。")
    return choice["message"]


def dispatch(call):
    function = call["function"]
    url = json.loads(function["arguments"])["url"].rstrip("/")
    if function["name"] != "http_get" or url not in URLS:
        raise ValueError("工具名稱或網址不符合本次作業。")
    page = requests.get(url, timeout=15)
    page.raise_for_status()
    return url, {"status_code": page.status_code, "body_summary": page.text[:120]}


def run(task, api_key):
    messages = [{"role": "user", "content": task}]
    history = []
    visited = set()
    tool_rounds = 0

    def log(line):
        print(line)
        history.append(line)

    for step in range(1, MAX_STEPS + 1):
        before = len(messages)
        message = call_model(messages, api_key)
        calls = message.get("tool_calls") or []
        if not calls:
            log(f"step {step} final  messages {before}  stop: no tool_calls")
            reply = message.get("content") or ""
            log(f"reply: {reply}")
            if tool_rounds >= 2 and visited == set(URLS) and reply.strip():
                path = Path(__file__).resolve().with_name("week3_log.txt")
                path.write_text("\n".join(history) + "\n", encoding="utf-8")
                print("本次紀錄已存到", path)
            else:
                print("本次未取得兩輪工具呼叫、兩個網址及最終文字，請重跑。")
            return

        messages.append(message)
        names = []
        for call in calls:
            url, result = dispatch(call)
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(result, ensure_ascii=False),
            })
            visited.add(url)
            names.append(call["function"]["name"])
            log(f"  GET {url}  status_code {result['status_code']}")
        tool_rounds += 1
        log(f"step {step} tool_call  {', '.join(names)}  messages {before} -> {len(messages)}")

    log(f"max_steps {MAX_STEPS} reached  messages {len(messages)}")


if __name__ == "__main__":
    key = os.getenv("NVIDIA_API_KEY") or getpass("請貼上 NVIDIA API key（輸入不會顯示），再按 Enter：").strip()
    if not key:
        raise SystemExit("沒有輸入 API key。")
    try:
        run(TASK, key)
    except (requests.RequestException, ValueError, KeyError, IndexError) as error:
        raise SystemExit(f"執行中斷：{error}")
