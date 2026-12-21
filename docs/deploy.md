# 部署公開 demo（Fly.io）

設定都寫在 [`fly.toml`](../fly.toml)。最小規格的主機一直開著，加上 1 GB 資料碟，主機費用一個月約 2～3 美元（2026-12 查的價格，以 [官方價目](https://fly.io/pricing/) 為準），Claude API 的費用另計。

## 1. 準備 API key

到 [Claude Console](https://platform.claude.com)：

1. 開一個 demo 專用的 workspace，替它設**每月花費上限**。這是最後一道保險，程式的次數上限萬一失效，帳單也不會超過它。
2. 在這個 workspace 建立一組新的 API key，不要和自己開發用的共用，出問題時可以單獨停用。

## 2. 安裝工具並登入

```bash
curl -L https://fly.io/install.sh | sh    # 裝完照畫面指示設定 PATH
fly auth login                            # 沒有帳號的話會帶你註冊，需要信用卡
```

## 3. 建立並部署

在專案根目錄執行：

```bash
fly apps create resume-buddy       # 名稱被用走就換一個，並同步改 fly.toml 的 app
fly secrets import --stage         # 貼上 ANTHROPIC_API_KEY=sk-ant-...，按 Enter，再按 Ctrl+D
fly deploy --ha=false              # 第一次會自動建立資料碟
fly open                           # 開啟網站
```

`--ha=false` 不能省略：對話放在記憶體、筆記放在單一資料碟，所以**只能開一台主機**。

## 4. 確認

- 網頁標題下方有顯示「今天還有 30 次免費額度」
- 聊一句，回覆會逐字出現，次數減 1
- 用手機（關掉 Wi-Fi）開同一個網址，次數應該是獨立計算的 30 次

## 之後

- **更新版本**：`fly deploy --ha=false`。部署時進行中的對話會中斷，筆記不受影響。
- **看記錄**：`fly logs`
- **調整上限**：改 `fly.toml` 的 `[env]`，再部署一次。
- **暫停 demo**：`fly scale count 0`，恢復用 `fly scale count 1`。

## 次數上限怎麼估的

一次額度是聊一句，寫一段履歷句算 3 次。2026-12 用 Claude Opus 5.5 實測一段五句的對話，每句約 0.014～0.024 美元，寫一段履歷句約 0.024 美元。對話越長，每句會越貴。

| 設定 | 值 | 說明 |
| --- | --- | --- |
| `RB_DAILY_LIMIT_PER_PERSON` | 30 | 夠一個人聊完一、兩段經驗並寫出履歷句 |
| `RB_DAILY_LIMIT_SITE` | 100 | 全站合計。每天用滿約 2 美元 |

每人的上限用 IP 位址計算，不用瀏覽器的 id，因為 id 清掉就能換新的。資料庫只存 IP 加上隨機密鑰算出的雜湊值，隔天連密鑰一起刪除。同一個網路（例如同一間公司）的人會共用額度。

## 換成其他平台

任何能跑 Docker 的平台都可以，注意三件事：

1. 資料碟掛在 `/app/data`，不然每次部署筆記都會消失。
2. `RB_CLIENT_IP_HEADER` 要填該平台**自己寫入、會覆蓋掉訪客所送內容**的標頭。沒有設定的話，所有人會被當成同一個人。
3. 只開一台主機。
