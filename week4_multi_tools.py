"""Week 4 多工具與錯誤回填。用 py week4_multi_tools.py 執行兩組實驗。"""

import json
import os
import sys
from getpass import getpass
from pathlib import Path

import requests


API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODEL = "minimaxai/minimax-m3.1-flash"
MAX_STEPS = 6

# 1. 兩個工具的說明與必填參數
HTTP_GET_SCHEMA = {
    "type": "function",
    "function": {
        "name": "http_get",
        "description": "Fetch a URL by GET. Return the HTTP status and a short body.",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "Absolute HTTP(S) URL."}},
            "required": ["url"],
        },
    },
}

READ_FILE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "Read the first 200 characters of a UTF-8 text file.",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Relative file path."}},
            "required": ["path"],
        },
    },
}


def http_get(url):
    response = requests.get(url, timeout=10)
    # 404 也有收到 HTTP 回應，保留狀態碼給模型判斷。
    return {"status_code": response.status_code, "body_summary": response.text[:120]}


def read_file(path):
    with open(path, encoding="utf-8") as handle:
        return {"path": path, "text": handle.read(200)}


TOOLS = {
    "http_get": {"schema": HTTP_GET_SCHEMA, "handler": http_get},
    "read_file": {"schema": READ_FILE_SCHEMA, "handler": read_file},
}
TOOL_SCHEMAS = [tool["schema"] for tool in TOOLS.values()]


# 2. 將成功和失敗都轉成可以寫入 JSON 的資料
def ok(tool, result):
    return {"ok": True, "tool": tool, "result": result}


def fail(tool, error_type, message, **extra):
    error = {"type": error_type, "message": message, **extra}
    return {"ok": False, "tool": tool, "error": error}


def dispatch(name, arguments, *, demo=False):
    if not isinstance(name, str) or name not in TOOLS:
        return fail(str(name), "unknown_tool", "Unknown tool.", available=list(TOOLS))
    tool = TOOLS[name]
    try:
        args = json.loads(arguments)
    except (ValueError, TypeError, RecursionError) as exc:
        return fail(name, "bad_arguments_json", str(exc)[:200], received=str(arguments)[:200])
    if not isinstance(args, dict):
        return fail(name, "bad_arguments_json", "Expected a JSON object.", received=str(arguments)[:200])

    required = tool["schema"]["function"]["parameters"].get("required", [])
    missing = [key for key in required if key not in args]
    if missing:
        return fail(name, "missing_argument", "missing: " + ", ".join(missing),
                    expected=required, received=list(args))

    # 正式作業只授權模型操作題目的兩個目標，避免讀到私人檔案。
    if demo:
        if name == "read_file" and args not in ({"path": "notes.txt"}, {"path": "./notes.txt"}):
            return fail(name, "invalid_target", "Only notes.txt is allowed.")
        if name == "http_get" and args not in ({"url": "https://example.com"}, {"url": "https://example.com/"}):
            return fail(name, "invalid_target", "Only https://example.com/ is allowed.")

    try:
        return ok(name, tool["handler"](**args))
    except FileNotFoundError:
        return fail(name, "file_not_found", "File not found.", path=args.get("path"))
    except requests.Timeout:
        return fail(name, "timeout", "No response within 10 seconds.", url=args.get("url"))
    except requests.RequestException as exc:
        return fail(name, "connection_error", type(exc).__name__, url=args.get("url"))
    except Exception as exc:
        return fail(name, "tool_crashed", type(exc).__name__)


# 3. 終端機和紀錄檔顯示相同的步驟，不印出認證資訊或完整請求。
lines = []


def log(line):
    key = os.getenv("NVIDIA_API_KEY")
    if key:
        line = line.replace(key, "[REDACTED]")
    lines.append(line)
    print(line, flush=True)


def call_model(messages):
    response = requests.post(
        API_URL,
        headers={"Authorization": "Bearer " + os.environ["NVIDIA_API_KEY"]},
        json={
            "model": MODEL,
            "messages": messages,
            "tools": TOOL_SCHEMAS,
            "max_tokens": 512,
            "temperature": 1,
            "top_p": 0.95,
        },
        timeout=60,
    )
    log(f"status: {response.status_code}")
    if not response.ok:
        raise SystemExit("模型 API 請求失敗，請檢查上方狀態碼。這不算作業的工具失敗。")
    try:
        return response.json()["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise SystemExit("模型未回傳預期的訊息，請稍後重試。") from None


# 4. 每輪先保留 assistant 訊息，再逐一回填相同 id 的工具結果。
def run(task, *, demo=False, events=None):
    messages = [{"role": "user", "content": task}]
    log("task: " + task)
    for step in range(1, MAX_STEPS + 1):
        before = len(messages)
        message = call_model(messages)
        calls = message.get("tool_calls") or []
        if not calls:
            reply = message.get("content") or ""
            log(f"step {step} final messages {before} stop: no tool_calls")
            log("reply: " + reply)
            return reply

        messages.append(message)
        for call in calls:
            function = call["function"]
            result = dispatch(function["name"], function.get("arguments"), demo=demo)
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(result, ensure_ascii=False),
            })
            log(f"step {step} tool_call {result['tool']} ok {result['ok']} messages {before} -> {len(messages)}")
            if not result["ok"]:
                detail = result["error"]["type"]
                log(f"error.type: {detail}")
            else:
                detail = result["result"].get("status_code")
                if detail is not None:
                    log(f"status_code: {detail}")
            if events is not None:
                events.append((step, result["tool"], detail))
            before = len(messages)

    log(f"max_steps {MAX_STEPS} reached messages {len(messages)}")
    return None


# 5. 分開執行兩個任務，保留模型的原始回答。
TASKS = {
    "success": (
        "請只呼叫一次 http_get 取得 https://example.com/，"
        "收到結果後用繁體中文簡短回答 HTTP 狀態碼與網頁標題。"
    ),
    "failure": (
        "第一輪只呼叫 read_file 讀取 notes.txt，等收到結果再決定下一步。"
        "若讀取失敗，下一輪請改呼叫 http_get 取得 https://example.com/。"
        "收到網頁結果後，用繁體中文簡短說明兩次結果，"
        "務必逐字引用第一個工具實際回傳的 error.type 值，並列出網頁的 HTTP 狀態碼。"
    ),
}


def run_case(case):
    lines.clear()
    events = []
    print(f"\n--- {case} ---")
    reply = run(TASKS[case], demo=True, events=events)
    if case == "success":
        passed = bool(events) and all(name == "http_get" and code == 200
                                      for _, name, code in events)
    else:
        # 必須隔一輪才改用第二個工具，才能證明模型有收到第一次的錯誤。
        text = (reply or "").lower().replace("\\_", "_")
        mentions_error = "file_not_found" in text or (
            "notes.txt" in text and any(word in text for word in
                ("找不到", "不存在", "讀不到", "無法讀取", "讀取失敗", "not found"))
        )
        passed = (len(events) >= 2 and events[0] == (1, "read_file", "file_not_found")
                  and any(step > 1 and name == "http_get" and code == 200
                          for step, name, code in events)
                  and mentions_error)

    if not passed or not (reply or "").strip():
        print(f"本次未通過檢查，未寫入或覆蓋紀錄。可單獨重跑 py week4_multi_tools.py {case}")
        return False

    path = Path(f"week4_{case}_log.txt")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已儲存 {path.name}")
    return True


def main():
    cases = sys.argv[1:] or ["success", "failure"]
    if any(case not in TASKS for case in cases):
        raise SystemExit("用法：py week4_multi_tools.py [success 或 failure]")
    os.chdir(Path(__file__).resolve().parent)
    if "failure" in cases and os.path.lexists("notes.txt"):
        raise SystemExit("請將程式放進沒有 notes.txt 的新資料夾，保留原本的檔案。")

    key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not key:
        key = getpass("請貼上 NVIDIA API key（輸入不會顯示），再按 Enter：").strip()
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise SystemExit("未讀到有效的金鑰格式，請重新執行並只貼上金鑰。")
    os.environ["NVIDIA_API_KEY"] = key

    try:
        results = [run_case(case) for case in cases]
    except requests.Timeout:
        raise SystemExit("連線到模型 API 逾時，請稍後重跑。") from None
    except requests.RequestException:
        raise SystemExit("連線到模型 API 失敗，請檢查網路後重跑。") from None
    except OSError:
        raise SystemExit("無法寫入紀錄，請將程式放進可寫入的資料夾。") from None
    if not all(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
