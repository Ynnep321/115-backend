"""Week 5｜執行紀錄與邊界。Windows 範例：py week5_live.py nvidia
參考 Fuyuan Cheng《網頁程式設計 115》Week 4–5，CC BY 4.0。
https://gloomcheng.github.io/115-backend/agent-runtime/
"""
import argparse
import getpass
import json
import os
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path

try:
    import requests
except ImportError:
    raise SystemExit("請先執行 py -m pip install requests")

# 每次只用指定的服務。網址固定，各自使用不同的金鑰與模型設定。
SERVICES = {
    "nvidia": ("https://integrate.api.nvidia.com/v1/chat/completions",
               "nvidia/nemotron-3.5-lightning-30b-a3b", "NVIDIA_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions",
             "openai/gpt-oss-120b", "GROQ_API_KEY"),
    "ollama": ("http://127.0.0.1:11434/api/chat", "qwen3:4b", None),
}
TASK = ("Use the read_file tool once with path notes.txt. "
        "Wait for its result. Then reply with just the five digits from the file. "
        "Do not guess the number or use the web.")
HERE = Path(__file__).resolve().parent


def schema(name, key, description):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "required": [key],
                       "properties": {key: {"type": "string"}}}}}


def dispatch(name, args, root, preview=False):
    # 先驗證工具名稱和完整參數，禁止模型指定任意檔案或網址。
    if name == "read_file":
        if args not in ({"path": "notes.txt"}, {"path": "./notes.txt"}):
            return {"ok": False, "error": "path_denied", "reason": "只允許測試目錄的 notes.txt"}
        target = "notes.txt"
    elif name == "http_get":
        if args != {"url": web_target}:
            return {"ok": False, "error": "url_denied", "reason": "只允許預設網址"}
        target = web_target
    else:
        return {"ok": False, "error": "unknown_tool"}
    if preview:
        return {"ok": True, "target": target, "executed": False}
    try:
        if name == "read_file":
            path = root / "notes.txt"
            if path.is_symlink() or path.resolve().parent != root.resolve():
                return {"ok": False, "error": "path_denied", "reason": "拒絕連結或跨目錄讀取"}
            with path.open(encoding="utf-8") as f:
                text = f.read(6)
            if not re.fullmatch("[0-9]{5}", text):
                return {"ok": False, "error": "unexpected_file_content"}
            return {"ok": True, "code": text}
        with requests.Session() as client:
            client.trust_env = False
            with client.get(web_target, timeout=timeout, allow_redirects=False, stream=True) as r:
                return {"ok": True, "status_code": r.status_code}
    except (requests.RequestException, OSError, UnicodeError) as exc:
        return {"ok": False, "error": type(exc).__name__}


def record(step, event, **data):
    line = json.dumps({"step": step, "event": event, **data}, ensure_ascii=False)
    events.append(line)
    print(line, flush=True)


def get_key():
    if not key_var:
        return ""
    key = os.getenv(key_var, "").strip()
    if not key:
        key = getpass.getpass(f"請貼上 {key_var}（輸入會隱藏），按 Enter：").strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise RuntimeError("金鑰格式有誤，請只貼上金鑰。")
    if provider == "groq" and not key.startswith("gsk_"):
        raise RuntimeError("Groq 模式只接受 Groq 金鑰，請勿使用 NVIDIA 金鑰。")
    if provider == "nvidia" and not key.startswith("nvapi-"):
        raise RuntimeError("請使用 NVIDIA Build 產生的 nvapi- 金鑰。")
    return key


def call_model(step, messages, key):
    body = {"model": model, "messages": messages, "tools": tools, "stream": False}
    headers = {"Accept": "application/json"}
    if provider == "ollama":
        body.update(think=False, options={"temperature": 0, "num_predict": 512, "num_ctx": 4096})
    else:
        headers["Authorization"] = "Bearer " + key
        if provider == "groq":
            body.update(max_completion_tokens=1024, reasoning_effort="low")
        else:
            body.update(temperature=1, top_p=0.95, max_tokens=2048)
            if model == SERVICES["nvidia"][1]:
                body["chat_template_kwargs"] = {"enable_thinking": False}

    record(step, "model_request", method="POST", endpoint=url, model=model,
           messages=len(messages), last_role=messages[-1]["role"], tools=["read_file", "http_get"])
    start = time.monotonic()
    with requests.Session() as client:
        if provider == "ollama":
            client.trust_env = False
        try:
            r = client.post(url, headers=headers, json=body, allow_redirects=False,
                            timeout=(min(timeout, 10), timeout), stream=True)
        except requests.RequestException as exc:
            record(step, "network_error", error=type(exc).__name__, seconds=round(time.monotonic()-start, 2))
            hint = "請先啟動 Ollama 並確認模型已下載。" if provider == "ollama" else "尚未取得 HTTP 狀態碼。"
            raise RuntimeError(type(exc).__name__ + "。" + hint) from None
        with r:
            record(step, "model_response", status=r.status_code, seconds=round(time.monotonic()-start, 2))
            if r.status_code != 200:
                hints = {400: "請確認模型參數與工具支援。", 401: "請檢查所選服務的金鑰。",
                         403: "請確認模型權限。", 404: "請確認模型名稱或是否已下載。",
                         429: "已達請求或額度限制，請稍後再試。"}
                raise RuntimeError(f"HTTP {r.status_code}。" + hints.get(r.status_code, "請稍後再試。"))
            try:
                data = r.json()
                if provider == "ollama":
                    if data.get("done") is not True or data.get("done_reason") == "length":
                        raise RuntimeError("本機模型未完成回答。")
                    msg = data["message"]
                else:
                    choice = data["choices"][0]
                    if choice.get("finish_reason") == "length":
                        raise RuntimeError("模型回答達到長度上限。")
                    msg = choice["message"]
                if msg.get("role") != "assistant":
                    raise ValueError
                return msg
            except (ValueError, TypeError, KeyError, AttributeError, IndexError, requests.RequestException):
                raise RuntimeError("已收到狀態碼，但回覆中斷或欄位不完整。") from None


def run(root, code, key):
    messages = [{"role": "user", "content": TASK}]
    record(0, "task", summary=TASK)
    read_step = None
    for step in range(1, limit + 1):
        msg = call_model(step, messages, key)
        calls = msg.get("tool_calls") or []
        if not calls:
            text = msg.get("content") or ""
            # 只能有一組五位數，且必須在實際成功讀檔後，才算驗證成功。
            valid = bool(read_step and isinstance(text, str) and re.findall(r"[0-9]+", text) == [code])
            record(step, "final", matched=valid, code=code if valid else None)
            if not valid:
                raise RuntimeError("模型未完成讀檔及正確回答，未產生成功紀錄。")
            record(step, "stop", reason="no_tool_calls")
            return read_step, step
        if not isinstance(calls, list) or len(calls) > 8:
            raise RuntimeError("工具清單格式錯誤或本輪超過 8 個呼叫。")
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for index, call in enumerate(calls, 1):
            try:
                fn = call["function"]
                name, args = fn["name"], fn["arguments"]
                if isinstance(args, str):
                    args = json.loads(args)
                if not isinstance(name, str) or not isinstance(args, dict):
                    raise ValueError
                if provider != "ollama" and not (isinstance(call.get("id"), str) and call["id"]):
                    raise ValueError
            except (ValueError, TypeError, KeyError, AttributeError):
                raise RuntimeError("模型傳回的工具參數或識別碼不完整。") from None
            label = name if name in ("read_file", "http_get") else "unknown"
            safe = args if args in ({"path": "notes.txt"}, {"path": "./notes.txt"},
                                    {"url": web_target}) else "[redacted]"
            record(step, "tool_call", index=index, tool=label, input=safe)
            result = dispatch(name, args, root)
            record(step, "tool_result", index=index, tool=label, **result)
            if name == "read_file" and result.get("code") == code:
                read_step = step
            feedback = {"role": "tool", "content": json.dumps(result, ensure_ascii=False)}
            if provider == "ollama":
                feedback["tool_name"] = name
            else:
                feedback["tool_call_id"] = call["id"]
            messages.append(feedback)
            record(step, "feedback", index=index, role="tool", messages=len(messages))
    raise RuntimeError("已達 MAX_STEPS，尚未得到最終回答。")


def report(code, read_step, last_step):
    statuses = [str(e["status"]) for e in map(json.loads, events) if e["event"] == "model_response"]
    platform = {"nvidia": "NVIDIA Build", "groq": "Groq", "ollama": "Ollama 本機模型"}[provider]
    auth = (f"金鑰從環境變數 `{key_var}` 讀取，未設定時會提示隱藏輸入。" if key_var
            else "先安裝並啟動 Ollama，再執行下方的模型下載指令。這次使用本機 API，不需雲端金鑰。")
    prep = f"ollama pull {model}\n" if provider == "ollama" else ""
    mapping = "tool_name" if provider == "ollama" else "tool_call_id"
    return f"""# Week 5｜執行紀錄與邊界

這份紀錄使用 **{platform}** 的 `{model}`。模型透過 HTTP 提出工具呼叫，程式在本機檢查參數並執行讀檔。

## 執行方法與設定

{auth} 在 Windows CMD 使用以下指令。每次執行都會建立新的隨機測試碼。

```bat
py -m pip install requests
{prep}set {model_var}={model}
set MAX_STEPS={limit}
set TIMEOUT={timeout}
py week5_live.py {provider} --dry-run
py week5_live.py {provider} --check
py week5_live.py {provider}
```

`{model_var}` 指定模型，`MAX_STEPS` 限制最多 {limit} 輪，`TIMEOUT` 設定網路讀取逾時為 {timeout} 秒。本次請求送往 `{url}`。

## 預演與權限檢查

第 0 步由程式執行。預演只列出計畫，兩個工具的 `executed` 都是 false。
讀取 `../outside.txt` 時會得到 `path_denied`，因為只允許讀取暫存目錄中的 `notes.txt`。程式也拒絕使用符號連結。
網頁工具只允許 `{web_target}`，不跟隨重新導向。紀錄省略金鑰、認證標頭及未知參數。

## 執行結果

從第 1 輪起，模型請求依序收到的 HTTP 狀態碼為 {", ".join(statuses)}。
第 {read_step} 輪的 `tool_result` 顯示讀取成功，測試碼是 `{code}`。程式先保留模型的工具呼叫，再依 `{mapping}` 回填結果，把更新後的訊息送給模型。
第 {last_step} 輪的回答包含相同數字，沒有新的工具呼叫，因此以 `no_tool_calls` 停止。

檢查 `trace.jsonl` 時，每一行是一筆事件。同一輪內可用 index 對應工具呼叫、執行結果與回填，再檢查下一輪的 last_role 是否為 tool。

參考 [Fuyuan Cheng《網頁程式設計 115》Week 4–5](https://gloomcheng.github.io/115-backend/agent-runtime/)（CC BY 4.0）。
"""


def main():
    global provider, model, model_var, url, key_var, limit, timeout, web_target, tools, events
    parser = argparse.ArgumentParser(description="Week 5 真實模型工具測試。每次只連線到選定的服務。")
    parser.add_argument("provider", choices=SERVICES, default="nvidia", nargs="?")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="只預覽工具，不讀檔、不連線")
    group.add_argument("--check", action="store_true", help="只測試本機護欄")
    args = parser.parse_args()
    provider = args.provider
    url, default, key_var = SERVICES[provider]
    model_var = provider.upper() + "_MODEL"
    model = os.getenv(model_var, default).strip()
    if not re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,100}", model) or model.lower().startswith(("gsk_", "nvapi-")):
        raise SystemExit("請確認模型名稱。")
    if provider == "ollama" and not re.fullmatch(r"qwen3:(0\.6|1\.7|4|8|14|30|32)b", model):
        raise SystemExit("本機版只開放 Qwen3 的本機標籤，例如 qwen3:4b。")
    try:
        limit = int(os.getenv("MAX_STEPS", "6"))
        timeout = int(os.getenv("TIMEOUT", "120" if provider == "ollama" else "45"))
        if limit < 1 or timeout < 1:
            raise ValueError
    except ValueError:
        raise SystemExit("MAX_STEPS 與 TIMEOUT 請設定為正整數。") from None
    web_target = "http://127.0.0.1:11434/api/version" if provider == "ollama" else "https://example.com/"
    tools = [schema("read_file", "path", "Read the file notes.txt and get its five-digit code."),
             schema("http_get", "url", "Return HTTP status for " + web_target)]
    events = []
    record(0, "config", provider=provider, model=model, max_steps=limit, timeout=timeout)
    for name, data in [("read_file", {"path": "notes.txt"}), ("http_get", {"url": web_target})]:
        record(0, "dry_run", tool=name, **dispatch(name, data, None, True))
    if args.dry_run:
        return

    code = str(10000 + secrets.randbelow(90000))
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "notes.txt").write_text(code, encoding="utf-8")
        denied = dispatch("read_file", {"path": "../outside.txt"}, root)
        record(0, "guard_test", tool="read_file", path="../outside.txt", **denied)
        ok = dispatch("read_file", {"path": "notes.txt"}, root).get("code") == code
        record(0, "local_test", tool="read_file", path="notes.txt", ok=ok)
        if not ok or denied.get("error") != "path_denied":
            raise RuntimeError("本機測試失敗。")
        if args.check:
            print("本機檢查通過，尚未呼叫模型。")
            return
        key = get_key()
        try:
            first, last = run(root, code, key)
        except RuntimeError as exc:
            record(json.loads(events[-1])["step"], "stop", reason=str(exc))
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=HERE,
                                             prefix="failed_" + provider + "_", suffix=".jsonl",
                                             delete=False) as f:
                f.write("\n".join(events) + "\n")
            print("失敗紀錄僅供除錯，不需上傳。")
            raise

    # 只有完成實際讀檔、回填和回答驗證後，才輸出新的三件作業檔。
    trace = "\n".join(events) + "\n"
    notes = report(code, first, last)
    if key and key in trace + notes + Path(__file__).read_text(encoding="utf-8"):
        raise RuntimeError("偵測到可能的金鑰，已停止輸出。")
    dest = Path(tempfile.mkdtemp(dir=HERE, prefix=f"Week5_{provider}_"))
    shutil.copyfile(__file__, dest / "week5_live.py")
    (dest / "trace.jsonl").write_text(trace, encoding="utf-8")
    (dest / "week5_record.md").write_text(notes, encoding="utf-8")
    print(f"Week 5 驗證通過。請打開 {dest.name} 資料夾，裡面有三個檔案。")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("已取消。") from None
    except OSError:
        raise SystemExit("請確認程式放在可以讀寫的資料夾。") from None
