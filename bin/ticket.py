#!/usr/bin/env python3
"""工單工具：工單是 工單/ 底下一張一個 markdown 檔。

在 Agent 的筆記庫裡跑（例：cd artifex-1-agent），Windows 把 python3 換成 python：
  python3 ../bin/ticket.py new "<要做到的事>" [--專案 檔名] [--任務線 檔名] [--預估 小時] [--負責人 名字]
  python3 ../bin/ticket.py list [--全部]          列出單；預設不列完成跟取消的，最後印預估跟實際工時的偏誤
  python3 ../bin/ticket.py show <號>              印整張單
  python3 ../bin/ticket.py comment <號> '<內容>'   在工作日誌最上面加一筆「更新（名字）｜」，程式加時間
  python3 ../bin/ticket.py comment <號> --檔 <路徑>  內容很長、有 $ 或引號，先寫成檔再記
  python3 ../bin/ticket.py todo <號> "<一行>"       在待辦加一條
  python3 ../bin/ticket.py check <號> [第幾條]      把那條待辦打勾；不帶第幾條列出清單跟編號
  python3 ../bin/ticket.py set <號> 欄位=值 ...    改欄位：狀態、負責人、專案、任務線、預估時數、實際工時
  python3 ../bin/ticket.py deliver <號>            零脈絡驗收（跑 bin/verify.py），過了狀態改待收件
  python3 ../bin/ticket.py stuck <號> "<卡在哪>"    工作日誌記一筆「卡住（名字）｜」
  python3 ../bin/ticket.py coach <號> "<要教練看什麼>"  請營運長／教練 Agent 來陪（跑 bin/verify.py --coach）
  python3 ../bin/ticket.py github [<帳號/repo> [--建立]|off]  看、開、關 GitHub 同步（選配，見下面）
  python3 ../bin/ticket.py sync <號>               手動改過工單檔之後，把整張單同步到 GitHub

狀態只有：進行中、待收件（等老闆收件）、完成、暫停、取消。
改成待收件、完成之前，最近一次零脈絡驗收要是通過（負責人是老闆的單不用）。
改完成時實際工時沒填，程式自己算：開單到最近一次驗收通過的時鐘時間。
零脈絡驗收、教練的紀錄只有 bin/verify.py 寫，comment 不收那兩種開頭、也不收用 ### 開頭的行。
只用 Python 標準函式庫，Python 3.8 以上。

GitHub 同步（選配）：工單的正本永遠是 工單/ 裡的檔。老闆說要，而且這台電腦的 gh 已經登入他的 GitHub，
跑 github <帳號/repo> 開（repo 要是私人的；還沒建加 --建立，程式開一個私人 repo）。開了之後每張單是那個 repo 的一個
issue：內文跟工單檔一樣，工作日誌每記一筆就在 issue 留一則留言，完成、取消會關掉 issue。同步失敗不影響工單檔，
程式只印提醒，之後跑 sync <號> 補。
"""
import datetime
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TICKETS = REPO / "工單"
HOME = Path.cwd().resolve()  # 跑指令的那個 Agent 筆記庫
STATES = ("進行中", "待收件", "完成", "暫停", "取消")
FIELDS = ("狀態", "負責人", "專案", "任務線", "預估時數", "實際工時", "開單", "GitHub")
LOCKED = ("開單", "GitHub")  # set 改不了：開單時間、程式記的 issue 號
LOG_HEAD = "## 工作日誌"
TODO_HEAD = "## 待辦"
RESERVED = ("零脈絡驗收｜", "教練｜")
GH_CONF = TICKETS / ".github-repo"  # 一行「帳號/repo」，有這個檔才同步到 GitHub
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
FMT = "%Y-%m-%d %H:%M"
TEMPLATE = """# {號} {標題}

- 狀態：{狀態}
- 負責人：{負責人}
- 專案：{專案}
- 任務線：{任務線}
- 預估時數：{預估}
- 實際工時：
- 開單：{開單}

## 交件

現在給老闆看的那一樣東西。最終文件只能一個，佐證一行一個；寫筆記庫裡的相對路徑或網址
- 最終文件：
- 佐證：


## 要問老闆的

沒有要問的


## 進度與目前產出

還沒開始


## 待辦

- [ ]


## 老闆的原話

照他講的抄，不改寫


## 目的

他要這件事拿去做什麼、做成了他得到什麼，一兩句


## 收單標準

這張單做到怎樣可以關，一條一句，另一個 AI 只看最終文件跟佐證判得出有沒有做到；只有老闆看得出來的，那條後面加「（老闆自己看）」，至少一條不是

1.


## 老闆說好的那句



## 工作日誌

最新的在最上面。用 comment、stuck 寫，程式自己加時間；零脈絡驗收、教練的紀錄由 bin/verify.py 寫
"""

for _s in (sys.stdout, sys.stderr):  # Windows 的主控台預設不是 UTF-8
    try:
        _s.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


def die(msg):
    print("錯誤：" + msg, file=sys.stderr)
    sys.exit(1)


def now():
    return datetime.datetime.now().strftime(FMT)


def agent_name(home=None):
    """從筆記庫 CLAUDE.md 的「你是誰」讀名字：「- 名字：X」或「你是「X」」"""
    try:
        text = ((home or HOME) / "CLAUDE.md").read_text(encoding="utf-8")
    except OSError:
        return "Agent"
    m = re.search(r"^- 名字：(.+)$", text, re.M) or re.search(r"你是「([^」]+)」", text)
    name = m.group(1).strip() if m else ""
    return name if name and "還沒設定" not in name and "（" not in name[:1] else "Agent"


def all_tickets():
    """回 [(號, 路徑)]，照號碼排"""
    out = []
    if TICKETS.is_dir():
        for p in TICKETS.glob("*.md"):
            m = re.match(r"(\d+) ", p.name)
            if m:
                out.append((int(m.group(1)), p))
    return sorted(out)


def find(n):
    try:
        n = int(str(n).lstrip("#"))
    except ValueError:
        die(f"單號要是數字：{n}")
    for k, p in all_tickets():
        if k == n:
            return p
    die(f"找不到 {n} 號單（工單/ 底下沒有「{n} 」開頭的檔）")


def fields(text):
    """讀檔頭「- 欄位：值」，碰到第一個 ## 就停"""
    out = {}
    for line in text.splitlines():
        if line.startswith("## "):
            break
        m = re.match(r"- (\S+?)：(.*)$", line)
        if m and m.group(1) in FIELDS:
            out[m.group(1)] = m.group(2).strip()
    return out


def section(text, head):
    """回某個 ## 段落底下的行（到下一個 ## 為止）"""
    out, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.strip() == head
            continue
        if inside:
            out.append(line)
    return out


def verify_history(text):
    """工作日誌裡的驗收、教練紀錄，最新的在前面：[(結果, 時間)]，結果是 過、沒過、教練"""
    out = []
    for line in section(text, LOG_HEAD):
        m = re.match(r"### (\d{4}-\d\d-\d\d \d\d:\d\d) (.*)$", line)
        if not m:
            continue
        if m.group(2).startswith("零脈絡驗收｜"):
            out.append(("過" if m.group(2).rstrip().endswith("通過") else "沒過", m.group(1)))
        elif m.group(2).startswith("教練｜"):
            out.append(("教練", m.group(1)))
    return out


def title_of(p):
    first = p.read_text(encoding="utf-8").splitlines()[0]
    return re.sub(r"^#\s*\d+\s*", "", first).strip()


def hours(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def link(v):
    v = re.sub(r"\.md$", "", v.strip().strip("[]"))
    return f"[[{v}]]" if v else ""


def add_log(p, head, body):
    """在 ## 工作日誌 底下、第一筆紀錄前面插一筆（最新在最上面）"""
    lines = p.read_text(encoding="utf-8").splitlines()
    try:
        i = lines.index(LOG_HEAD)
    except ValueError:
        lines += ["", LOG_HEAD, ""]
        i = len(lines) - 2
    j = i + 1
    while j < len(lines) and not lines[j].startswith("### "):
        j += 1
    entry = [f"### {now()} {head}", *body.strip().splitlines(), ""]
    lines[j:j] = entry
    p.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")


def set_fields(p, new):
    text = p.read_text(encoding="utf-8")
    for k, v in new.items():
        pat = re.compile(rf"^- {k}：.*$", re.M)
        if pat.search(text):
            text = pat.sub(lambda _m: f"- {k}：{v}", text, count=1)
        elif re.search(r"^- 開單：.*$", text, re.M):
            text = re.sub(r"^(- 開單：.*)$", lambda m: f"{m.group(1)}\n- {k}：{v}", text, count=1, flags=re.M)
        else:
            text = text.replace("\n\n", f"\n\n- {k}：{v}\n", 1)
    p.write_text(text, encoding="utf-8")


def read_body(rest, usage):
    if rest[:1] == ["--檔"]:
        if len(rest) < 2:
            die("--檔 後面要接路徑")
        try:
            return Path(rest[1]).read_text(encoding="utf-8")
        except OSError as e:
            die(f"讀不到 {rest[1]}：{e.__class__.__name__}")
    if rest:
        return rest[0]
    die(usage)


def check_body(body):
    if not body.strip():
        die("內容是空的")
    if body.strip().startswith(RESERVED):
        die("零脈絡驗收、教練的紀錄只有 bin/verify.py 寫；要記教練的建議，開頭寫「教練建議：」")
    if any(l.startswith("### ") for l in body.splitlines()):
        die("內容裡不能有 ### 開頭的行（那是一筆紀錄的開頭），改成 ▋ 或 - ")


def cmd_new(args):
    if not args or args[0].startswith("--"):
        die('要給要做到的事：new "<要做到的事>"')
    what, opts = args[0], {}
    rest = args[1:]
    while rest:
        k = rest.pop(0)
        if not k.startswith("--") or not rest:
            die(f"看不懂的參數：{k}")
        opts[k[2:]] = rest.pop(0)
    bad = set(opts) - {"專案", "任務線", "預估", "負責人"}
    if bad:
        die("不認得的選項：" + "、".join(sorted(bad)))
    if opts.get("預估") and hours(opts["預估"]) is None:
        die("--預估 要是小時數，例如 3 或 1.5")
    owner = opts.get("負責人") or agent_name()
    title = what if what.startswith(owner + "：") else f"{owner}：{what}"
    TICKETS.mkdir(exist_ok=True)
    n = (all_tickets()[-1][0] + 1) if all_tickets() else 1
    safe = re.sub(r'[\\/:*?"<>|\n]', "－", title).strip()[:60]
    p = TICKETS / f"{n} {safe}.md"
    text = TEMPLATE
    for k, v in {"號": str(n), "標題": title, "狀態": "進行中", "負責人": owner,
                 "專案": link(opts.get("專案", "")), "任務線": link(opts.get("任務線", "")),
                 "預估": opts.get("預估", ""), "開單": now()}.items():
        text = text.replace("{" + k + "}", v)
    p.write_text(text, encoding="utf-8")
    print(f"開好了：{n} 號，{os.path.relpath(p, HOME)}")
    print("接著把老闆的原話、目的、收單標準、他說好的那句、待辦填進這個檔")
    if gh_repo():
        print(f"GitHub 同步開著：填好之後跑 sync {n}，issue 才會是填好的版本")
        sync(p)


def cmd_list(args):
    show_all = "--全部" in args
    rows, est, act = [], 0.0, 0.0
    for n, p in all_tickets():
        f = fields(p.read_text(encoding="utf-8"))
        st = f.get("狀態", "")
        if st == "完成" and hours(f.get("預估時數")) and hours(f.get("實際工時")):
            est += hours(f["預估時數"])
            act += hours(f["實際工時"])
        if not show_all and st in ("完成", "取消"):
            continue
        rows.append(f"{n:>4}  {st or '？':<4}  {f.get('負責人', ''):<8}  "
                    f"預估 {f.get('預估時數') or '-':>4}  實際 {f.get('實際工時') or '-':>4}  {title_of(p)}")
    if rows:
        print("  號  狀態  負責人    時數")
        print("\n".join(rows))
    else:
        print("（沒有）" if not show_all else "（還沒有任何單）")
    if est:
        print(f"\n完成的單：預估合計 {est:g} 小時，實際 {act:g} 小時，實際是預估的 {act / est:.0%}")


def cmd_show(args):
    if len(args) != 1:
        die("用法：show <號>")
    p = find(args[0])
    print(f"（{os.path.relpath(p, HOME)}）")
    print(p.read_text(encoding="utf-8"))


def cmd_comment(args, head="更新"):
    if len(args) < 2:
        die(f"用法：{'comment' if head == '更新' else 'stuck'} <號> '<內容>' 或 <號> --檔 <路徑>")
    p, rest = find(args[0]), args[1:]
    by = agent_name()
    if "--由" in rest:
        i = rest.index("--由")
        if i + 1 >= len(rest):
            die("--由 後面要接名字")
        by = rest[i + 1]
        del rest[i:i + 2]
    body = read_body(rest, "沒有內容")
    check_body(body)
    add_log(p, f"{head}（{by}）｜", body)
    print(f"記好了：{p.name}")
    sync(p, comment=True)


def cmd_todo(args):
    if len(args) != 2 or not args[1].strip():
        die('用法：todo <號> "<一行>"')
    p, item = find(args[0]), " ".join(args[1].split())
    lines = p.read_text(encoding="utf-8").splitlines()
    try:
        i = lines.index(TODO_HEAD)
    except ValueError:
        die("這張單沒有「## 待辦」段")
    j = i + 1
    while j < len(lines) and not lines[j].startswith("## "):
        j += 1
    k = j
    while k > i + 1 and not lines[k - 1].strip():
        k -= 1
    if k > i + 1 and lines[k - 1].strip() == "- [ ]":  # 模板留的空格子
        lines[k - 1] = f"- [ ] {item}"
    else:
        lines.insert(k, f"- [ ] {item}")
    p.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    print(f"加好了：- [ ] {item}")
    sync(p)


def cmd_check(args):
    if not args:
        die("用法：check <號> [第幾條]")
    p = find(args[0])
    lines = p.read_text(encoding="utf-8").splitlines()
    try:
        i = lines.index(TODO_HEAD)
    except ValueError:
        die("這張單沒有「## 待辦」段")
    idx = []
    j = i + 1
    while j < len(lines) and not lines[j].startswith("## "):
        if re.match(r"^- \[[ xX]\] \S", lines[j]):
            idx.append(j)
        j += 1
    if len(args) == 1:
        for n, j in enumerate(idx, 1):
            print(f"  {n}. {lines[j][2:]}")
        if not idx:
            print("（沒有待辦）")
        return
    try:
        n = int(args[1])
        j = idx[n - 1]
    except (ValueError, IndexError):
        die(f"沒有第 {args[1]} 條（共 {len(idx)} 條）")
    lines[j] = re.sub(r"^- \[ \]", "- [x]", lines[j])
    p.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    print(f"打勾了：{lines[j]}")
    sync(p)


def cmd_set(args):
    if len(args) < 2:
        die("用法：set <號> 欄位=值 ...")
    p = find(args[0])
    text = p.read_text(encoding="utf-8")
    alias = {"預估": "預估時數", "實際": "實際工時"}
    new = {}
    for kv in args[1:]:
        if "=" not in kv:
            die(f"要寫成 欄位=值：{kv}")
        k, v = kv.split("=", 1)
        k = alias.get(k, k)
        if k not in FIELDS or k in LOCKED:
            die(f"不能改的欄位：{k}（可以改：{'、'.join(f for f in FIELDS if f not in LOCKED)}）")
        if k == "狀態" and v not in STATES:
            die(f"狀態只能是：{'、'.join(STATES)}")
        if k in ("預估時數", "實際工時") and v and hours(v) is None:
            die(f"{k} 要是小時數")
        if k in ("專案", "任務線"):
            v = link(v)
        new[k] = v
    f = fields(text)
    owner = new.get("負責人", f.get("負責人", ""))
    if new.get("狀態") in ("待收件", "完成") and owner != "老闆":
        h = verify_history(text)
        last = next((x for x in h if x[0] != "教練"), None)
        if not last or last[0] != "過":
            die(f"最近一次零脈絡驗收沒有通過，不能改成{new['狀態']}：先跑 python3 ../bin/ticket.py deliver {args[0]}")
        if new["狀態"] == "完成" and not new.get("實際工時") and not hours(f.get("實際工時")):
            try:
                t0 = datetime.datetime.strptime(f.get("開單", ""), FMT)
                t1 = datetime.datetime.strptime(last[1], FMT)
                new["實際工時"] = f"{max((t1 - t0).total_seconds() / 3600, 0.1):.1f}"
            except ValueError:
                pass
    set_fields(p, new)
    print(f"改好了：{p.name}（{'，'.join(f'{k}={v}' for k, v in new.items())}）")
    sync(p)


def run_verify(p, extra):
    """deliver、coach 交給同資料夾的 verify.py，在同一個筆記庫裡跑；跑完把新的紀錄同步到 GitHub"""
    before = latest_entry(p)
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "verify.py"), *extra], cwd=str(HOME))
    sys.stdout.flush()
    sync(p, comment=latest_entry(p) != before)
    sys.exit(r.returncode)


def cmd_deliver(args):
    if len(args) != 1:
        die("用法：deliver <號>")
    run_verify(find(args[0]), [args[0]])


def cmd_coach(args):
    if len(args) != 2 or not args[1].strip():
        die('用法：coach <號> "<要教練看什麼>"')
    run_verify(find(args[0]), ["--coach", args[0], args[1]])


# ---------- GitHub 同步（選配） ----------

def gh(*args, stdin=None):
    try:
        r = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=60)
    except FileNotFoundError:
        return 127, "找不到 gh 指令（GitHub 官方的指令列工具）"
    except subprocess.TimeoutExpired:
        return 124, "gh 超過 60 秒沒回"
    return r.returncode, (r.stdout + r.stderr).strip()


def gh_repo():
    try:
        v = GH_CONF.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return v if REPO_RE.fullmatch(v) else ""


def latest_entry(p):
    """工作日誌最上面那一筆（### 那行到下一個 ### 之前）"""
    out, inside = [], False
    for line in section(p.read_text(encoding="utf-8"), LOG_HEAD):
        if line.startswith("### "):
            if inside:
                break
            inside = True
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def gh_warn(p, msg):
    print(f"（GitHub 同步沒成功：{msg[-300:]}。工單檔已經寫好，之後跑 sync {p.name.split(' ')[0]} 補）", file=sys.stderr)


def sync(p, comment=False, must=False):
    """把整張單寫成 GitHub issue 的內文；comment=True 時把工作日誌最新一筆也留成 issue 留言"""
    repo = gh_repo()
    if not repo:
        if must:
            die("GitHub 同步沒開：老闆要的話，先跑 github <帳號/repo>")
        return
    text = p.read_text(encoding="utf-8")
    title = text.splitlines()[0].lstrip("#").strip()
    n = fields(text).get("GitHub", "")
    m = re.match(r"#(\d+)", n)
    if not m:
        rc, out = gh("issue", "create", "-R", repo, "-t", title, "-F", "-", stdin=text)
        hit = re.search(r"https://\S+/issues/(\d+)", out)
        if rc or not hit:
            return gh_warn(p, out)
        set_fields(p, {"GitHub": f"#{hit.group(1)} {hit.group(0)}"})
        text = p.read_text(encoding="utf-8")
        num = hit.group(1)
    else:
        num = m.group(1)
    body = text if len(text) < 60000 else text[:60000] + "\n\n（太長截斷，完整的在 工單/ 資料夾）"
    rc, out = gh("issue", "edit", num, "-R", repo, "-t", title, "-F", "-", stdin=body)
    if rc:
        return gh_warn(p, out)
    if comment:
        entry = latest_entry(p)
        if entry:
            rc, out = gh("issue", "comment", num, "-R", repo, "-F", "-", stdin=entry.lstrip("#").strip())
            if rc:
                return gh_warn(p, out)
    st = fields(text).get("狀態", "")
    rc, state = gh("issue", "view", num, "-R", repo, "--json", "state", "-q", ".state")
    if rc:
        return gh_warn(p, state)
    if st in ("完成", "取消") and state.strip() == "OPEN":
        reason = ["-r", "not planned"] if st == "取消" else []
        rc, out = gh("issue", "close", num, "-R", repo, *reason)
    elif st not in ("完成", "取消") and state.strip() == "CLOSED":
        rc, out = gh("issue", "reopen", num, "-R", repo)
    if rc:
        return gh_warn(p, out)
    if must:
        print(f"同步好了：{repo} 的 #{num}")


def cmd_sync(args):
    if len(args) != 1:
        die("用法：sync <號>")
    sync(find(args[0]), must=True)


def cmd_github(args):
    if not args:
        r = gh_repo()
        print(f"GitHub 同步：開著，每張單同步到 {r}" if r else "GitHub 同步：沒開（工單只寫在 工單/ 資料夾）")
        return
    if args[0] == "off":
        if GH_CONF.exists():
            GH_CONF.unlink()
        print("關掉了：之後工單只寫在 工單/，GitHub 上已經開的 issue 留著不動")
        return
    repo, create = args[0], "--建立" in args[1:]
    if not REPO_RE.fullmatch(repo):
        die("寫成 帳號/repo名字，例：myname/my-tasks")
    rc, out = gh("auth", "status")
    if rc:
        die(f"這台電腦的 gh 還沒登入 GitHub（{out[-200:]}）。請老闆自己在終端機跑 gh auth login 登入，登好再跑一次")
    rc, vis = gh("repo", "view", repo, "--json", "visibility", "-q", ".visibility")
    if rc and create:
        rc, out = gh("repo", "create", repo, "--private", "--description", "工單（ticket.py 同步）")
        if rc:
            die(f"開 repo 沒成功：{out[-300:]}")
        print(f"開了一個私人 repo：{repo}")
        rc, vis = gh("repo", "view", repo, "--json", "visibility", "-q", ".visibility")
    if rc:
        die(f"看不到 {repo}（{vis[-200:]}）。還沒有這個 repo 的話，加 --建立 開一個私人的")
    if vis.strip().upper() != "PRIVATE":
        die(f"{repo} 不是私人 repo，工單內容所有人都看得到。換一個私人 repo")
    TICKETS.mkdir(exist_ok=True)
    GH_CONF.write_text(repo + "\n", encoding="utf-8")
    print(f"開好了：之後每張單同步成 {repo} 的一個 issue。已經有的單，一張一張跑 sync <號> 補上")


def main(argv):
    cmds = {"new": cmd_new, "list": cmd_list, "show": cmd_show, "comment": cmd_comment, "log": cmd_comment,
            "todo": cmd_todo, "check": cmd_check, "set": cmd_set, "deliver": cmd_deliver,
            "stuck": lambda a: cmd_comment(a, "卡住"), "coach": cmd_coach, "sync": cmd_sync, "github": cmd_github}
    if not argv or argv[0] not in cmds:
        print(__doc__)
        sys.exit(0 if argv and argv[0] in ("-h", "--help", "help") else 1)
    if argv[0] not in ("list", "show", "github") and not (HOME / "CLAUDE.md").is_file():
        die(f"要在 Agent 的筆記庫裡跑（那裡有 CLAUDE.md），現在在 {HOME}")
    cmds[argv[0]](argv[1:])


if __name__ == "__main__":
    main(sys.argv[1:])
