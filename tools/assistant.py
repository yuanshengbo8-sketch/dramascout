"""剧探更新助手：双击「更新助手.bat」就会运行这个文件。

它做四件事：
  1. 用你电脑上已登录抖音的 Ego 浏览器，把库里每部剧的作者主页和合集页读一遍（只读，不点赞不关注不下载）。
  2. 发现新的一集就自动加进去；点赞、播放量、粉丝数刷新成今天的；
     超过 60 天没更新的标成「久未更新」（「已完结」只有作者明说才算，助手不会自己标）。
  3. 作者新开的合集（可能是续集或新剧）和搜索到的新剧，只列在报告里，等你决定收不收。
  4. 改动前先备份，改完检查数据，然后发布到 GitHub（网站会自动更新，所有人刷新就能看到），最后打开一份报告给你看。

抖音弹出验证时助手会停下。你到 Ego 浏览器里手动通过，再双击一次，会从停下的地方接着读。

可选参数（平时用不到）：
    --only id1,id2     只检查这几部
    --no-find-new      不搜索新剧
    --no-browser       不开浏览器，只用今天已经读到的内容重新比对
    --dry-run          只出报告，不改数据
    --no-open          不自动打开报告
    --no-publish       只改你电脑上的这份，不发布到 GitHub
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

ROOT = build.ROOT
TZ = dt.timezone(dt.timedelta(hours=8))
STALE_DAYS = 60
HOT_LIKES = 100_000  # 搜索到的新剧，点赞过 10 万才提醒
EXTRA_RE = re.compile(r"合集|纯享|完整版|精剪|连看|花絮|预告|番外|特别篇|电影版|彩蛋|片花|幕后|Q&A|\d+\s*分钟", re.I)
CN_NUM = {c: i for i, c in enumerate("零一二三四五六七八九")}


def num(text: str) -> int | None:
    """'3775.2万' -> 37752000；认不出来就是 None。"""
    m = re.fullmatch(r"\s*([\d.]+)\s*([万亿]?)\s*", text or "")
    if not m:
        return None
    try:
        return round(float(m.group(1)) * {"": 1, "万": 1e4, "亿": 1e8}[m.group(2)])
    except ValueError:
        return None


def show(n: int | None) -> str:
    if n is None:
        return "—"
    if n >= 1e8:
        return f"{n / 1e8:.1f}亿"
    if n >= 1e4:
        return f"{n / 1e4:.1f}万"
    return str(n)


def vid(url: str) -> str:
    m = re.search(r"/video/(\d+)", url or "")
    return m.group(1) if m else ""


def col_id(url: str) -> str:
    m = re.search(r"/collection/(\d+)", url or "")
    return m.group(1) if m else ""


def vid_date(video_id: str) -> str:
    """抖音视频编号的前 32 位就是发布时间。"""
    return dt.datetime.fromtimestamp(int(video_id) >> 32, TZ).date().isoformat()


def cn_to_int(s: str) -> int | None:
    if s.isdigit():
        return int(s)
    if not s or any(c not in "零一二三四五六七八九十百" for c in s):
        return None
    total, cur = 0, 0
    for c in s:
        if c == "百":
            total += (cur or 1) * 100
            cur = 0
        elif c == "十":
            total += (cur or 1) * 10
            cur = 0
        else:
            cur = CN_NUM[c]
    return total + cur


def author_ep(text: str) -> int | None:
    """作者自己写的集数：第八集 / 第 12 集 / EP03。写了「第二季」的不算（季内重新编号）。"""
    if re.search(r"第[二三四五六七八九十\d]+季|S\d", text):
        return None
    m = (re.search(r"第\s*([\d零一二三四五六七八九十百]+)\s*集", text) or re.search(r"\bEP\s*\.?\s*(\d+)", text, re.I)
         or re.search(r"(?<![\d\-—~至到])([零一二三四五六七八九十百]+)集", text))
    return cn_to_int(m.group(1)) if m else None


def clean_title(text: str, drama: dict, ep: int) -> str:
    t = re.split(r"#|@", text)[0]
    for name in filter(None, [drama["title"], drama.get("aka")]):
        t = re.sub(r"[《「]?" + re.escape(name) + r"[》」]?", " ", t, flags=re.I)
    t = re.sub(r"(全片|全集|本视频|本作品|本片)[^|｜。，,]*?(制作|生成)", " ", t)
    t = re.sub(r"第\s*[\d零一二三四五六七八九十百]+\s*集|\bEP\s*\.?\s*\d+|^\s*[零一二三四五六七八九十百]+集", " ", t, flags=re.I)
    parts = [p.strip(" |｜:：—-·「」《》[]【】()（）　") for p in re.split(r"[|｜]", t)]
    t = next((p for p in parts if p), "")
    t = re.sub(r"\s+", " ", t)[:40].strip()
    return t or f"第 {ep} 集"


def parse_work(text: str) -> tuple[int | None, str]:
    """主页作品卡片：'置顶 5.3万 《煎饼公主》第八集…' -> (53000, 描述)。"""
    m = re.match(r"^(?:置顶\s+)?([\d.]+[万亿]?)\s+(.*)$", text)
    return (num(m.group(1)), m.group(2)) if m else (None, text)


def mentions(text: str, drama: dict) -> bool:
    flat = re.sub(r"[\s·:：,，.。!！?？\-—_/|｜《》「」]", "", text).lower()
    for name in filter(None, [drama["title"], drama.get("aka")]):
        key = re.sub(r"[\s·:：,，.。!！?？\-—_/|｜《》「」]", "", name).lower()
        if len(key) >= 2 and key in flat:
            return True
    return False


def run_browser(work: Path, jobs: dict) -> str:
    exe = shutil.which("ego-browser")
    if not exe:
        return "没有找到 Ego 浏览器的命令（ego-browser）。请先装好 Ego lite 并登录抖音，再运行一次。"
    for sub in ("out", "prof", "search"):
        (work / sub).mkdir(parents=True, exist_ok=True)
    (work / "BLOCKED.txt").unlink(missing_ok=True)
    (work / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")
    script = (Path(__file__).with_name("assistant_read.mjs")).read_text(encoding="utf-8").replace("__WORK__", work.as_posix())
    run_file = work / "run.mjs"
    run_file.write_text(script, encoding="utf-8")
    print("正在用 Ego 浏览器读抖音页面，50 部剧大约要 20 分钟。这期间可以去做别的事，不要关 Ego 浏览器。\n")
    with run_file.open("rb") as stdin:
        proc = subprocess.Popen([exe, "nodejs"], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        tail = []
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if line and not line.startswith(("BLOCKED", "DONE")):
                print("  " + line)
            tail.append(line)
        proc.wait()
    if (work / "BLOCKED.txt").exists():
        return "BLOCKED"
    if proc.returncode != 0 and "DONE" not in tail[-3:]:
        return "浏览器那边中途出错了，下面的报告只包含已经读到的部分。再双击一次会接着读。"
    return ""


def apply_one(d: dict, out: dict, today: str, notes: dict) -> None:
    """把一部剧读到的内容并进数据。notes 收集要写进报告的话。"""
    prof = out.get("profile") or {}
    eps_seen = out.get("eps") or []
    works = [(vid(w["href"]), *parse_work(w["text"])) for w in prof.get("works", []) if vid(w["href"])]
    known_eps = {vid(e.get("url", "")): e for e in d.get("episodes", []) if vid(e.get("url", ""))}
    known = set(known_eps) | {vid(x.get("url", "")) for x in d.get("extras", [])}
    known.discard("")
    latest_known = max((vid_date(k) for k in known), default=d.get("premiere") or "0000-00-00")

    # 1. 刷新热度
    likes_now: dict[str, int] = {}
    for e in eps_seen:
        n = num(e.get("extra", ""))
        if n is not None:
            likes_now[vid(e["href"])] = n
    for wid, wl, _ in works:
        if wl is not None:
            likes_now.setdefault(wid, wl)
    for k, e in known_eps.items():
        if k in likes_now:
            e["likes"] = likes_now[k]
    heat = d.setdefault("heat", {})
    read_any = False
    m = re.search(r"粉丝\s*\|\s*([\d.]+[万亿]?)", prof.get("head", ""))
    if m and num(m.group(1)) is not None:
        heat["followers"] = num(m.group(1))
        read_any = True
    mine = col_id(d.get("url", ""))
    for c in prof.get("cols", []):
        if mine and col_id(c["href"]) == mine:
            pm = re.search(r"([\d.]+[万亿]?)\s*播放", c["text"])
            if pm and num(pm.group(1)) is not None:
                old = heat.get("plays")
                heat["plays"] = num(pm.group(1))
                read_any = True
                if old and heat["plays"] != old:
                    notes["heat"].append(f"《{d['title']}》合集播放 {show(old)} → {show(heat['plays'])}")

    # 2. 找新的一集
    fresh: dict[str, str] = {}  # 视频编号 -> 描述
    for e in eps_seen:
        fresh.setdefault(vid(e["href"]), e.get("title", ""))
    for wid, _, text in works:
        if wid not in fresh and mentions(text, d):
            fresh[wid] = text
    older = []
    added = []
    for k in sorted(set(fresh) - known, key=int):
        text, date = fresh[k], vid_date(k)
        url = f"https://www.douyin.com/video/{k}"
        if date <= latest_known:
            older.append((date, text[:50], url))
            continue
        if EXTRA_RE.search(text):
            title = clean_title(text, d, 0)
            d.setdefault("extras", []).append({"title": title if title != "第 0 集" else "番外", "url": url})
            notes["extras"].append(f"《{d['title']}》多了一条连看版/番外：{text[:40]}")
            continue
        top = max((e["ep"] for e in d.get("episodes", [])), default=0)
        want = author_ep(text)
        ep = want if want and want > top else top + 1
        item = {"ep": ep, "title": clean_title(text, d, ep), "url": url, "date": date}
        if k in likes_now:
            item["likes"] = likes_now[k]
        d.setdefault("episodes", []).append(item)
        added.append(item)
    if older:
        notes["older"].append((d["title"], older))
    if added:
        d["episodes"].sort(key=lambda e: e["ep"])
        last = max(added, key=lambda e: e["ep"])
        d.setdefault("log", []).append({"date": last["date"], "ep": last["ep"], "note": "", "source": last["url"]})
        d["log"].sort(key=lambda e: (e["date"], e.get("ep") or 0))
        line = f"《{d['title']}》新增 " + "、".join(f"第 {e['ep']} 集「{e['title']}」（{e['date']}）" for e in added)
        if d["status"] in ("已完结", "久未更新"):
            line += f"。原来标的是「{d['status']}」，已改回「连载中」，详情页里「更新节奏」那句话请你看一眼要不要改"
            d["status"] = "连载中"
        notes["new_eps"].append(line)
    liked = [e["likes"] for e in d.get("episodes", []) if e.get("likes")]
    if liked:
        heat["topLikes"] = max(liked)
    if read_any or likes_now:
        heat["asOf"] = today

    # 3. 超过 60 天没更新的，标成「久未更新」（不碰「已完结」）
    dates = [e["date"] for e in d.get("episodes", []) if e.get("date")]
    if dates and d["status"] != "已完结":
        gap = (dt.date.fromisoformat(today) - dt.date.fromisoformat(max(dates))).days
        new = "久未更新" if gap > STALE_DAYS else "连载中"
        if new != d["status"]:
            notes["status"].append(f"《{d['title']}》{d['status']} → {new}（最后一集是 {max(dates)}，{gap} 天前）")
            d["status"] = new


def other_collections(db: dict, outs: dict, state: dict, notes: dict) -> None:
    """作者主页上、库里没有的合集：可能是续集，也可能是新剧。
    某个作者第一次被检查时，他已有的合集只记下来当底子；之后再多出来的才算「新开的」。"""
    in_lib = {col_id(d.get("url", "")) for d in db["dramas"]} - {""}
    seen_cols = state.setdefault("cols", {})
    seen_profiles = state.setdefault("profiles", {})
    today = dt.date.today().isoformat()
    done = set()
    for d in db["dramas"]:
        prof = (outs.get(d["id"]) or {}).get("profile")
        if not prof:
            continue
        key = d["account"]["url"].split("?")[0]
        baseline = seen_profiles.get(key, today) == today
        seen_profiles.setdefault(key, today)
        for c in prof.get("cols", []):
            cid = col_id(c["href"])
            if not cid or cid in in_lib or cid in done:
                continue
            done.add(cid)
            row = (d["account"]["name"], c["text"], f"https://www.douyin.com/collection/{cid}")
            (notes["cols_old"] if (cid in seen_cols or baseline) else notes["cols_new"]).append(row)
            seen_cols.setdefault(cid, {"first": today, "text": c["text"]})


def new_candidates(db: dict, work: Path, state: dict, notes: dict) -> None:
    names = set()
    for d in db["dramas"]:
        names.update(filter(None, [d["account"].get("name"), *d.get("creators", [])]))
    seen = state.setdefault("candidates", {})
    best: dict[str, tuple] = {}
    for f in sorted((work / "search").glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        for v in data.get("vids", []):
            m = re.match(r"^(?:合集\s+)?(?:\d+:\d+(?::\d+)?\s+)?([\d.]+[万亿]?)\s+(.*?)\s*@(\S+)\s+\S+$", v["text"])
            if not m or not vid(v["href"]):
                continue
            likes, text, author = num(m.group(1)), m.group(2), m.group(3)
            if likes is None or likes < HOT_LIKES or author in names:
                continue
            if any(mentions(text, d) for d in db["dramas"]):
                continue
            if author not in best or likes > best[author][0]:
                best[author] = (likes, text[:70], v["href"], data.get("q", ""))
    for author, (likes, text, href, q) in sorted(best.items(), key=lambda kv: -kv[1][0]):
        row = (author, show(likes), text, href)
        (notes["cand_old"] if author in seen else notes["cand_new"]).append(row)
        seen.setdefault(author, dt.date.today().isoformat())


def write_report(path: Path, today: str, notes: dict, summary: list[str]) -> None:
    e = html.escape

    def ul(items):
        return "<ul>" + "".join(f"<li>{e(x)}</li>" for x in items) + "</ul>" if items else "<p class=m>没有。</p>"

    def links(rows, fmt):
        return "<ul>" + "".join(fmt(r) for r in rows) + "</ul>" if rows else "<p class=m>没有。</p>"

    body = [f"<h1>剧探更新助手 · {e(today)}</h1>", "<div class=box>" + ul(summary) + "</div>"]
    if notes["blocked"]:
        body.append(f"<div class='box warn'><b>抖音弹出了验证，助手停下了。</b><br>请到 Ego 浏览器里手动通过验证，然后再双击一次「更新助手」，会从停下的地方接着读。<br><span class=m>停在：{e(notes['blocked'])}</span></div>")
    body += ["<h2>新出的集（已自动加进网站）</h2>", ul(notes["new_eps"]),
             "<h2>新的连看版、番外（已自动加进网站）</h2>", ul(notes["extras"]),
             "<h2>状态变化</h2>", ul(notes["status"]),
             "<h2>作者新开的合集（可能是续集或新剧，没有自动收）</h2>",
             links(notes["cols_new"], lambda r: f"<li><b>{e(r[0])}</b>：<a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1])}</a></li>"),
             "<h2>搜到的新剧（点赞过 10 万、库里没有，没有自动收）</h2>",
             links(notes["cand_new"], lambda r: f"<li><b>{e(r[0])}</b> · {e(r[1])} 赞：<a href='{e(r[3])}' target=_blank rel=noopener>{e(r[2])}</a></li>"),
             "<p class=m>想收哪几部，把剧名告诉 Claude，它会去核对集数、写简介再加进来。</p>",
             "<h2>播放量变化</h2>", ul(notes["heat"]),
             "<details><summary>其他（一般不用看）</summary>",
             "<h3>没读成的剧</h3>", ul(notes["errors"]),
             "<h3>合集或主页里有、但比库里最新一集还早的视频（没有自动加）</h3>",
             "".join(f"<p><b>{e(t)}</b></p>" + links(rows, lambda r: f"<li>{e(r[0])} <a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1]) or '（没有文字）'}</a></li>") for t, rows in notes["older"]) or "<p class=m>没有。</p>",
             "<h3>以前就出现过的其他合集</h3>",
             links(notes["cols_old"], lambda r: f"<li>{e(r[0])}：<a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1])}</a></li>"),
             "<h3>以前就搜到过的候选</h3>",
             links(notes["cand_old"], lambda r: f"<li>{e(r[0])} · {e(r[1])} 赞：<a href='{e(r[3])}' target=_blank rel=noopener>{e(r[2])}</a></li>"),
             "</details>"]
    css = ("body{font:16px/1.7 -apple-system,'PingFang SC','Microsoft YaHei',sans-serif;max-width:860px;margin:32px auto;padding:0 20px;color:#1d1d1f;background:#f5f5f7}"
           "h1{font-size:26px}h2{font-size:19px;margin-top:28px}h3{font-size:16px}.box{background:#fff;border-radius:14px;padding:6px 18px}"
           ".warn{background:#fff4e5;padding:14px 18px;margin-top:14px}.m{color:#6e6e73}a{color:#06c}li{margin:4px 0}details{margin-top:28px}"
           "@media(prefers-color-scheme:dark){body{background:#000;color:#f5f5f7}.box{background:#1c1c1e}.warn{background:#3a2a10}a{color:#2997ff}.m{color:#98989d}}")
    path.write_text(f"<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>剧探更新助手 {e(today)}</title><style>{css}</style>{''.join(body)}</html>", encoding="utf-8")


def publish(today: str) -> str:
    """把改动提交并推送到 GitHub。推上去之后 GitHub 会自动重新发布网站，所有人刷新就能看到。"""
    git = shutil.which("git")
    if not (ROOT / ".git").exists() or not git:
        return "这个文件夹还没有接到 GitHub，所以这次只更新了你电脑上的这份"

    def run(*a: str) -> subprocess.CompletedProcess:
        return subprocess.run([git, "-C", str(ROOT), *a], capture_output=True, text=True, encoding="utf-8", errors="replace")

    run("add", "-A")
    if run("diff", "--cached", "--quiet").returncode != 0:
        c = run("commit", "-m", f"更新助手：{today} 的数据更新")
        if c.returncode != 0:
            return "改动已经保存在你电脑上，但提交时出错了，没有发布：" + (c.stderr or c.stdout).strip()[-200:]
    ahead = run("rev-list", "--count", "@{u}..HEAD")
    if ahead.returncode == 0 and ahead.stdout.strip() == "0":
        return "数据和网上的一样，不需要发布"
    pushed = run("push")
    if pushed.returncode != 0:
        return "改动已经保存在你电脑上，但推送到 GitHub 没成功（多半是网络问题）。下次运行助手会一起推上去：" + pushed.stderr.strip()[-200:]
    return "已发布到 GitHub。大约一两分钟后，所有人打开网站都能看到新内容"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="剧探更新助手")
    p.add_argument("--only", default="")
    p.add_argument("--no-find-new", action="store_true")
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--no-publish", action="store_true")
    p.add_argument("--data", default=str(build.DATA), help=argparse.SUPPRESS)  # 测试用
    args = p.parse_args()

    data_path = Path(args.data)
    today = dt.datetime.now(TZ).date().isoformat()
    base = ROOT / "_update"
    work = base / today
    work.mkdir(parents=True, exist_ok=True)
    db = json.loads(data_path.read_text(encoding="utf-8"))
    only = {x for x in args.only.split(",") if x}
    targets = [d for d in db["dramas"] if (not only or d["id"] in only)]
    state_file = base / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}

    queries = []
    if not args.no_find_new and not only:
        all_q = json.loads(Path(__file__).with_name("assistant_queries.json").read_text(encoding="utf-8"))
        start = state.get("queryIndex", 0) % len(all_q)
        if state.get("queryDay") != today:  # 每天换 5 个词，轮着搜
            state["queryDay"], state["queryStart"] = today, start
            state["queryIndex"] = start + 5
        s = state.get("queryStart", start)
        queries = [all_q[(s + i) % len(all_q)] for i in range(min(5, len(all_q)))]

    notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old", "cand_new", "cand_old")}
    notes["blocked"] = ""
    jobs = {"dramas": [{"id": d["id"], "title": d["title"], "profile": d["account"]["url"].split("?")[0],
                        "col": d["url"] if col_id(d.get("url", "")) else ""} for d in targets if d["account"].get("url")],
            "queries": queries}
    problem = ""
    if not args.no_browser:
        problem = run_browser(work, jobs)
        if problem == "BLOCKED":
            notes["blocked"] = (work / "BLOCKED.txt").read_text(encoding="utf-8")
            problem = ""

    outs = {}
    for d in targets:
        f = work / "out" / f"{d['id']}.json"
        if not f.exists():
            continue
        out = json.loads(f.read_text(encoding="utf-8"))
        outs[d["id"]] = out
        if out.get("error"):
            notes["errors"].append(f"《{d['title']}》：{out['error']}")
            continue
        apply_one(d, out, today, notes)
    other_collections(db, outs, state, notes)
    if (work / "search").exists():
        new_candidates(db, work, state, notes)

    db["updated"] = max(db.get("updated", ""), today)
    errors = build.check(db)
    summary = [f"检查了 {len(outs)} / {len(targets)} 部剧",
               f"新增 {len(notes['new_eps'])} 部剧的新集，{len(notes['status'])} 部状态有变化",
               f"作者新开的合集 {len(notes['cols_new'])} 个，搜到的新剧候选 {len(notes['cand_new'])} 个（都等你决定）"]
    if problem:
        summary.append(problem)
    if errors:
        summary.append("数据检查没通过，这次没有保存任何改动：" + "；".join(errors[:5]))
    elif args.dry_run:
        summary.append("这次是试运行，没有改动网站数据")
    else:
        backup = base / "backup"
        backup.mkdir(exist_ok=True)
        stamp = dt.datetime.now(TZ).strftime("%Y%m%d-%H%M%S")
        shutil.copy(data_path, backup / f"dramas-{stamp}.json")
        data_path.write_text(json.dumps(db, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        state_file.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        summary.append(f"改动已保存。改之前的数据备份在 _update/backup/dramas-{stamp}.json")
        if data_path == build.DATA:
            subprocess.run([sys.executable, str(Path(__file__).with_name("build.py"))], check=False, stdout=subprocess.DEVNULL)
            summary.append("这次没有发布到 GitHub（用了 --no-publish）" if args.no_publish else publish(today))

    report = base / "report.html"
    write_report(report, today, notes, summary)
    print("\n" + "\n".join("· " + s for s in summary))
    for key, title in (("new_eps", "新出的集"), ("status", "状态变化")):
        if notes[key]:
            print(f"\n{title}：")
            print("\n".join("  " + x for x in notes[key]))
    if notes["blocked"]:
        print("\n★ 抖音弹出了验证，助手停下了。请到 Ego 浏览器里手动通过，然后再双击一次「更新助手」。")
    print(f"\n完整报告：{report}")
    if not args.no_open and hasattr(os, "startfile"):
        os.startfile(report)  # noqa: S606
    return 2 if notes["blocked"] else (1 if errors else 0)


if __name__ == "__main__":
    sys.exit(main())
