#!/usr/bin/env python3
"""筆記盒健康檢查：數東西的程式（唯讀，不改任何檔案）

用法：
  python3 -I zk_health.py <vault 路徑> [--json 輸出.json]

印出一份 Markdown，包含 A～H 組的數字跟綠黃紅，還有 I 組眼睛要看的抽樣名單。
指標的定義、門檻、為什麼，見技能資料夾裡的 references/怎麼判斷健康.md。
抽樣跟亂數都用 vault 資料夾名當種子，同一個庫重跑結果一樣（庫的內容沒變的話）。

範圍：
  卡片＝`005 CARDS/` 底下的 .md。檔名 ZK 開頭的（魯曼的複製卡、ZK1 索引頁）不算分，另列「魯曼複製進度」。
  索引頁＝`003 ATLAS/` 底下的 .md，檔名有「清單」「名單」「書單」的算清單，不算索引頁；有 3 行以上表格的算地圖，也不算。
  工作文件＝002、004、006、009、010、011 開頭的資料夾。
"""
import os, re, sys, json, random, statistics, datetime
from collections import defaultdict, Counter

# ---------- 讀檔 ----------
ROOT = os.path.abspath(sys.argv[1])
VAULT = os.path.basename(ROOT.rstrip("/"))
JSON_OUT = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
NOW = datetime.datetime.now()
SEED = VAULT

CARD_DIR = "005 CARDS"
ATLAS_DIR = "003 ATLAS"
WORK_PREFIX = ("002", "004", "006", "009", "010", "011")
SKIP_DIRS = {".git", ".obsidian", ".claude", ".trash", "node_modules"}
LIST_WORDS = ("清單", "名單", "書單")

ID_RE = re.compile(r"^(\d+(?:[a-z]+\d+)*[a-z]*)\. ")       # 合法的 Folgezettel：數字字母交替
ANY_PREFIX_RE = re.compile(r"^([0-9A-Za-z]+)\. ")
LINK_RE = re.compile(r"!?\[\[([^\]\|#]+)(?:#[^\]\|]*)?(?:\|[^\]]*)?\]\]")
CREATED_RE = re.compile(r"CREATED:: ?(\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))?")


def parse_created(cm):
    # 有的庫只寫日期、沒寫時間（例如 `CREATED:: 2026-11-25 `），一樣要認
    if not cm:
        return None
    return datetime.datetime.strptime(cm.group(1) + " " + (cm.group(2) or "00:00"), "%Y-%m-%d %H:%M")


def read(p):
    try:
        return open(p, encoding="utf-8").read()
    except Exception:
        return ""


def strip_code(text):
    """拿掉 ``` 區塊跟行內 `code`，連結只算正文裡的"""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


all_files = []          # (相對路徑, 檔名不含 .md 或含副檔名)
for d, dirs, fs in os.walk(ROOT):
    dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
    for f in fs:
        rel = os.path.relpath(os.path.join(d, f), ROOT)
        all_files.append(rel)

by_base = defaultdict(list)     # Obsidian 照檔名解析連結
for rel in all_files:
    base = os.path.basename(rel)
    by_base[base[:-3] if base.endswith(".md") else base].append(rel)
    if base.endswith(".md"):
        by_base[base].append(rel)


def resolve(target):
    t = target.strip()
    if not t:
        return None
    if "/" in t:
        cand = t if t.endswith(".md") or "." in os.path.basename(t) else t + ".md"
        for rel in all_files:
            if rel == cand or rel.endswith("/" + cand):
                return rel
        t = os.path.basename(t)
    hits = by_base.get(t)
    return hits[0] if hits else None


def links_in(text):
    return [m.group(1) for m in LINK_RE.finditer(strip_code(text))]


# ---------- 卡片 ----------
cards = {}          # rel -> dict
zk_files = []
for rel in all_files:
    if not rel.startswith(CARD_DIR + "/") or not rel.endswith(".md"):
        continue
    fn = os.path.basename(rel)
    if fn.startswith("ZK"):
        zk_files.append(rel)
        continue
    text = read(os.path.join(ROOT, rel))
    m = ID_RE.match(fn)
    cid = m.group(1) if m else None
    # 正文＝延伸區以上；延伸區＝#### 延伸 到 CREATED 或 ##### Source
    lines = text.split("\n")
    ext_start = next((i for i, l in enumerate(lines) if l.strip().startswith("#### 延伸")), None)
    end = next((i for i, l in enumerate(lines) if "CREATED::" in l or l.strip().startswith("##### Source")), len(lines))
    if ext_start is not None and ext_start < end:
        body_lines, ext_lines = lines[:ext_start], lines[ext_start + 1:end]
    else:
        body_lines, ext_lines = lines[:end], []
    cm = CREATED_RE.search(text)
    created = parse_created(cm)
    cards[rel] = dict(rel=rel, fn=fn, id=cid, text=text, body="\n".join(body_lines),
                      ext_lines=ext_lines, created=created)

id2rel = {}
dup_ids = []
for rel, c in cards.items():
    if c["id"]:
        if c["id"] in id2rel:
            dup_ids.append(c["id"])
        id2rel.setdefault(c["id"], rel)


def segs(cid):
    return re.findall(r"\d+|[a-z]+", cid)


def parent_id(cid):
    s = segs(cid)
    return "".join(s[:-1]) if len(s) > 1 else None


def top(cid):
    return segs(cid)[0] if cid else None


# 卡片之間的連結（去重）
out_links = defaultdict(set)    # rel -> set(rel)
in_links = defaultdict(set)
broken = []                     # (來源, 目標)
total_links = 0
for rel, c in cards.items():
    for t in links_in(c["text"]):
        total_links += 1
        r = resolve(t)
        if r is None:
            broken.append((rel, t))
        elif r in cards and r != rel:
            out_links[rel].add(r)
            in_links[r].add(rel)

# ---------- 索引頁 ----------
atlas_pages, list_pages, zk_atlas, map_pages = [], [], [], []
for rel in all_files:
    if not rel.startswith(ATLAS_DIR + "/") or not rel.endswith(".md"):
        continue
    fn = os.path.basename(rel)
    if fn.startswith("ZK"):
        zk_atlas.append(rel)
    elif any(w in fn for w in LIST_WORDS):
        list_pages.append(rel)
    elif sum(1 for l in read(os.path.join(ROOT, rel)).split("\n") if l.strip().startswith("|")) >= 3:
        # 有表格的是地圖或報告（例如「內容的科學：知識地圖」），不是索引頁；跟清單一樣另外列
        map_pages.append(rel)
    else:
        atlas_pages.append(rel)

keywords = []           # (頁, 關鍵字, [卡 rel])
atlas_card_links = defaultdict(set)
for rel in atlas_pages:
    text = strip_code(read(os.path.join(ROOT, rel)))
    for t in links_in(text):
        total_links += 1
        if resolve(t) is None:
            broken.append((rel, t))
    kw = None
    for line in text.split("\n"):
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">") or s == "---" or "CREATED::" in s:
            continue
        ls = [resolve(t) for t in links_in(s)]
        card_ls = [r for r in ls if r in cards]
        if card_ls:
            atlas_card_links[rel].update(card_ls)
            if kw is None:
                kw = (rel, "（沒有關鍵字）", [])
                keywords.append(kw)
            kw[2].extend(x for x in card_ls if x not in kw[2])
        elif not ls:
            kw = (rel, s, [])
            keywords.append(kw)
keywords = [k for k in keywords if k[2]]
entries = set().union(*atlas_card_links.values()) if atlas_card_links else set()

# ---------- 計算 ----------
N = len(cards)

# 新開的庫 005 CARDS 是空的，照常算會打出一排紅燈（0/0 也算紅），
# 讀的人會以為盒子生病了。空盒子沒有東西可以體檢，直接說清楚，不打燈。
if N == 0:
    msg = [f"# 體檢數字：{VAULT}", "",
           f"跑的時間：{NOW:%Y-%m-%d %H:%M}　卡片 0 張　索引頁 {len(atlas_pages)} 頁　亂數種子：{SEED}", "",
           "## 盒子是空的", "",
           f"`005 CARDS/` 裡沒有算得到的卡（ZK 開頭的不算，這個庫有 {len(zk_files)} 個），沒有東西可以體檢，所以不打燈、不下總評。",
           "體檢表寫「盒子還沒開始」就好，不算要修。等卡寫進來、接上索引頁之後再跑。"]
    print("\n".join(msg))
    if JSON_OUT:
        json.dump(dict(vault=VAULT, run=NOW.strftime("%Y-%m-%d %H:%M"), cards=0, empty=True,
                       atlas_pages=len(atlas_pages), zk_files=len(zk_files)),
                  open(JSON_OUT, "w"), ensure_ascii=False, indent=1)
    sys.exit(0)

R = {}          # 結果
rng = random.Random(SEED)


def pct(a, b):
    return 0.0 if b == 0 else 100.0 * a / b


def light(val, green, yellow, higher_better=True):
    """green/yellow 是門檻；回傳 綠/黃/紅"""
    if higher_better:
        return "綠" if val >= green else ("黃" if val >= yellow else "紅")
    return "綠" if val <= green else ("黃" if val <= yellow else "紅")


# A1 斷連結
R["A1"] = dict(name="斷掉的連結", value=len(broken), total=total_links,
               pct=pct(len(broken), total_links),
               light="綠" if not broken else light(pct(len(broken), total_links), 0, 0.5, False),
               sample=broken[:15])
# A2 半形逗號
comma = [r for r in all_files if (r.startswith(CARD_DIR + "/") or r.startswith(ATLAS_DIR + "/")) and "," in os.path.basename(r)]
R["A2"] = dict(name="檔名有半形逗號", value=len(comma), light="綠" if not comma else "紅", sample=comma[:10])
# A3 INBOX 留卡
inbox = []
for rel in all_files:
    if rel.startswith("001 INBOX/") and rel.endswith(".md") and "交辦計劃書" not in rel and not os.path.basename(rel).startswith("ZK"):
        t = read(os.path.join(ROOT, rel))
        if "CREATED::" in t and "Source" in t:
            cm = CREATED_RE.search(t)
            age = (NOW - parse_created(cm)).days if cm else None
            inbox.append((rel, age))
stale = [x for x in inbox if x[1] is not None and x[1] > 7]
R["A3"] = dict(name="INBOX 留卡（超過 7 天）", value=len(stale), all_cardlike=len(inbox),
               light="綠" if not stale else ("黃" if len(stale) <= 10 else "紅"), sample=[x[0] for x in stale[:10]])
# A4 編號格式
bad_prefix = [c["fn"] for c in cards.values() if not c["id"]]
R["A4"] = dict(name="編號格式不合法或重複", value=len(bad_prefix) + len(dup_ids),
               light="綠" if not (bad_prefix or dup_ids) else "紅", sample=(bad_prefix + dup_ids)[:10])

# B1 從索引頁走得到
seen = set(entries)
stack = list(entries)
while stack:
    x = stack.pop()
    for y in out_links[x]:
        if y not in seen:
            seen.add(y)
            stack.append(y)
unreach = [r for r in cards if r not in seen]
clusters = Counter(top(cards[r]["id"]) or "（無編號）" for r in unreach)
R["B1"] = dict(name="從索引頁走得到的卡", value=len(seen), total=N, pct=pct(len(seen), N),
               light=light(pct(len(seen), N), 95, 80), entries=len(entries),
               unreach_by_top=clusters.most_common(10),
               unreach_sample=[cards[r]["fn"] for r in sorted(unreach, key=lambda r: cards[r]["fn"])[:10]])
# B2 孤島卡
islands = [r for r in cards if not in_links[r] and not out_links[r]]
R["B2"] = dict(name="孤島卡（沒人連進來、也沒連出去）", value=len(islands), pct=pct(len(islands), N),
               light=light(pct(len(islands), N), 1, 5, False),
               indexed=sum(1 for r in islands if r in entries),
               sample=[cards[r]["fn"] for r in islands[:10]])

# C1 編號跟上游卡對不上
nonroot = [r for r, c in cards.items() if c["id"] and parent_id(c["id"])]
mismatch = []
for r in nonroot:
    p = parent_id(cards[r]["id"])
    pr = id2rel.get(p)
    if pr is None:
        mismatch.append((cards[r]["fn"], f"母卡 {p} 不存在"))
    elif r not in out_links[pr]:
        mismatch.append((cards[r]["fn"], f"母卡 {p} 沒連它"))
R["C1"] = dict(name="編號跟上游卡對不上", value=len(mismatch), total=len(nonroot),
               pct=pct(len(mismatch), len(nonroot)), light=light(pct(len(mismatch), len(nonroot)), 1, 5, False),
               no_parent=sum(1 for m in mismatch if "不存在" in m[1]), sample=mismatch[:12])
roots = [r for r, c in cards.items() if c["id"] and not parent_id(c["id"])]
R["C2"] = dict(name="根卡比例（描述）", value=len(roots), pct=pct(len(roots), N))


# D1 跨枝連結、D2 遠距捷徑
def is_tree(a, b):
    ia, ib = cards[a]["id"], cards[b]["id"]
    if not ia or not ib:
        return False
    return parent_id(ib) == ia or parent_id(ia) == ib


cross = [(a, b) for a in cards for b in out_links[a] if not is_tree(a, b)]
far = [(a, b) for a, b in cross if cards[a]["id"] and cards[b]["id"] and top(cards[a]["id"]) != top(cards[b]["id"])]
R["D1"] = dict(name="跨枝連結密度（每張卡幾條）", value=round(len(cross) / N, 3) if N else 0, count=len(cross),
               light=light(len(cross) / N if N else 0, 0.5, 0.2))
R["D2"] = dict(name="遠距捷徑比例（跨枝連結裡跨頂層數字的）", value=len(far), pct=pct(len(far), len(cross)),
               light=("不算" if not cross else ("綠" if pct(len(far), len(cross)) >= 30 else "黃")))

# D3 一個入口打開多大一片：從入口卡出發，順著連結走、可以回頭換路，總共讀得到幾張
# 不量「隨機往下點幾步碰到死路」：連結只寫在上游卡，葉子卡一定是死路，
# 量到的只是入口以下的樹有多深，入口指得越深分數越低，跟操作原則第五節「入口可以是深層子節點」打架。
WALK = 12   # 跟 I4 試走一次的上限一樣：一趟 walk-the-box 最多讀 12 張


def reach(e):
    seen, st = {e}, [e]
    while st:
        x = st.pop()
        for y in out_links[x]:
            if y not in seen:
                seen.add(y)
                st.append(y)
    return len(seen) - 1


reach_n = {e: reach(e) for e in entries}
full = [e for e in entries if reach_n[e] >= WALK]
dead_entries = sorted(cards[e]["fn"] for e in entries if reach_n[e] == 0)
full_pct = pct(len(full), len(entries))
R["D3"] = dict(name=f"從入口進去讀得到 {WALK} 張以上的入口", value=len(full), total=len(entries), pct=full_pct,
               median=statistics.median(reach_n.values()) if reach_n else 0,
               dead=len(dead_entries), dead_sample=dead_entries[:10],
               light=light(full_pct, 60, 30) if entries else "紅")

# D4 hub
hubs = sorted(cards, key=lambda r: (-len(in_links[r]), cards[r]["fn"]))[:5]
R["D4"] = dict(name="hub（被最多卡連進來的前 5 張）",
               list=[(cards[h]["fn"], len(in_links[h]),
                      len({top(cards[s]["id"]) for s in in_links[h] if cards[s]["id"]})) for h in hubs])

# E1 有引路詞、E2 一排相關卡
guided = unguided = 0
unguided_sample = []
ext_out = {}
for rel, c in cards.items():
    prev = None
    targets = set()
    for line in c["ext_lines"]:
        s = line.strip()
        if not s:
            continue
        ls = [resolve(t) for t in links_in(s)]
        card_ls = [r for r in ls if r in cards]
        if card_ls:
            targets.update(card_ls)
            text_beside = LINK_RE.sub("", s).strip(" ：:-—–→⇨")
            if text_beside or (prev is not None and prev != "---" and "[[" not in prev):
                guided += 1
            else:
                unguided += 1
                if len(unguided_sample) < 10:
                    unguided_sample.append(c["fn"])
        prev = s
    ext_out[rel] = targets
tot_ext = guided + unguided
R["E1"] = dict(name="延伸區連結有寫引路詞", value=guided, total=tot_ext, pct=pct(guided, tot_ext),
               light=light(pct(guided, tot_ext), 95, 80) if tot_ext else "不算", sample=unguided_sample)
long_rows = [r for r, t in ext_out.items() if len(t) >= 10]
R["E2"] = dict(name="延伸區連出去 10 條以上的卡", value=len(long_rows), pct=pct(len(long_rows), N),
               light=light(pct(len(long_rows), N), 5, 15, False),
               sample=[(cards[r]["fn"], len(ext_out[r])) for r in sorted(long_rows, key=lambda r: -len(ext_out[r]))[:10]])

# E3 正文裡寫了卡號、沒做成連結的參照（例如「跟魯曼對照（1a4a2）」）
# 對話寫在正文、用純文字卡號的，點不下去，D1、D3 都數不到，這裡另外數
plain = []
for rel, c in cards.items():
    body = LINK_RE.sub("", strip_code(c["text"].split("CREATED::")[0]))
    found = {m for m in re.findall(r"[（(]([0-9]+(?:[a-z]+[0-9]*)*)[）)]", body) if m in id2rel and m != c["id"]}
    for m in found:
        if id2rel[m] not in out_links[rel]:
            plain.append((c["fn"], m))
R["E3"] = dict(name="正文寫了卡號但沒做成連結", value=len(plain), per_card=round(len(plain) / N, 3) if N else 0,
               cards=len({a for a, _ in plain}),
               light=light(len(plain) / N if N else 0, 0.05, 0.2, False), sample=plain[:8])

# F 索引頁
kw_n = [len(k[2]) for k in keywords]
over4 = [k for k in keywords if len(k[2]) > 4]
R["F1"] = dict(name="關鍵字指超過 4 張入口卡", value=len(over4), total=len(keywords), pct=pct(len(over4), len(keywords)),
               one=pct(sum(1 for n in kw_n if n == 1), len(keywords)), max=max(kw_n) if kw_n else 0,
               light=light(pct(len(over4), len(keywords)), 5, 15, False) if keywords else "紅",
               sample=[(os.path.basename(k[0])[:-3], k[1][:30], len(k[2])) for k in sorted(over4, key=lambda k: -len(k[2]))[:8]])
close = []
for page, ls in atlas_card_links.items():
    ids = {cards[r]["id"]: r for r in ls if cards[r]["id"]}
    for i in ids:
        p = parent_id(i)
        if p and p in ids:
            close.append((os.path.basename(page)[:-3], p, i))
R["F2"] = dict(name="同一頁入口卡只差一段", value=len(close),
               light="綠" if not close else ("黃" if len(close) <= 3 else "紅"), sample=close[:10])
R["F3"] = dict(name="索引頁把幾成的卡列成入口", value=len(entries), pct=pct(len(entries), N),
               light=light(pct(len(entries), N), 20, 35, False),
               pages=[(os.path.basename(p)[:-3], len(ls)) for p, ls in sorted(atlas_card_links.items(), key=lambda x: -len(x[1]))],
               lists=[os.path.basename(p)[:-3] for p in list_pages])

# G1 卡片正文長度
def body_len(c):
    b = re.sub(r"\s", "", strip_code(c["body"]))
    return len(b)


lens = [body_len(c) for c in cards.values()]
long_cards = [c["fn"] for c in cards.values() if body_len(c) > 800]
R["G1"] = dict(name="卡片正文長度", median=statistics.median(lens) if lens else 0,
               value=len(long_cards), pct=pct(len(long_cards), N),
               light=light(pct(len(long_cards), N), 10, 30, False),
               sample=sorted(long_cards, key=lambda f: -body_len(cards[os.path.join(CARD_DIR, f)]))[:5])

# H1 被工作文件拿出來用
work_cited = defaultdict(set)
for rel in all_files:
    if not rel.endswith(".md") or not rel.split("/")[0][:3] in WORK_PREFIX:
        continue
    for t in links_in(read(os.path.join(ROOT, rel))):
        r = resolve(t)
        if r in cards:
            work_cited[rel].add(r)
cited = set().union(*work_cited.values()) if work_cited else set()
R["H1"] = dict(name="被工作文件連過的卡", value=len(cited), pct=pct(len(cited), N),
               light=("綠" if pct(len(cited), N) >= 5 else ("黃" if cited else "紅")),
               top=[(p, len(s)) for p, s in sorted(work_cited.items(), key=lambda x: -len(x[1]))[:6]])
# H2 回頭補的連結
dated = [c["created"] for c in cards.values() if c["created"]]
age_days = (NOW - min(dated)).days if dated else 0
back = [(a, b) for a, b in cross if cards[a]["created"] and cards[b]["created"]
        and (cards[b]["created"] - cards[a]["created"]).total_seconds() >= 86400]
if age_days < 14:
    h2_light = "描述"
else:
    h2_light = "綠" if pct(len(back), len(cross)) >= 10 else ("黃" if back else "紅")
R["H2"] = dict(name="舊卡回頭補的跨枝連結", value=len(back), pct=pct(len(back), len(cross)),
               age_days=age_days, light=h2_light)
# H3 生長曲線
days = Counter(d.date().isoformat() for d in dated)
top3 = sum(n for _, n in days.most_common(3))
R["H3"] = dict(name="生長曲線（描述）", days=len(days), top3_pct=pct(top3, len(dated)),
               first=min(dated).strftime("%Y-%m-%d") if dated else None,
               dump=pct(top3, len(dated)) >= 80, most=days.most_common(3))

# 魯曼複製進度（只量，不算分）
zk_card_names = {os.path.basename(r)[:-3] for r in zk_files}
zk_refs = zk_hit = 0
for rel in zk_atlas:
    for t in links_in(read(os.path.join(ROOT, rel))):
        if os.path.basename(t.strip()).startswith("ZK1 ") and "索引" not in t:
            zk_refs += 1
            if resolve(t):
                zk_hit += 1
zk_anywhere = [r for r in all_files if os.path.basename(r).startswith("ZK") and r.endswith(".md")
               and not r.startswith(ATLAS_DIR + "/")]
R["ZK"] = dict(name="魯曼複製進度", zk_atlas_pages=len(zk_atlas), refs=zk_refs, found=zk_hit,
               zk_files=len(zk_anywhere))

# ---------- I 組抽樣 ----------
samp = random.Random(SEED + "-sample")
I1 = samp.sample(cross, min(10, len(cross)))


def guide_for(a, b):
    lines = [l.strip() for l in cards[a]["ext_lines"] + cards[a]["body"].split("\n")]
    for i, l in enumerate(lines):
        if any(resolve(t) == b for t in links_in(l)):
            beside = LINK_RE.sub("", l).strip()
            if beside:
                return beside
            j = i - 1
            while j >= 0 and not lines[j]:
                j -= 1
            return lines[j] if j >= 0 and "[[" not in lines[j] and lines[j] != "---" else "（沒有引路詞）"
    return "（找不到）"


I1 = [(cards[a]["fn"], guide_for(a, b), cards[b]["fn"]) for a, b in I1]
big_page = max(atlas_card_links.items(), key=lambda x: len(x[1]))[0] if atlas_card_links else None
I5 = [cards[r]["fn"] for r in samp.sample(sorted(cards), min(5, N))]

# ---------- 輸出 ----------
def f1(x):
    return f"{x:.1f}%"


o = []
o.append(f"# 體檢數字：{VAULT}")
o.append("")
o.append(f"跑的時間：{NOW:%Y-%m-%d %H:%M}　卡片 {N} 張　索引頁 {len(atlas_pages)} 頁（清單 {len(list_pages)} 頁、地圖 {len(map_pages)} 頁不算）　亂數種子：{SEED}")
o.append("")
o.append("## 程式數的")
o.append("")
o.append("| 項目 | 數字 | 燈 |")
o.append("|---|---|---|")
o.append(f"| A1 斷掉的連結 | {R['A1']['value']} / {R['A1']['total']} 條（{f1(R['A1']['pct'])}） | {R['A1']['light']} |")
o.append(f"| A2 檔名有半形逗號 | {R['A2']['value']} 個 | {R['A2']['light']} |")
o.append(f"| A3 INBOX 留卡超過 7 天 | {R['A3']['value']} 張（INBOX 裡像卡的共 {R['A3']['all_cardlike']} 張） | {R['A3']['light']} |")
o.append(f"| A4 編號不合法或重複 | {R['A4']['value']} 張 | {R['A4']['light']} |")
o.append(f"| B1 從索引頁走得到 | {R['B1']['value']} / {N} 張（{f1(R['B1']['pct'])}），入口 {R['B1']['entries']} 張 | {R['B1']['light']} |")
o.append(f"| B2 孤島卡 | {R['B2']['value']} 張（{f1(R['B2']['pct'])}），其中被索引頁指到 {R['B2']['indexed']} 張 | {R['B2']['light']} |")
o.append(f"| C1 編號跟上游卡對不上 | {R['C1']['value']} / {R['C1']['total']} 張非根卡（{f1(R['C1']['pct'])}），母卡不存在 {R['C1']['no_parent']} 張 | {R['C1']['light']} |")
o.append(f"| C2 根卡比例（描述） | {R['C2']['value']} 張（{f1(R['C2']['pct'])}） | 描述 |")
o.append(f"| D1 跨枝連結密度 | 每張 {R['D1']['value']} 條（共 {R['D1']['count']} 條） | {R['D1']['light']} |")
o.append(f"| D2 遠距捷徑比例 | {R['D2']['value']} 條（跨枝連結的 {f1(R['D2']['pct'])}） | {R['D2']['light']} |")
o.append(f"| D3 入口打開一趟漫步（{WALK} 張以上） | {R['D3']['value']} / {R['D3']['total']} 個入口（{f1(R['D3']['pct'])}），中位數讀得到 {R['D3']['median']} 張，一進去就沒路 {R['D3']['dead']} 個 | {R['D3']['light']} |")
o.append(f"| E1 延伸區連結有引路詞 | {R['E1']['value']} / {R['E1']['total']} 條（{f1(R['E1']['pct'])}） | {R['E1']['light']} |")
o.append(f"| E2 延伸區連出去 10 條以上 | {R['E2']['value']} 張（{f1(R['E2']['pct'])}） | {R['E2']['light']} |")
o.append(f"| E3 正文寫了卡號但沒做成連結 | {R['E3']['value']} 個，出現在 {R['E3']['cards']} 張卡（每張 {R['E3']['per_card']} 個） | {R['E3']['light']} |")
o.append(f"| F1 關鍵字指超過 4 張 | {R['F1']['value']} / {R['F1']['total']} 個（{f1(R['F1']['pct'])}）；只指 1 張的 {f1(R['F1']['one'])}，最多 {R['F1']['max']} 張 | {R['F1']['light']} |")
o.append(f"| F2 同一頁入口卡只差一段 | {R['F2']['value']} 對 | {R['F2']['light']} |")
o.append(f"| F3 索引頁列成入口的卡 | {R['F3']['value']} 張（{f1(R['F3']['pct'])}） | {R['F3']['light']} |")
o.append(f"| G1 正文超過 800 字 | {R['G1']['value']} 張（{f1(R['G1']['pct'])}），中位數 {R['G1']['median']} 字 | {R['G1']['light']} |")
o.append(f"| H1 被工作文件連過的卡 | {R['H1']['value']} 張（{f1(R['H1']['pct'])}） | {R['H1']['light']} |")
o.append(f"| H2 舊卡回頭補的跨枝連結 | {R['H2']['value']} 條（跨枝連結的 {f1(R['H2']['pct'])}），盒子 {R['H2']['age_days']} 天大 | {R['H2']['light']} |")
o.append(f"| H3 生長曲線（描述） | {R['H3']['days']} 個不同的日子，最多的三天佔 {f1(R['H3']['top3_pct'])}{'，一次倒進來' if R['H3']['dump'] else ''} | 描述 |")
o.append("")
reds = [k for k in R if isinstance(R[k], dict) and R[k].get("light") == "紅"]
yellows = [k for k in R if isinstance(R[k], dict) and R[k].get("light") == "黃"]
o.append(f"程式這半的燈：紅 {len(reds)} 項（{'、'.join(reds) or '無'}），黃 {len(yellows)} 項（{'、'.join(yellows) or '無'}）")
o.append("")
o.append("## 細節")
o.append("")
if R["A1"]["sample"]:
    o.append("A1 斷連結（前 15 條）：")
    for s, t in R["A1"]["sample"]:
        o.append(f"- {os.path.basename(s)[:50]} → [[{t}]]")
    o.append("")
if R["A2"]["sample"]:
    o.append("A2 半形逗號：" + "；".join(R["A2"]["sample"]))
    o.append("")
if R["A3"]["sample"]:
    o.append("A3 INBOX 留卡：" + "；".join(os.path.basename(x) for x in R["A3"]["sample"]))
    o.append("")
o.append("B1 走不到的卡，照頂層數字分群：" + ("、".join(f"{t} 號 {n} 張" for t, n in R["B1"]["unreach_by_top"]) or "無"))
if R["B1"]["unreach_sample"]:
    o.append("走不到的卡（前 10 張）：" + "；".join(R["B1"]["unreach_sample"]))
o.append("")
if R["B2"]["sample"]:
    o.append("B2 孤島卡（前 10 張）：" + "；".join(R["B2"]["sample"]))
    o.append("")
if R["C1"]["sample"]:
    o.append("C1 對不上的（前 12 張）：")
    for fn, why in R["C1"]["sample"]:
        o.append(f"- {fn[:60]}：{why}")
    o.append("")
if R["D3"]["dead_sample"]:
    o.append("D3 一進去就沒路的入口卡（前 10 張）：" + "；".join(x[:45] for x in R["D3"]["dead_sample"]))
    o.append("")
o.append("D4 hub（被幾張卡連進來／來自幾個不同頂層數字）：")
for fn, n, k in R["D4"]["list"]:
    o.append(f"- {fn[:70]}：{n} 張／{k} 個頂層")
o.append("")
if R["E1"]["sample"]:
    o.append("E1 沒有引路詞的連結出現在（前 10 張）：" + "；".join(x[:40] for x in R["E1"]["sample"]))
    o.append("")
if R["E2"]["sample"]:
    o.append("E2 連出去最多的卡：" + "；".join(f"{fn[:40]}（{n} 條）" for fn, n in R["E2"]["sample"]))
    o.append("")
if R["E3"]["sample"]:
    o.append("E3 例子（卡 → 正文裡寫的卡號）：" + "；".join(f"{a[:30]} →（{b}）" for a, b in R["E3"]["sample"]))
    o.append("")
if R["F1"]["sample"]:
    o.append("F1 入口卡超過 4 張的關鍵字：" + "；".join(f"{p}／{k}（{n} 張）" for p, k, n in R["F1"]["sample"]))
    o.append("")
if R["F2"]["sample"]:
    o.append("F2 只差一段的入口卡：" + "；".join(f"{p}：{a} 跟 {b}" for p, a, b in R["F2"]["sample"]))
    o.append("")
o.append("F3 各索引頁的入口卡張數：" + "、".join(f"{p} {n}" for p, n in R["F3"]["pages"]))
if R["F3"]["lists"]:
    o.append("當成清單、不算索引頁的：" + "、".join(R["F3"]["lists"]))
if map_pages:
    o.append("有表格、當成地圖、不算索引頁的：" + "、".join(os.path.basename(p)[:-3] for p in map_pages))
o.append("")
if R["G1"]["sample"]:
    o.append("G1 最長的 5 張：" + "；".join(x[:40] for x in R["G1"]["sample"]))
    o.append("")
o.append("H1 引用最多卡的工作文件：" + ("；".join(f"{p}（{n} 張）" for p, n in R["H1"]["top"]) or "無"))
o.append("")
o.append("H3 卡最多的三天：" + "、".join(f"{d} {n} 張" for d, n in R["H3"]["most"]) + f"；最早一張 {R['H3']['first']}")
o.append("")
o.append("## 魯曼複製進度（只量，不算分）")
o.append("")
if R["ZK"]["zk_atlas_pages"] or R["ZK"]["zk_files"]:
    o.append(f"ZK 開頭的索引頁 {R['ZK']['zk_atlas_pages']} 頁，上面指向魯曼卡的參照 {R['ZK']['refs']} 條，其中 {R['ZK']['found']} 條找得到卡；庫裡 ZK 開頭的卡 {R['ZK']['zk_files']} 個檔")
    o.append("這些連結是魯曼自己建的，是研究對象。現在斷掉是因為複製還沒做完，不是連結做法的問題，照第一鐵律一條都不動，所以不算進上面的分數")
else:
    o.append("這個庫沒有 ZK 開頭的檔案")
o.append("")
o.append("## 眼睛要看的（抽樣名單，種子固定）")
o.append("")
o.append("I1 抽 10 條跨枝連結（來源卡 → 引路詞 → 目標卡）：")
for i, (a, g, b) in enumerate(I1, 1):
    o.append(f"{i}. {a}")
    o.append(f"   引路詞：{g}")
    o.append(f"   → {b}")
o.append("")
o.append(f"I2 卡片最多的索引頁：{os.path.basename(big_page)[:-3] if big_page else '無'}")
o.append("")
o.append("I3 讀 D4 的前 3 張 hub（見上）")
o.append("")
o.append("I4 試走一次：從這個庫的專案筆記或工作日誌挑一個真問題，照 walk-the-box 走，最多 12 張")
o.append("")
o.append("I5 抽 5 張卡：")
for x in I5:
    o.append(f"- {x}")
print("\n".join(o))

if JSON_OUT:
    def clean(v):
        if isinstance(v, dict):
            return {k: clean(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [clean(x) for x in v]
        return v
    json.dump(dict(vault=VAULT, run=NOW.strftime("%Y-%m-%d %H:%M"), cards=N, results=clean(R),
                   I1=I1, I2=big_page, I5=I5), open(JSON_OUT, "w"), ensure_ascii=False, indent=1)
