"""剧探更新助手：双击「更新助手.bat」就会运行这个文件。

网站上始终只放数据最好的 150 部（怎么排看 tools/library.py）。它做五件事：
  1. 用你电脑上已登录抖音的 Ego 浏览器搜新剧（只读，不点赞不关注不下载），再打开作者主页核对：
     缺集的、只有第一集火的、疑似二创或引流的，直接筛掉。
  2. 刷新排在最后的 30 部，另外轮着看 15 部别的剧和 5 部已下架的：补新的一集，更新点赞和播放量，
     超过 60 天没更新的标成「久未更新」（「已完结」只有作者明说才算，助手不会自己标）。
  3. 重新排名：已下架的剧数据涨回来了，就自动顶掉最后一名；被顶掉的移到 data/archive.json，资料保留。
  4. 数据比最后一名好的新剧写进报告里的「可以进来的新剧」。是不是真人、是不是二创要人看一眼，
     简介和封面也要有人写，所以新剧等你点头后再加；加进来时同样顶掉最后一名（library.py trim）。
  5. 改动前先备份，改完检查数据，然后发布到 GitHub（网站会自动更新），最后打开一份报告给你看。

抖音弹出验证时助手会停下。你到 Ego 浏览器里手动通过，再双击一次，会从停下的地方接着读。

可选参数（平时用不到）：
    --only id1,id2     只检查这几部
    --no-find-new      不搜索新剧
    --all              把库里的剧全部看一遍（很久，平时用不到）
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
import library  # noqa: E402

ROOT = build.ROOT
TZ = dt.timezone(dt.timedelta(hours=8))
STALE_DAYS = 60
HOT_LIKES = 100_000  # 搜索到的新剧，点赞过 10 万才提醒
TAIL, ROTATE, ARCHIVED = 30, 15, 5  # 每次刷新：最后 30 名 + 轮换 15 部 + 已下架 5 部
MAX_CANDS = 12  # 每次最多核对几部新剧
WEAK = 5_000  # 第 2 集起的普通一集、最近三集都要高于这个数
BAD_RE = re.compile(r"二创|同人|红果|番茄|知乎|萌宠|付费|全集免费|小说推文|真人短剧")
EXTRA_RE = re.compile(r"合集|纯享|完整版|精剪|连看|花絮|预告|番外|特别篇|电影版|彩蛋|片花|幕后|Q&A|\d+\s*分钟", re.I)
RANGE_RE = re.compile(r"(?:EP|P|第)\s*\d+\s*集?\s*[-—–~～至到]\s*(?:EP|第)?\s*\d+|\d+\s*[-—–~～至到]\s*\d+\s*集", re.I)  # 合并版：EP01-EP03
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
    text = re.sub(r"\bEPO(?=\d)", "EP0", text, flags=re.I)  # 有的作者把 0 打成字母 O
    m = (re.search(r"第\s*([\d零一二三四五六七八九十百]+)\s*集", text) or re.search(r"\bEP\s*\.?\s*(\d+)", text, re.I)
         or re.search(r"(?<![\d\-—~至到全共第零一二三四五六七八九十百])(\d{1,3}|[零一二三四五六七八九十百]+)集", text)
         or re.search(r"(?<![A-Za-z])P(\d{1,3})(?!\d)", text) or re.search(r"》\s*(\d{1,3})(?![\d年月分.])", text))
    return cn_to_int(m.group(1)) if m else None


def clean_title(text: str, drama: dict, ep: int) -> str:
    named = re.search(r"第\s*[\d零一二三四五六七八九十百]+\s*集\s*[:：]?\s*《([^》]{1,30})》", text)
    if named:
        return named.group(1).strip()
    text = re.sub(r"「本(?:作品|视频)[^」]*」", " ", text)
    text = re.sub(r"^\s*本(?:作品|视频|片)由\s*@?\w*?\s*(?:制作|生成|创作)", " ", text)
    t = re.split(r"#|@", text)[0]
    t = re.split(r"虚拟演绎|无不良引导|本(?:内容|片|作品|视频)(?:由|使用)|全片[由又]|出现PER", t)[0]
    for name in filter(None, [drama["title"], drama.get("aka")]):
        t = re.sub(r"《[^》]*" + re.escape(name) + r"[^》]*》|[《「]?" + re.escape(name) + r"[》」]?", " ", t, flags=re.I)
    t = re.sub(r"(全片|全集|本视频|本作品|本片)[^|｜。，,]*?(制作|生成)", " ", t)
    t = re.sub(r"第\s*[\d零一二三四五六七八九十百]+\s*集|\bEPO?\s*\.?\s*\d+(?:更新)?|(?<![A-Za-z])P\d{1,3}(?!\d)|^\s*\d{1,3}[\s:：]+|^\s*[零一二三四五六七八九十百]+集", " ", t, flags=re.I)
    t = re.sub(r"第\s*[一二三四五六七八九十\d]+\s*季", " ", t)
    t = re.sub(r"[|｜]\s*\d{1,3}(?!\d)", "|", t)
    parts = [p.strip(" ，,、|｜:：—-−·「」《》[]【】()（）　") for p in re.split(r"[|｜]", t)]
    t = next((p for p in parts if p), "")
    t = re.sub(r"\s+", " ", t)[:40].strip()
    t = t.rstrip("，,、。")
    return t if t and not re.fullmatch(r"(?:自制|原创)\w{0,8}", t) else f"第 {ep} 集"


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
    for sub in ("out", "prof", "search", "cand"):
        (work / sub).mkdir(parents=True, exist_ok=True)
    (work / "BLOCKED.txt").unlink(missing_ok=True)
    (work / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")
    script = (Path(__file__).with_name("assistant_read.mjs")).read_text(encoding="utf-8").replace("__WORK__", work.as_posix())
    run_file = work / "run.mjs"
    run_file.write_text(script, encoding="utf-8")
    print("正在用 Ego 浏览器读抖音页面，大约要半个小时。这期间可以去做别的事，不要关 Ego 浏览器。\n")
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
    in_col = {vid(e["href"]) for e in eps_seen}
    older = []
    added = []
    for k in sorted(set(fresh) - known, key=int):
        text, date = fresh[k], vid_date(k)
        url = f"https://www.douyin.com/video/{k}"
        if date <= latest_known:
            older.append((date, text[:50], url))
            continue
        if EXTRA_RE.search(text) or RANGE_RE.search(text):
            title = clean_title(text, d, 0)
            d.setdefault("extras", []).append({"title": title if title != "第 0 集" else "番外", "url": url})
            notes["extras"].append(f"《{d['title']}》多了一条连看版/番外：{text[:40]}")
            continue
        top = max((e["ep"] for e in d.get("episodes", [])), default=0)
        want = author_ep(text)
        if k not in in_col and (want <= top if want else in_col):
            older.append((date, "（可能是重发或番外）" + text[:50], url))  # 合集外的作品要写明集数，而且比库里的大
            continue
        if not mentions(text.split("#")[0], d) and not (k in in_col and want and want > top):  # 合集里常混进别的片子、请假通知
            older.append((date, "（没写剧名，不确定是不是正片）" + text[:50], url))
            continue
        if clean_title(text, d, 0) in {e.get("title") for e in d["episodes"]} - {"", "第 0 集"}:
            older.append((date, "（和已有的一集同名，多半是重发）" + text[:50], url))
            continue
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


def flat(text: str) -> str:
    return re.sub(r"[\W_]", "", text or "").lower()


def rejected_titles() -> set[str]:
    """以前看过、决定不收的剧（只存在维护者电脑上，没有这个文件就当没有）。"""
    f = ROOT / "_progress" / "parked.json"
    if not f.exists():
        return set()
    rows = json.loads(f.read_text(encoding="utf-8"))
    names = {flat(re.sub(r"（.*?）", "", r.get("title", ""))) for r in rows.values() if isinstance(r, dict)}
    return {n for n in names if len(n) >= 2}


def find_candidates(db: dict, archive: dict, work: Path, state: dict, today: str) -> list[dict]:
    """从搜索结果里挑出库里没有的、点赞过 10 万的，每个作者只留最火的一条。"""
    names = set()
    for d in db["dramas"] + archive["dramas"]:
        names.update(filter(None, [d["account"].get("name"), *d.get("creators", [])]))
    no = rejected_titles()
    seen = state.setdefault("checked", {})
    best: dict[str, dict] = {}
    for f in sorted((work / "search").glob("*.json")):
        for v in json.loads(f.read_text(encoding="utf-8")).get("vids", []):
            m = re.match(r"^(?:合集\s+)?(?:\d+:\d+(?::\d+)?\s+)?([\d.]+[万亿]?)\s+(.*?)\s*@(\S+)\s+\S+$", v["text"])
            if not m or not vid(v["href"]):
                continue
            likes, text, author = num(m.group(1)), m.group(2), m.group(3)
            if likes is None or likes < HOT_LIKES or author in names:
                continue
            if any(mentions(text, d) for d in db["dramas"] + archive["dramas"]):
                continue
            if any(n in flat(text) for n in no):
                continue
            last = seen.get(author)  # 看过没通过的，30 天后再看一次
            if last and last != today and (dt.date.fromisoformat(today) - dt.date.fromisoformat(last)).days < 30:
                continue
            if author not in best or likes > best[author]["likes"]:
                best[author] = {"id": vid(v["href"]), "video": v["href"], "text": text, "author": author, "likes": likes}
    return sorted(best.values(), key=lambda c: -c["likes"])[:MAX_CANDS]


def judge(c: dict, out: dict, bar: float, today: str) -> dict:
    """按收录规矩核对一部新剧。why 为空就是通过。"""
    prof = out.get("profile") or {}
    col = out.get("col") or {}
    quoted = re.search(r"《([^》]{1,30})》", c["text"])
    title = col.get("name") or (quoted.group(1) if quoted else "")
    r = {"title": title, "author": c["author"], "url": col.get("href") or c["video"], "profile": out.get("profileUrl", ""),
         "eps": 0, "score": 0, "why": ""}
    if not title:
        r["why"] = "没认出剧名，可能不是连续剧"
        return r
    likes_by_work = {}
    for w in prof.get("works", []):
        n, text = parse_work(w["text"])
        likes_by_work[vid(w["href"])] = (n, text)
    eps: dict[int, dict] = {}
    if out.get("eps"):
        for e in out["eps"]:
            n = num(e.get("extra", ""))
            if n is None:
                n = likes_by_work.get(vid(e["href"]), (None, ""))[0]
            if not EXTRA_RE.search(e["title"]):
                eps[e["n"]] = {"ep": e["n"], "likes": n, "date": vid_date(vid(e["href"]))}
        # 合集里夹着的花絮会占掉编号，按先后重新排；作者写明的集数另外查缺
        said = {author_ep(e["title"]) for e in out["eps"]} - {None}
        eps = {i: {**eps[k], "ep": i} for i, k in enumerate(sorted(eps), 1)}
    else:
        for k, (n, text) in likes_by_work.items():
            ep = author_ep(text)
            if ep and flat(title) in flat(text) and not EXTRA_RE.search(text):
                eps.setdefault(ep, {"ep": ep, "likes": n, "date": vid_date(k)})
        said = set(eps)
    rows = [eps[k] for k in sorted(eps)]
    d = {"episodes": rows, "heat": {"asOf": today}}
    r["eps"], r["score"] = len(rows), library.score(d)[0]
    missing = sorted(set(range(1, max(said) + 1)) - said) if said else []
    likes = library.settled_likes(d)
    bad = BAD_RE.search(" ".join([c["text"], title, prof.get("head", ""), *(e.get("title", "") for e in out.get("eps") or [])]))
    if len(rows) < 2:
        r["why"] = "还不到 2 集"
    elif bad:
        r["why"] = f"疑似二创或引流（写了「{bad.group(0)}」）"
    elif missing:
        r["why"] = "缺第 " + "、".join(map(str, missing[:6])) + " 集"
    elif any(e["likes"] is None for e in rows):
        r["why"] = "有几集没读到点赞"
    elif library.statistics.median(likes[1:]) < WEAK:
        r["why"] = "只有第一集火"
    elif library.statistics.median(likes[-3:]) <= WEAK:
        r["why"] = "最近几集不行了"
    elif r["score"] <= bar:
        r["why"] = f"普通一集 {show(round(r['score']))} 赞，没超过最后一名"
    return r


def write_report(path: Path, today: str, notes: dict, summary: list[str]) -> None:
    e = html.escape

    def ul(items):
        return "<ul>" + "".join(f"<li>{e(x)}</li>" for x in items) + "</ul>" if items else "<p class=m>没有。</p>"

    def links(rows, fmt):
        return "<ul>" + "".join(fmt(r) for r in rows) + "</ul>" if rows else "<p class=m>没有。</p>"

    body = [f"<h1>剧探更新助手 · {e(today)}</h1>", "<div class=box>" + ul(summary) + "</div>"]
    if notes["blocked"]:
        body.append(f"<div class='box warn'><b>抖音弹出了验证，助手停下了。</b><br>请到 Ego 浏览器里手动通过验证，然后再双击一次「更新助手」，会从停下的地方接着读。<br><span class=m>停在：{e(notes['blocked'])}</span></div>")
    body += ["<h2>可以进来的新剧（数据比最后一名好，等你点头）</h2>",
             links(notes["cand_ok"], lambda r: f"<li><b>《{e(r['title'])}》</b> {e(r['author'])} · {r['eps']} 集 · 普通一集 {e(show(round(r['score'])))} 赞：<a href='{e(r['url'])}' target=_blank rel=noopener>去抖音看</a></li>"),
             f"<p class=m>现在的最后一名是{e(notes['bar'])}。想收哪几部，把剧名告诉 Claude，它会看画面、写简介再加进来，同时顶掉最后一名。</p>",
             "<h2>名次变动（已自动处理）</h2>", ul(notes["swap"]),
             "<h2>合集链接失效的剧</h2>", ul(notes["gone"]),
             "<h2>新出的集（已自动加进网站）</h2>", ul(notes["new_eps"]),
             "<h2>新的连看版、番外（已自动加进网站）</h2>", ul(notes["extras"]),
             "<h2>状态变化</h2>", ul(notes["status"]),
             "<h2>作者新开的合集（可能是续集或新剧，没有自动收）</h2>",
             links(notes["cols_new"], lambda r: f"<li><b>{e(r[0])}</b>：<a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1])}</a></li>"),
             "<h2>播放量变化</h2>", ul(notes["heat"]),
             "<details><summary>其他（一般不用看）</summary>",
             "<h3>没读成的剧</h3>", ul(notes["errors"]),
             "<h3>合集或主页里有、但没有自动加的视频（发得比库里最新一集早，或者拿不准）</h3>",
             "".join(f"<p><b>{e(t)}</b></p>" + links(rows, lambda r: f"<li>{e(r[0])} <a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1]) or '（没有文字）'}</a></li>") for t, rows in notes["older"]) or "<p class=m>没有。</p>",
             "<h3>以前就出现过的其他合集</h3>",
             links(notes["cols_old"], lambda r: f"<li>{e(r[0])}：<a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1])}</a></li>"),
             "<h3>搜到但没通过的新剧</h3>",
             links(notes["cand_no"], lambda r: f"<li>《{e(r['title'] or '？')}》{e(r['author'])}：{e(r['why'])} <a href='{e(r['url'])}' target=_blank rel=noopener>看看</a></li>"),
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
    p.add_argument("--all", action="store_true")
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
    archive_path = data_path.with_name("archive.json")
    archive = library.load_archive(archive_path)
    only = {x for x in args.only.split(",") if x}
    pool = db["dramas"] + archive["dramas"]
    plan_file = work / "plan.json"
    oldest = lambda ds: sorted(ds, key=lambda d: (d.get("heat") or {}).get("asOf") or "")  # noqa: E731
    if only:
        targets = [d for d in pool if d["id"] in only]
    elif args.all:
        targets = list(db["dramas"])
    elif plan_file.exists():  # 今天停过一次，接着同一份名单读
        ids = set(json.loads(plan_file.read_text(encoding="utf-8")))
        targets = [d for d in pool if d["id"] in ids]
    else:
        order = library.ranked(db["dramas"])
        targets = order[-TAIL:] + oldest(order[:-TAIL])[:ROTATE] + oldest(archive["dramas"])[:ARCHIVED]
        plan_file.write_text(json.dumps([d["id"] for d in targets]), encoding="utf-8")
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

    notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old", "cand_ok", "cand_no", "swap", "gone")}
    notes["blocked"] = notes["bar"] = ""
    jobs = {"dramas": [{"id": d["id"], "title": d["title"], "profile": d["account"]["url"].split("?")[0],
                        "col": d["url"] if col_id(d.get("url", "")) else ""} for d in targets if d["account"].get("url")],
            "queries": queries}
    problem, cands = "", []
    if not args.no_browser:
        problem = run_browser(work, jobs)
    if queries and (work / "search").exists():
        cands = find_candidates(db, archive, work, state, today)
        if cands and not problem and not args.no_browser:
            problem = run_browser(work, {"dramas": [], "queries": [], "cands": cands})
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
        if out.get("colGone"):
            notes["gone"].append(f"《{d['title']}》的合集在抖音上打不开了，网站上的链接要换（{d['url']}）")
        apply_one(d, out, today, notes)
    other_collections(db, outs, state, notes)
    fresh = {i for i, o in outs.items() if not o.get("error")}
    if not only:
        back, out_list = library.rebalance(db, archive, today, fresh)
        notes["swap"] += [f"《{d['title']}》数据涨回来了，重新上架" for d in back]
        notes["swap"] += [f"《{d['title']}》被顶掉，移到已下架（普通一集 {show(round(library.score(d)[0]))} 赞）" for d in out_list]
    last = library.ranked(db["dramas"])[:library.CAP][-1]
    bar = library.score(last)[0]
    notes["bar"] = f"《{last['title']}》，普通一集 {show(round(bar))} 赞"
    for c in cands:
        f = work / "cand" / f"{c['id']}.json"
        if not f.exists():
            continue
        out = json.loads(f.read_text(encoding="utf-8"))
        if out.get("error"):
            notes["errors"].append(f"新剧候选 {c['author']}：{out['error']}")
            continue
        r = judge(c, out, bar if len(db["dramas"]) >= library.CAP else 0, today)
        notes["cand_no" if r["why"] else "cand_ok"].append(r)
        if r["why"]:
            state["checked"][c["author"]] = today
    notes["cand_ok"].sort(key=lambda r: -r["score"])

    db["updated"] = max(db.get("updated", ""), today)
    errors = build.check(db)
    summary = [f"检查了 {len(outs)} / {len(targets)} 部剧",
               f"新增 {len(notes['new_eps'])} 部剧的新集，{len(notes['status'])} 部状态有变化",
               f"核对了 {len(notes['cand_ok']) + len(notes['cand_no'])} 部搜到的新剧，{len(notes['cand_ok'])} 部可以进来（等你点头）",
               f"网站上现在 {len(db['dramas'])} 部，已下架 {len(archive['dramas'])} 部，最后一名是{notes['bar']}",
               f"作者新开的合集 {len(notes['cols_new'])} 个"]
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
        if archive["dramas"] or archive_path.exists():
            if archive_path.exists():
                shutil.copy(archive_path, backup / f"archive-{stamp}.json")
            library.save(archive_path, archive)
        library.save(data_path, db)
        state_file.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        summary.append(f"改动已保存。改之前的数据备份在 _update/backup/dramas-{stamp}.json")
        if data_path == build.DATA:
            subprocess.run([sys.executable, str(Path(__file__).with_name("build.py"))], check=False, stdout=subprocess.DEVNULL)
            summary.append("这次没有发布到 GitHub（用了 --no-publish）" if args.no_publish else publish(today))

    report = base / "report.html"
    write_report(report, today, notes, summary)
    print("\n" + "\n".join("· " + s for s in summary))
    if notes["cand_ok"]:
        print("\n可以进来的新剧：")
        print("\n".join(f"  《{r['title']}》{r['author']}，{r['eps']} 集，普通一集 {show(round(r['score']))} 赞  {r['url']}" for r in notes["cand_ok"]))
    for key, title in (("swap", "名次变动"), ("gone", "合集链接失效"), ("new_eps", "新出的集"), ("status", "状态变化")):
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
