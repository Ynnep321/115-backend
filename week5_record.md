# Week 5｜執行紀錄與邊界

這份紀錄使用 **NVIDIA Build** 的 `nvidia/nemotron-3.5-lightning-30b-a3b`。模型透過 HTTP 提出工具呼叫，程式在本機檢查參數並執行讀檔。

## 執行方法與設定

金鑰從環境變數 `NVIDIA_API_KEY` 讀取，未設定時會提示隱藏輸入。 在 Windows CMD 使用以下指令。每次執行都會建立新的隨機測試碼。

```bat
py -m pip install requests
set NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
set MAX_STEPS=6
set TIMEOUT=120
py week5_live.py nvidia --dry-run
py week5_live.py nvidia --check
py week5_live.py nvidia
```

`NVIDIA_MODEL` 指定模型，`MAX_STEPS` 限制最多 6 輪，`TIMEOUT` 設定網路讀取逾時為 120 秒。本次請求送往 `https://integrate.api.nvidia.com/v1/chat/completions`。

## 預演與權限檢查

第 0 步由程式執行。預演只列出計畫，兩個工具的 `executed` 都是 false。
讀取 `../outside.txt` 時會得到 `path_denied`，因為只允許讀取暫存目錄中的 `notes.txt`。程式也拒絕使用符號連結。
網頁工具只允許 `https://example.com/`，不跟隨重新導向。紀錄省略金鑰、認證標頭及未知參數。

## 執行結果

從第 1 輪起，模型請求依序收到的 HTTP 狀態碼為 200, 200。
第 1 輪的 `tool_result` 顯示讀取成功，測試碼是 `31839`。程式先保留模型的工具呼叫，再依 `tool_call_id` 回填結果，把更新後的訊息送給模型。
第 2 輪的回答包含相同數字，沒有新的工具呼叫，因此以 `no_tool_calls` 停止。

檢查 `trace.jsonl` 時，每一行是一筆事件。同一輪內可用 index 對應工具呼叫、執行結果與回填，再檢查下一輪的 last_role 是否為 tool。

參考 [Fuyuan Cheng《網頁程式設計 115》Week 4–5](https://gloomcheng.github.io/115-backend/agent-runtime/)（CC BY 4.0）。
