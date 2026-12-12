---
name: social-reach
description: 不登入任何帳號，讀主流社群媒體的公開內容：YouTube、Instagram（Reels 跟照片貼文）、TikTok、X（含整串回覆）、脆 Threads（含留言）、臉書粉專（含留言）、Reddit（含留言）、LinkedIn。可以丟連結直接讀，也可以用關鍵字搜某個平台的貼文，影片在本機轉成逐字稿。Use when 老闆貼出社群貼文或影片連結、說「這支影片在講什麼」「去 IG／脆／X 搜一下大家怎麼講 XX」，或自我進修要消化 Podcast、YouTube、Reels。
---

# social-reach：不登入讀社群媒體

讀完的內容照 card-write 寫成卡片，Source 寫連結跟影片時間點。

## 第一原則：不用帳號、只讀

- 不登入任何社群平台，不借老闆瀏覽器裡的登入（不複製 cookie、不用他的瀏覽器設定）
- 只讀：不按讚、不留言、不追蹤、不發文
- 讀不到的（社團、私人帳號、要登入才看得到的）就照實寫「讀不到」，不想辦法繞

## 第一次用之前要裝的（只裝一次）

- 一定要：Python 3.10 以上、[uv](https://docs.astral.sh/uv/)、[Agent Reach](https://github.com/Panniantong/Agent-Reach)（`uv tool install` 照它的說明裝，附 yt-dlp 跟網頁搜尋）
- 影片轉逐字稿：`pip3 install --user faster-whisper`
- 截影片畫面：`pip3 install --user av pillow`
- 臉書、Reddit、LinkedIn：電腦裡要有 Google Chrome（Mac 版路徑寫在程式開頭的 CHROME）
- YouTube 拿聲音：裝 [deno](https://deno.com)（解 YouTube 簽章用）

沒裝的部分，那幾個平台會讀不到，其他照常。裝東西前先問老闆。

## 指令

在 Agent 資料夾裡跑，照抄這幾行（不要先存成變數，每次指令的變數不會留到下一次）：

```bash
python3 -I .claude/skills/social-reach/social.py read "<連結>" ["<連結>" ...]               # 任何平台的連結
python3 -I .claude/skills/social-reach/social.py search "<關鍵字>" --site threads --limit 10  # 只搜那個平台，列出連結
python3 -I .claude/skills/social-reach/social.py dig "<關鍵字>" --site instagram --limit 5    # 搜尋＋全部讀完
python3 -I .claude/skills/social-reach/social.py frames "<影片連結>"                           # 截影片畫面成圖片
```

- `--site`：youtube instagram tiktok x threads facebook reddit linkedin
- `--out 檔案.md` 結果存檔、`--no-transcribe` 影片不轉逐字稿（快很多）、`--model small` 轉錄模型（要更準用 medium，慢很多）、`--max-chars 20000` 每篇最多幾個字
- 連結一律用引號包起來

## 各平台讀得到什麼

| 平台 | 讀得到 | 讀不到 |
|---|---|---|
| YouTube | 標題、說明、字幕或逐字稿 | 留言 |
| Instagram | Reels 跟照片貼文的說明、讚數、Reels 逐字稿 | 留言、帳號全部貼文列表 |
| TikTok | 說明、數字、逐字稿 | 留言 |
| X | 整串原文、回覆 | — |
| 脆 Threads | 貼文、留言、作者回覆 | — |
| 臉書 | 粉專公開貼文、留言 | 社團、個人頁 |
| Reddit | 貼文、留言 | — |
| LinkedIn | 貼文全文 | 留言 |

## 沒人講話的影片：截畫面看

很多短影音只有配樂，內容寫在畫面上。逐字稿是空的、是歌詞、跟標題對不上，或標題是清單排行卻沒念出來，就截畫面：

```bash
python3 -I .claude/skills/social-reach/social.py frames "<影片連結>"                 # 自動：畫面換掉的地方各截一張，先用這個
python3 -I .claude/skills/social-reach/social.py frames "<影片連結>" --at 3,7.5,12   # 指定秒數補截
python3 -I .claude/skills/social-reach/social.py frames "<影片連結>" --every 2       # 固定每幾秒一張
```

先看縮圖總覽（`sheet_1.jpg`，左上角是秒數），字太小就用 Read 打開那一格原圖，不要猜。截圖放在 `/tmp/social-frames/`。畫面上看到的字跟逐字稿分開寫，標「畫面 9.5 秒」。

## 拿一個主題去各平台搜

1. 主題拆成 3～6 組英文關鍵字（中文關鍵字比較容易讓搜尋壞掉）
2. 每組、每個平台跑 `search`，收集連結、去掉重複
3. 一次丟給 `read` 加 `--out` 存檔。超過 10 篇用背景跑，影片每支約 30 秒到 1 分鐘
4. 每個重點標出是哪位創作者、哪個平台講的

## 已知限制

- 搜尋只找得到搜尋引擎收錄過的貼文；被暫停（`UPSTREAM_BROKEN`、`RATE_LIMITED`）就等，不一直重試
- 抓太多太快平台會擋這台電腦的網路位址，程式每篇之間停 4 秒，不要拿掉
- X 靠 FxTwitter 這個別人架的免費服務，它關掉就讀不到
- YouTube 只抓人工字幕跟原文自動字幕，不抓自動翻譯的（最容易被擋）
