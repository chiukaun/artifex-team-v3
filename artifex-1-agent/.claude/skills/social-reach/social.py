#!/usr/bin/env python3
"""不登入任何帳號，讀主流社群媒體的公開貼文、留言、影片逐字稿。

用法：
  python3 -I social.py read <連結> [連結 ...]                   丟任何平台的連結，自己判斷怎麼讀
  python3 -I social.py search "<關鍵字>" --site <平台> [--limit 10]   只搜那個平台，列出連結
  python3 -I social.py dig "<關鍵字>" --site <平台> [--limit 5]       搜尋＋全部讀完
  python3 -I social.py frames <影片連結> [--at 1,4.5,9 | --every 2 | --sens 8] [--max 40] [--dir 資料夾]
                                                               截影片畫面成圖片，給沒人講話的影片用

平台（--site）：youtube instagram tiktok x threads facebook reddit linkedin

共通選項：
  --out 檔案.md      結果另外存成檔案
  --no-transcribe    影片不轉逐字稿（快很多）
  --model small      語音轉文字模型（tiny/base/small/medium），預設 small
  --max-chars 20000  每一篇最多保留幾個字，避免太長

各平台的讀法：
  YouTube / Instagram / TikTok   Agent Reach 內建的 yt-dlp 抓資料；有字幕用字幕，沒有就下載聲音在本機轉逐字稿
  X                              FxTwitter 公開服務，拿整串跟回覆
  脆 Threads                     Agent Reach 的網頁閱讀（Jina）
  臉書 / Reddit / LinkedIn / 其他  沒登入的空白 Chrome 在背景打開，偽裝成一般瀏覽器
"""
import hashlib
import html
import json
import os
import re
import shutil
import site
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HOME = os.path.expanduser("~")
AGENT_REACH = shutil.which("agent-reach") or os.path.join(HOME, ".local/bin/agent-reach")
YTDLP = next((p for p in (os.path.join(HOME, ".local/share/uv/tools/agent-reach/bin/yt-dlp"), shutil.which("yt-dlp"))
              if p and os.path.exists(p)), "yt-dlp")
# YouTube 要靠 JS 執行環境（deno）解簽章，沒有就只拿得到縮圖、拿不到聲音。
# 路徑寫死，從背景程式（PATH 裡沒有 Homebrew）叫也找得到
DENO = next((p for p in ("/opt/homebrew/bin/deno", "/usr/local/bin/deno", os.path.join(HOME, ".deno/bin/deno"))
             if os.path.exists(p)), None)
YT = [YTDLP] + (["--js-runtimes", f"deno:{DENO}"] if DENO else [])
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36")
PAUSE_SECONDS = 4  # 每篇之間停一下，避免平台擋這台電腦的網路位址

SITES = {
    "youtube": None,  # 用 agent-reach youtube search
    "instagram": "instagram.com/reel",
    "tiktok": "tiktok.com",
    "x": "x.com",
    "threads": "threads.com",
    "facebook": "facebook.com",
    "reddit": "reddit.com/r",
    "linkedin": "linkedin.com/posts",
}

POST_PATTERNS = {
    "instagram": r"instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/[\w-]+",
    "tiktok": r"tiktok\.com/@[\w.]+/(?:video|photo)/\d+",
    "x": r"(?:x|twitter)\.com/\w+/status/\d+",
    "threads": r"threads\.(?:com|net)/@[\w.]+/post/[\w-]+",
    "facebook": r"facebook\.com/(?:[\w.]+/(?:posts|videos)/|permalink\.php|story\.php|reel/|watch)",
    "reddit": r"reddit\.com/r/\w+/comments/\w+",
    "linkedin": r"linkedin\.com/(?:posts|pulse|feed/update)/",
    "youtube": r"(?:youtube\.com/(?:watch\?v=|shorts/)|youtu\.be/)[\w-]+",
}


def platform_of(url):
    for name, pat in POST_PATTERNS.items():
        if re.search(pat, url):
            return name
    return "web"


# ── 小工具 ──

def run(cmd, timeout=180):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def agent_reach(*args, timeout=180):
    if not os.path.exists(AGENT_REACH):
        sys.exit("找不到 agent-reach：照這個資料夾 SKILL.md 的「第一次用之前要裝的」裝好再跑")
    out = run([AGENT_REACH, *args], timeout)
    return json.loads(out.stdout)


def html_to_text(s):
    s = re.sub(r"<(script|style|svg|noscript)\b.*?</\1>", "", s, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</(p|div|li|h\d)>", "\n", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "\n", s))
    lines = [l.strip() for l in s.splitlines()]
    out = []
    for l in lines:
        if l and (not out or out[-1] != l):
            out.append(l)
    return "\n".join(out)


def clean_markdown(t):
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)          # 圖片
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)       # 連結只留文字
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t.strip()


PROFILE_ROOT = os.path.join(HOME, ".cache/social-reach")  # 沒登入任何帳號的 Chrome 設定，只存平台發給訪客的 cookie


def chrome_dom(url, plat="web", wait_ms=8000):
    """沒登入的 Chrome，偽裝成一般瀏覽器，把渲染後的網頁倒出來。
    每個平台留一份訪客設定：Reddit 這類網站第一次會出「證明你是人」，過了之後拿到訪客 cookie 就放行。
    同一份設定正在被別的程式用的話，改用一次性的空白設定。"""
    prof = os.path.join(PROFILE_ROOT, plat)
    temp = None
    if os.path.lexists(os.path.join(prof, "SingletonLock")):
        prof = temp = tempfile.mkdtemp(prefix="social-chrome-")
    os.makedirs(prof, exist_ok=True)
    try:
        out = run([CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={prof}",
                   f"--user-agent={UA}", "--disable-blink-features=AutomationControlled",
                   f"--virtual-time-budget={wait_ms}", "--window-size=1400,2000", "--dump-dom", url],
                  timeout=90)
        return out.stdout
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)


def meta_tag(s, key):
    m = re.search(r'(?:property|name)="' + re.escape(key) + r'" content="([^"]*)"', s)
    return html.unescape(m.group(1)) if m else None


TX_DIR = os.path.join(HOME, ".cache/social-reach/tx")  # 轉到一半的聲音跟逐字稿放這裡，轉完就刪


def transcribe_audio(url, model_name, _cache={}):
    """下載聲音、本機轉逐字稿。
    轉好一段就寫一段進 ~/.cache/social-reach/tx/<連結的雜湊>/。
    中途被砍掉（例如 Claude Code 背景指令撞到時間上限），同一個連結再跑一次，會從斷掉的地方接著轉"""
    if site.getusersitepackages() not in sys.path:  # 用 -I 跑時，faster-whisper 裝在使用者目錄
        sys.path.append(site.getusersitepackages())
    from faster_whisper import WhisperModel
    d = os.path.join(TX_DIR, hashlib.sha1(url.encode()).hexdigest()[:16])
    os.makedirs(d, exist_ok=True)
    part = os.path.join(d, "segments.jsonl")
    audio = [f for f in os.listdir(d) if f.startswith("a.") and not f.endswith((".part", ".ytdl"))]
    if not audio:
        out = run([*YT, "-f", "ba/b", "--no-warnings", "-o", os.path.join(d, "a.%(ext)s"), url], 600)
        audio = [f for f in os.listdir(d) if f.startswith("a.") and not f.endswith((".part", ".ytdl"))]
        if out.returncode != 0 or not audio:
            raise RuntimeError("聲音下載失敗")
    audio = os.path.join(d, audio[0])
    done, lang = [], None
    if os.path.exists(part):
        for l in open(part, encoding="utf-8"):
            try:
                x = json.loads(l)
            except ValueError:
                continue  # 被砍在寫到一半的那一行
            if "lang" in x:
                lang = x["lang"]
            else:
                done.append(x)
        with open(part, "rb+") as f:  # 最後一行沒寫完的話先補換行，接著寫的才不會黏上去
            f.seek(0, 2)
            if f.tell():
                f.seek(-1, 2)
                if f.read(1) != b"\n":
                    f.write(b"\n")
    start = done[-1]["end"] if done else 0
    if start:
        print(f"（上次轉到 {int(start // 60)}:{int(start % 60):02d} 被中斷，從那裡接著轉）", file=sys.stderr, flush=True)
    if model_name not in _cache:
        _cache[model_name] = WhisperModel(model_name, device="cpu", compute_type="int8")
    with open(part, "a", encoding="utf-8") as f:
        segs, info = _cache[model_name].transcribe(audio, language=lang, clip_timestamps=[start] if start else "0")
        if lang is None:
            lang = info.language
            f.write(json.dumps({"lang": lang}) + "\n")
            f.flush()
        for seg in segs:  # 產生器在這裡讀完，真的在轉是在這裡
            x = {"start": seg.start, "end": seg.end, "text": seg.text.strip()}
            done.append(x)
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
            f.flush()
    shutil.rmtree(d, ignore_errors=True)
    return lang, " ".join(x["text"] for x in done)


def original_language(m):
    """影片原本講的語言。多語配音的影片，yt-dlp 的 language 欄位會錯（英文演講標成 ar），
    要看聲音軌：原音那一軌的 format_note 寫 original、language_preference 是 10"""
    for f in m.get("formats") or []:
        if f.get("vcodec") == "none" and f.get("language") and (
                "original" in (f.get("format_note") or "").lower() or (f.get("language_preference") or -1) >= 10):
            return f["language"]
    return m.get("language")


def pick_orig_subs(m):
    """從自動字幕裡挑原文那一條（<語言>-orig）。多語配音的影片每種配音都有一條 -orig，
    以前用 .*-orig 會抓到日文、法文。挑不出來就回 None，讓它改用本機轉錄聽原音"""
    keys = sorted(k for k in (m.get("automatic_captions") or {}) if k.endswith("-orig"))
    if len(keys) <= 1:
        return keys[0] if keys else None
    lang = original_language(m)
    if not lang:
        return None
    base = lang.split("-")[0]
    for k in (f"{lang}-orig", f"{base}-orig"):
        if k in keys:
            return k
    same = [k for k in keys if k.split("-")[0] == base]
    return same[0] if same else None


def youtube_subtitle(url, meta=None):
    """先找人工字幕，再找原文自動字幕（影片原本語言的 -orig）。不抓自動翻譯的字幕，那種最容易被 YouTube 擋。"""
    if meta is None:
        out = run([*YT, "-j", "--no-warnings", "--skip-download", url], 180)
        try:
            meta = json.loads(out.stdout.splitlines()[0])
        except (IndexError, ValueError):
            meta = {}
    orig = pick_orig_subs(meta)
    tries = [["--write-subs", "--sub-langs", "zh-TW,zh-Hant,zh,en,en-US,en-GB"]]
    if orig:
        tries.append(["--write-auto-subs", "--sub-langs", orig])
    with tempfile.TemporaryDirectory() as tmp:
        for flags in tries:
            run([*YT, "--skip-download", "--no-warnings", *flags, "--sub-format", "vtt",
                 "-o", os.path.join(tmp, "s"), url], 180)
            vtts = [f for f in os.listdir(tmp) if f.endswith(".vtt")]
            if vtts:
                lines = open(os.path.join(tmp, vtts[0]), encoding="utf-8").read().splitlines()
                out = []
                for l in lines:
                    if "-->" in l or l.startswith(("WEBVTT", "Kind:", "Language:")) or not l.strip():
                        continue
                    t = re.sub(r"<[^>]+>", "", l).strip()
                    if t and (not out or out[-1] != t):
                        out.append(t)
                return vtts[0].split(".")[-2], " ".join(out)
    return None, None


def fmt_date(d):
    return f"{d[:4]}-{d[4:6]}-{d[6:]}" if d and len(d) == 8 else (d or "")


# ── 各平台 ──

def read_video(url, plat, opts):
    out = run([*YT, "-j", "--no-warnings", url], 180)
    if out.returncode != 0:
        if plat == "instagram":  # 照片貼文沒有影片，改用瀏覽器讀
            return read_browser(url, plat, opts)
        raise RuntimeError((out.stderr.strip().splitlines() or ["yt-dlp 失敗"])[-1])
    m = json.loads(out.stdout.splitlines()[0])  # 多張照片的貼文會一張一行，取第一行的資料
    lines = [
        f"- 帳號：{m.get('channel') or m.get('uploader_id') or ''}（{m.get('uploader') or ''}）",
        f"- 日期：{fmt_date(m.get('upload_date'))}",
        f"- 片長：{str(round(m['duration'])) + ' 秒' if m.get('duration') else '不明'}",
        f"- 按讚：{m.get('like_count')}　留言：{m.get('comment_count')}　觀看：{m.get('view_count')}",
        "", "說明文字：", (m.get("description") or "（沒有）").strip(), "",
    ]
    if m.get("title") and plat == "youtube":
        lines.insert(0, f"- 標題：{m['title']}")
    if opts["transcribe"]:
        lang, text = (youtube_subtitle(url, m) if plat == "youtube" else (None, None))
        src = "字幕"
        if not text:
            try:
                lang, text = transcribe_audio(url, opts["model"])
                src = "本機語音轉文字"
            except Exception as e:
                lang, text = None, f"（逐字稿失敗：{e}）"
        lines += [f"逐字稿（{src}，語言：{lang}）：", text or "（沒有聽到人聲）", ""]
        dur = m.get("duration") or 0
        if not text or text.startswith("（逐字稿失敗") or (dur and len(text) < dur * 3):
            lines += ["（逐字稿很少或沒有。這支可能沒人講話、只有配樂，內容在畫面上：用 frames 截畫面來看）", ""]
    return "\n".join(lines)


def read_x(url, plat, opts):
    tid = re.search(r"/status/(\d+)", url).group(1)
    api = f"https://api.fxtwitter.com/2/conversation/{tid}"
    req = lambda u: json.load(urllib.request.urlopen(
        urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30))
    d = req(api)
    st, au = d.get("status") or {}, d.get("author") or {}
    lines = [
        f"- 帳號：@{au.get('screen_name')}（{au.get('name')}，{au.get('followers')} 追蹤者）",
        f"- 日期：{st.get('created_at')}",
        f"- 按讚：{st.get('likes')}　回覆：{st.get('replies')}　轉推：{st.get('reposts')}　觀看：{st.get('views')}",
        "",
    ]
    thread = d.get("thread") or [st]
    lines += ["原作者整串：", *[f"[{i + 1}] {t.get('text', '').strip()}" for i, t in enumerate(thread)], ""]
    replies, cur, pages = list(d.get("replies") or []), (d.get("cursor") or {}).get("bottom"), 1
    while cur and pages < opts["max_pages"]:
        time.sleep(1)
        nd = req(api + "?cursor=" + urllib.parse.quote(cur))
        more = nd.get("replies") or []
        if not more:
            break
        replies += more
        nc = (nd.get("cursor") or {}).get("bottom")
        cur, pages = (nc if nc != cur else None), pages + 1
    seen = {t.get("id") for t in thread}
    replies = [r for r in replies if r.get("id") not in seen]
    lines.append(f"回覆（{len(replies)} 則）：")
    for r in replies:
        ra = (r.get("author") or {}).get("screen_name")
        lines.append(f"- @{ra}（{r.get('likes')} 讚）：{(r.get('text') or '').strip()}")
    return "\n".join(lines)


def read_threads(url, plat, opts):
    d = agent_reach("read", url)
    if not d.get("ok") or not d.get("items"):
        return read_browser(url, plat, opts)
    t = clean_markdown(d["items"][0].get("text") or "")
    i = t.find("views")
    return t[i:] if i >= 0 else t


BLOCKED = ("blocked by network security", "Prove your humanity", "Log in to use old Reddit")
WARMUP = {"reddit": "https://old.reddit.com/"}  # 被擋時先去這裡走一圈拿訪客 cookie


def read_browser(url, plat, opts):
    for attempt in range(3):
        s = chrome_dom(url, plat)
        if not s:
            raise RuntimeError("瀏覽器沒有回應")
        text = html_to_text(s)
        bad = next((b for b in BLOCKED if b in text), None)
        if not bad:
            break
        if attempt == 2:
            raise RuntimeError(f"被平台擋下來（{bad}）")
        if plat in WARMUP:
            chrome_dom(WARMUP[plat], plat)
        time.sleep(3)
    head = []
    desc = meta_tag(s, "og:description")
    if desc and plat in ("instagram", "linkedin"):
        head = ["摘要（網頁自帶）：", desc, ""]
    return "\n".join(head + ["網頁內容：", text])


# ── 看畫面（沒人講話、只有配樂、畫面上有字的影片）──

def _lib_path():
    if site.getusersitepackages() not in sys.path:  # PyAV、Pillow 跟 faster-whisper 一起裝在使用者目錄
        sys.path.append(site.getusersitepackages())


def video_frames(url, out_dir, at=None, every=None, sens=8.0, max_frames=40):
    """下載影片，截畫面存成 jpg，另外做幾張縮圖總覽。截哪幾秒由呼叫的人決定：
    at=[秒, ...] 指定秒數；every=N 每 N 秒一張；都沒給就自動抓「畫面換了」的那幾格。"""
    _lib_path()
    import av
    from PIL import Image, ImageDraw, ImageFont
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".jpg"):
            os.remove(os.path.join(out_dir, f))
    with tempfile.TemporaryDirectory() as tmp:
        out = run([*YT, "-f", "bv*[height<=720]/b[height<=720]/bv*/b", "--no-warnings",
                   "-o", os.path.join(tmp, "v.%(ext)s"), url], 600)
        files = [f for f in os.listdir(tmp) if f.startswith("v.")]
        if out.returncode != 0 or not files:
            raise RuntimeError((out.stderr.strip().splitlines() or ["影片下載失敗"])[-1])
        box = av.open(os.path.join(tmp, files[0]))
        stream = box.streams.video[0]
        duration = float(box.duration / 1e6) if box.duration else None
        targets = sorted(at) if at else None
        if every and not targets:
            targets = [round(i * every, 2) for i in range(int((duration or 600) / every) + 1)]
        picked, last_small, saved_t, sample_t, prev = [], None, -9.0, -9.0, None
        for frame in box.decode(stream):
            if frame.time is None:
                continue
            t = float(frame.time)
            if targets is not None:
                while targets and t >= targets[0]:
                    picked.append((t, frame.to_image()))
                    targets.pop(0)
                if not targets:
                    break
                continue
            prev = (t, frame)
            if t - sample_t < 0.25:  # 自動模式一秒看四格就夠
                continue
            sample_t = t
            img = frame.to_image()
            small = img.convert("L").resize((64, 64))
            if last_small is None:
                picked.append((t, img))
                last_small, saved_t = small, t
                continue
            diff = sum(abs(a - b) for a, b in zip(small.getdata(), last_small.getdata())) / 4096
            if diff >= sens and t - saved_t >= 0.5:
                picked.append((t, img))
                last_small, saved_t = small, t
        if targets is None and prev and picked and prev[0] - picked[-1][0] > 1.0:
            picked.append((prev[0], prev[1].to_image()))  # 補最後一格，結尾常有重點
        box.close()
    if len(picked) > max_frames:  # 太多就平均挑，留頭留尾
        step = (len(picked) - 1) / (max_frames - 1)
        picked = [picked[round(i * step)] for i in range(max_frames)]
    paths = []
    for t, img in picked:
        p = os.path.join(out_dir, f"f_{t:07.2f}s.jpg")
        img.convert("RGB").save(p, quality=88)
        paths.append((t, p))
    try:
        font = ImageFont.load_default(size=30)
    except TypeError:
        font = ImageFont.load_default()
    sheets, per = [], 8
    for s in range(0, len(paths), per):
        chunk = paths[s:s + per]
        thumbs = []
        for t, p in chunk:
            im = Image.open(p).convert("RGB")
            im.thumbnail((360, 640))
            d = ImageDraw.Draw(im)
            d.rectangle([0, 0, 120, 38], fill=(0, 0, 0))
            d.text((6, 3), f"{t:.1f}s", fill=(255, 255, 0), font=font)
            thumbs.append(im)
        w = max(i.width for i in thumbs)
        h = max(i.height for i in thumbs)
        cols = min(4, len(thumbs))
        rows = (len(thumbs) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * w + (cols - 1) * 6, rows * h + (rows - 1) * 6), (40, 40, 40))
        for i, im in enumerate(thumbs):
            sheet.paste(im, ((i % cols) * (w + 6), (i // cols) * (h + 6)))
        sp = os.path.join(out_dir, f"sheet_{s // per + 1}.jpg")
        sheet.save(sp, quality=85)
        sheets.append(sp)
    return duration, paths, sheets


def frames_report(url, out_dir, at, every, sens, max_frames):
    duration, paths, sheets = video_frames(url, out_dir, at, every, sens, max_frames)
    mode = (f"指定秒數 {','.join(str(a) for a in at)}" if at else
            f"每 {every} 秒一張" if every else f"自動抓畫面換掉的地方（靈敏度 {sens}）")
    lines = [f"## [frames] {url}",
             f"- 片長：{round(duration, 1) if duration else '不明'} 秒　截法：{mode}　共 {len(paths)} 張",
             f"- 存在：{out_dir}", "", "縮圖總覽（先看這幾張，左上角是秒數）："]
    lines += [f"  {p}" for p in sheets]
    lines += ["", "每一張原圖（字太小看不清楚，就打開這張）："]
    lines += [f"  {t:6.1f}s  {p}" for t, p in paths]
    return "\n".join(lines)


READERS = {"youtube": read_video, "instagram": read_video, "tiktok": read_video,
           "x": read_x, "threads": read_threads}


def read_one(url, opts):
    url = url.strip()
    plat = platform_of(url)
    if plat == "reddit":
        url = re.sub(r"//(old|np)\.reddit", "//www.reddit", url)
    try:
        body = READERS.get(plat, read_browser)(url, plat, opts)
    except Exception as e:
        body = f"讀取失敗：{e}"
    if len(body) > opts["max_chars"]:
        body = body[:opts["max_chars"]] + f"\n…（後面截掉，原本 {len(body)} 字）"
    return f"## [{plat}] {url}\n{body}\n"


# ── 搜尋 ──

def search(query, site_name, limit):
    if site_name not in SITES:
        sys.exit(f"--site 要是這幾個之一：{' '.join(SITES)}")
    if site_name == "youtube":
        d = agent_reach("youtube", "search", query, "--limit", str(limit))
        return [{"url": i["url"], "title": f"{i.get('author') or ''} | {i.get('title') or ''}"}
                for i in d.get("items", [])]
    d = agent_reach("web", "search", f"site:{SITES[site_name]} {query}", "--limit", str(limit * 2))
    if not d.get("ok"):
        sys.exit(f"搜尋失敗：{d.get('error')}")
    seen, results = set(), []
    for item in d["items"]:
        url = item.get("url") if item.get("url") not in (None, "None") else None
        if not url:
            m = re.search(r"URL: (\S+)", item.get("text") or "")
            url = m.group(1) if m else None
        if url and site_name == "x":  # X 常搜到長串整理站，把網址換回 X 貼文
            m = re.search(r"(?:unrollnow\.com/status|threadreaderapp\.com/thread|twstalker\.com/\w+/status)/(\d+)", url)
            if m:
                url = f"https://x.com/i/status/{m.group(1)}"
        if not url or platform_of(url) != site_name:
            continue
        url = url.split("?")[0] if site_name != "facebook" else url
        if url in seen:
            continue
        seen.add(url)
        results.append({"url": url, "title": (item.get("title") or "").strip()})
        if len(results) >= limit:
            break
    return results


# ── 主程式 ──

def main():
    args = sys.argv[1:]
    if not args or args[0] not in ("read", "search", "dig", "frames"):
        sys.exit(__doc__)
    cmd, rest = args[0], args[1:]

    def opt(name, default):
        if name in rest:
            i = rest.index(name)
            val = rest[i + 1]
            del rest[i:i + 2]
            return val
        return default

    if cmd == "frames":
        at = opt("--at", None)
        at = [float(x) for x in at.split(",")] if at else None
        every = opt("--every", None)
        every = float(every) if every else None
        sens = float(opt("--sens", 8))
        max_frames = int(opt("--max", 40))
        out_dir = opt("--dir", None)
        if not rest:
            sys.exit(__doc__)
        for i, u in enumerate(rest):
            if i:
                time.sleep(PAUSE_SECONDS)
            vid = re.sub(r"[^\w-]", "_", u.rstrip("/").split("/")[-1].split("?v=")[-1])[:40]
            d = out_dir if (out_dir and len(rest) == 1) else os.path.join(out_dir or "/tmp/social-frames", vid)
            try:
                print(frames_report(u, d, at, every, sens, max_frames) + "\n")
            except Exception as e:
                print(f"## [frames] {u}\n截畫面失敗：{e}\n")
        return

    out_file = opt("--out", None)
    site_name = opt("--site", None)
    limit = int(opt("--limit", 10 if cmd == "search" else 5))
    opts = {"model": opt("--model", "small"), "max_chars": int(opt("--max-chars", 20000)),
            "max_pages": int(opt("--max-pages", 5)), "transcribe": "--no-transcribe" not in rest}
    rest = [r for r in rest if r != "--no-transcribe"]
    if not rest or (cmd != "read" and not site_name):
        sys.exit(__doc__)

    parts = []
    if cmd == "search":
        for i, r in enumerate(search(" ".join(rest), site_name, limit), 1):
            parts.append(f"{i}. {r['title']}\n   {r['url']}")
    else:
        if cmd == "dig":
            urls = [r["url"] for r in search(" ".join(rest), site_name, limit)]
            parts.append(f"# 搜尋：{' '.join(rest)}（{site_name}，找到 {len(urls)} 篇）\n")
        else:
            urls = [u for r in rest for u in r.split()]
        for i, u in enumerate(urls):
            if i:
                time.sleep(PAUSE_SECONDS)
            print(f"[{i + 1}/{len(urls)}] {u}", file=sys.stderr, flush=True)
            parts.append(read_one(u, opts))

    result = "\n".join(parts)
    print(result)
    if out_file:
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(result + "\n")


if __name__ == "__main__":
    main()
