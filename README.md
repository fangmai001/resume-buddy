# 履歷夥伴 resume-buddy

[![CI](https://github.com/fangmai001/resume-buddy/actions/workflows/ci.yml/badge.svg)](https://github.com/fangmai001/resume-buddy/actions/workflows/ci.yml)

**一個用對話幫你挖出經歷亮點、但絕不替你捏造的 AI 履歷助手。**

> 🚧 開發中，第 1 階段（對話）已完成，正在做第 2 階段。下方部分功能還是設計目標，進度見 [開發階段](#開發階段)。

---

## 它解決什麼問題

寫履歷最難的通常不是文筆，而是**你不知道自己做過的事有多少價值**。做久了的事會覺得理所當然，於是寫出來的句子像職務說明，而不像個人成果。

履歷夥伴不幫你「寫得更漂亮」，而是**問到你講出具體事實為止**，再把事實整理成履歷句：

| | 履歷上原本寫的 | 追問之後 |
| --- | --- | --- |
| 句子 | 負責維護公司內部訂單系統 | 重構訂單系統的匯入流程，將每日人工對帳從 2 小時降到 10 分鐘，並讓客服相關工單減少約七成 |
| 依據 | — | 筆記 #12：「上線後客服單從一天 30 幾張掉到個位數」（2026-12-10 對話） |

*（範例為虛構，用來說明效果。）*

右欄每一個數字都來自你親口說過的話，並且能點回原始筆記。

## 一段對話長什麼樣

```
AI ：你提到「維護訂單系統」。最近一次你改動它，是為了解決什麼問題？
你 ：匯入常常失敗，財務每天要手動對帳。
AI ：手動對帳大概花多久？誰在做？
你 ：財務一個人，每天兩小時左右吧。
AI ：你改完之後呢？如果記不得確切數字，說說「改變了什麼」也可以。
你 ：變成十分鐘就好，後來客服單也少很多。
AI ：「少很多」大概是多少？例如以前一天幾張，後來幾張？
```

一次只問一題；答案模糊就追問，記不得就標成「待補」，**不會自己補一個數字**。

## 運作流程

```mermaid
flowchart LR
    A[履歷 / 口述] --> B[盤點經驗]
    B --> C[深度追問]
    C --> D[(事實筆記)]
    D --> E[改寫成果句]
    J[貼上職缺] --> F[職缺對照]
    D --> F
    E --> G[組成履歷]
    F --> G
```

1. **盤點經驗**：把履歷拆成一段一段的經驗（一段 = 一個專案或一次改善，不是一份工作）
2. **深度追問**：針對一段經驗追問背景、困難、做法、成果，以及「當時考慮過但沒選的路」
3. **事實筆記**：只記錄真的發生過的事，每則標記出自哪一次對話
4. **改寫成果句**：把筆記改寫成履歷句，每句附上筆記來源
5. **職缺對照**：比對職缺需求與筆記，找出該主打的經驗與還缺的佐證
6. **組成履歷**：依職缺的取捨產出一份 Markdown 履歷

第一版的輸入是貼上文字或直接口述，輸出是 Markdown；PDF 上傳與匯出放在之後的階段。

## 設計重點

這個專案最在意的是**可信度**，以下幾個設計都是為了這件事：

- **事實與文案分層。** 筆記層只存事實，文案層才處理措辭。兩層分開，改寫時就不會把「聽起來厲害」混進「真的發生過」。
- **可追溯。** 每個成果句都帶著筆記 id，筆記帶著對話來源。找不到依據的句子，直接視為不合格。
- **用 tool use 管理記憶。** 由模型自己決定何時存筆記、何時讀筆記，跨對話只帶回相關的筆記，而不是把整段歷史塞回 prompt。
- **用 eval 抓捏造。** 自動檢查產出的句子：數字和主張能不能在對應的筆記裡找到。這是一組會隨開發累積的測試，不是靠肉眼看。
- **用 RAG 做職缺比對。** 把筆記做 embedding，以職缺的每項需求去檢索相關經驗，找不到的就是履歷上的缺口。

## 系統架構

```mermaid
flowchart LR
    UI[React 前端] -- SSE 串流 --> API[FastAPI]
    API --> Core[核心邏輯<br/>追問 / 筆記 / 改寫]
    Core --> LLM[Claude API<br/>tool use]
    Core --> DB[(SQLite)]
```

- 核心邏輯與 API 層分開，可以單獨測試，也不綁定介面
- 不做帳號系統：每位使用者以 session id 區分，資料只屬於那個 session
- 前端在 Docker multi-stage build 中建置，由 FastAPI 提供靜態檔，整個應用只有一個 image

## 技術棧

| 層 | 技術 |
| --- | --- |
| 後端 | Python、FastAPI、Claude API（tool use、串流） |
| 前端 | React、TypeScript、Vite |
| 資料 | SQLite；職缺比對使用 embedding |
| 部署 | Docker（單一 image） |

## 開發階段

- [x] **1. 對話**：一次一題地追問，回覆以 SSE 即時串流
- [ ] **2. 記憶**：以 tool use 存取事實筆記，下次接著聊
- [ ] **3. 產出**：成果句與整份履歷，附來源；加入防捏造 eval
- [ ] **4. 職缺對照**：RAG 比對需求與經歷，產出客製版本
- [ ] **5. 上線**：公開 demo 網址（每人有使用次數上限，也可以填入自己的 API key 不受限制）
- [ ] **6. 檔案**：上傳 PDF 履歷、匯出 PDF

## 隱私

履歷是很私人的資料，所以先講清楚資料去了哪裡：

- **對話內容會送到 Claude API** 產生回覆，依 Anthropic 的 API 政策處理。
- **公開 demo 不保留你的資料。** 筆記只跟著你的 session，session 結束就刪除；不需要註冊，也不收集姓名或 Email。
- **想完全掌握資料，就在本機執行。** 資料只存在你自己電腦上的 SQLite 檔案。
- **填入自己的 API key 時**，key 只用在你的 session，不會被儲存。

## 本機執行

需要一組 Claude API 金鑰（到 [Claude Console](https://platform.claude.com) 申請）。

```bash
cp .env.example .env          # 填入 ANTHROPIC_API_KEY
docker compose up --build     # 開啟 http://localhost:8000
```

<details>
<summary>開發模式：前後端分開跑，改了程式碼會自動重新載入</summary>

```bash
# 後端
cd backend
python3.12 -m venv venv && source venv/bin/activate
pip install -r requirements-dev.txt
export ANTHROPIC_API_KEY=...    # 或先用 `ant auth login` 登入
uvicorn app.main:app --reload   # http://localhost:8000

# 前端（另開一個終端機）
cd frontend
npm install
npm run dev                     # 開啟 http://localhost:5173，/api 會轉給後端
```

</details>

### 測試

```bash
cd backend && pytest            # Claude 由假的串流取代，不需要金鑰、不花錢
cd frontend && npm run lint
```

## 為什麼做這個

這個專案的前身是我自己用的一組 Claude Code 指令：盤點、追問、改寫、對照職缺、定稿。實際用來改自己的履歷，確定這個流程有效之後，才把它做成任何人都能用的網頁應用。

我想學 LLM 應用開發：API 串接、tool use、記憶、RAG、eval。與其照著教學做 demo，不如做一個自己真的會用的工具，每一項技術都有它非用不可的理由。

很多人寫履歷時會看輕自己，把做過的事說得很小。希望這個工具能像一位有耐心的朋友，陪人看見自己真正的價值，而且每一句都站得住腳。

## 授權

[MIT License](LICENSE)
