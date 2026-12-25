# Week 5｜執行紀錄與邊界

本次測試由程式在 `notes.txt` 中寫入一組隨機的五位數，再請模型透過 `read_file` 讀取檔案。最後比對 `trace.jsonl` 中的讀檔結果和模型回答，確認模型在下一輪能取得讀檔結果。

## 執行環境與設定

本次使用 NVIDIA Build 的 `nvidia/nemotron-3.5-lightning-30b-a3b`，最多執行 6 輪，網路讀取逾時設為 120 秒。程式從環境變數 `NVIDIA_API_KEY` 讀取金鑰。若未設定，可在執行時輸入，金鑰不會寫入紀錄。

在 Windows CMD 中執行以下指令即可使用相同的設定。每次執行都會重新產生測試碼。

```bat
py -m pip install requests
set NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
set MAX_STEPS=6
set TIMEOUT=120
py week5_live.py nvidia --dry-run
py week5_live.py nvidia --check
py week5_live.py nvidia
```

## 工具預演與權限測試

使用 `--dry-run` 預演時，程式會列出預計讀取的檔案和網址。兩個工具的 `executed` 都是 `false`，表示這個階段尚未讀檔或連線。

使用 `--check` 測試讀檔權限時，程式只允許讀取暫存資料夾內的 `notes.txt`。嘗試讀取 `../outside.txt` 時，因為路徑超出允許的範圍，程式拒絕讀取並記下 `path_denied`。改讀 `notes.txt` 後就能正常取得內容。

`http_get` 只允許存取 `https://example.com/`，也不會跟隨重新導向。本次僅預演此工具，未實際存取該網址。

## 執行結果與觀察

程式以 POST 將請求送到 `https://integrate.api.nvidia.com/v1/chat/completions`。兩輪請求的 HTTP 狀態碼皆為 200，第一輪的回應時間為 1.94 秒，第二輪則為 0.50 秒。

第 1 輪，模型要求讀取 `notes.txt`，程式讀到的數字為 `31839`。程式保留模型的工具呼叫，再透過 `tool_call_id` 將讀檔結果對應到該次呼叫。

從 `trace.jsonl` 可以看到，加入工具呼叫和讀檔結果後，下一輪的訊息數量從 1 筆增加到 3 筆，最後一筆訊息的角色為 `tool`。第 2 輪模型回答的數字也是 `31839`，與檔案內容一致。由於模型沒有再提出工具呼叫，這次的停止原因為 `no_tool_calls`。

## 測試過程中遇到的問題

最初使用 MiniMax 時，第一輪請求就出現 `ReadTimeout`。將等待時間從 60 秒延長到 180 秒後，仍未收到回應。後來改用 Nemotron 3.5 Lightning，才順利完成兩輪測試。這幾次逾時都發生在模型提出工具呼叫之前，當時還沒執行讀檔。
