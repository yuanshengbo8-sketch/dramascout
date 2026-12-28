"""检查 data/dramas.json，并生成 RSS 订阅文件 feed.xml。

用法：
    python tools/build.py            检查数据 + 生成 feed.xml
    python tools/build.py --check    只检查数据，不写文件（提 PR 时自动跑这个）

RSS 里的链接需要完整网址。部署时由 GitHub Actions 通过环境变量 SITE_URL 传进来；
本地运行时没有这个变量，就用占位地址，只用来预览。
只用 Python 标准库，不需要装任何东西。
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "dramas.json"
FEED = ROOT / "feed.xml"

STATUSES = {"连载中", "已完结", "久未更新", "未知"}
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LOOSE_DATE = re.compile(r"^\d{4}-\d{2}(-\d{2})?$")
SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
COVER = re.compile(r"^assets/covers/[\w.-]+\.(jpe?g|png|webp)$", re.I)
FEED_ITEMS = 60


def is_url(value: object) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def check(db: dict) -> list[str]:
    """返回所有问题的列表；空列表表示数据没问题。"""
    errors: list[str] = []
    if not DATE.match(str(db.get("updated", ""))):
        errors.append("顶层 updated 要写成 YYYY-MM-DD")
    genres = db.get("genres")
    if not isinstance(genres, list) or not all(isinstance(g, str) and g for g in genres):
        errors.append("顶层 genres 要是一个题材名称的列表")
        genres = []
    dramas = db.get("dramas")
    if not isinstance(dramas, list):
        return errors + ["顶层 dramas 要是一个列表"]

    seen: set[str] = set()
    for i, d in enumerate(dramas):
        if not isinstance(d, dict):
            errors.append(f"第 {i + 1} 条不是一个对象")
            continue
        did = d.get("id", "")
        where = f"「{d.get('title') or did or f'第 {i + 1} 条'}」"
        if not isinstance(did, str) or not SLUG.match(did):
            errors.append(f"{where} id 只能用小写英文、数字和短横线，例如 the-accident")
        elif did in seen:
            errors.append(f"{where} id「{did}」和别的剧重复了")
        seen.add(did)
        if not isinstance(d.get("title"), str) or not d["title"].strip():
            errors.append(f"{where} 缺少剧名 title")
        if d.get("status") not in STATUSES:
            errors.append(f"{where} status 只能是：{'、'.join(sorted(STATUSES))}")
        for g in d.get("genres", []):
            if g not in genres:
                errors.append(f"{where} 题材「{g}」不在顶层 genres 里；要新增题材，请先加到那个列表")
        for key in ("creators", "genres", "platforms", "log", "sources"):
            if not isinstance(d.get(key, []), list):
                errors.append(f"{where} {key} 要是一个列表")
        if d.get("premiere") and not LOOSE_DATE.match(str(d["premiere"])):
            errors.append(f"{where} premiere 要写成 YYYY-MM 或 YYYY-MM-DD")
        account = d.get("account", {})
        if not isinstance(account, dict):
            errors.append(f"{where} account 要是一个对象")
        elif account.get("url") and not is_url(account["url"]):
            errors.append(f"{where} account.url 要以 http:// 或 https:// 开头")

        for key, limit, max_len in (("highlights", 6, 10), ("reasons", 6, 80)):
            items = d.get(key, [])
            if not isinstance(items, list) or not all(isinstance(x, str) and x.strip() for x in items):
                errors.append(f"{where} {key} 要是一个文字列表")
            elif len(items) > limit:
                errors.append(f"{where} {key} 最多 {limit} 条")
            elif any(len(x) > max_len for x in items):
                errors.append(f"{where} {key} 每条不超过 {max_len} 个字")
        if d.get("oneLine") is not None and (not isinstance(d["oneLine"], str) or len(d["oneLine"]) > 40):
            errors.append(f"{where} oneLine（一句话点评）要是不超过 40 个字的文字")
        if d.get("tier") not in (None, "", "爆款", "热门", "新剧观察"):
            errors.append(f"{where} tier 只能是：爆款、热门、新剧观察（不写就按热度数字自动分档）")
        heat = d.get("heat", {})
        if not isinstance(heat, dict):
            errors.append(f"{where} heat 要是一个对象")
        else:
            for k in ("topLikes", "plays", "followers"):
                v = heat.get(k)
                if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
                    errors.append(f"{where} heat.{k} 要是整数（比如 15.4 万写成 154000）")
            if heat.get("asOf") and not DATE.match(str(heat["asOf"])):
                errors.append(f"{where} heat.asOf 要写成 YYYY-MM-DD")
        if d.get("url") and not is_url(d["url"]):
            errors.append(f"{where} url（合集或作品链接）要以 http:// 或 https:// 开头")
        for x in d.get("extras", []) if isinstance(d.get("extras", []), list) else []:
            if not isinstance(x, dict) or not x.get("title") or not is_url(x.get("url")):
                errors.append(f"{where} extras 里每一项都要有 title 和以 http(s):// 开头的 url")
        cover = d.get("cover")
        if cover:
            if not isinstance(cover, str) or not COVER.match(cover):
                errors.append(f"{where} cover 要写成 assets/covers/文件名.jpg（也可以是 png、webp），图片放进仓库，不要填外链")
            elif not (ROOT / cover).is_file():
                errors.append(f"{where} cover 指向的图片 {cover} 不存在")
        episodes = d.get("episodes", [])
        if not isinstance(episodes, list):
            errors.append(f"{where} episodes 要是一个列表")
            episodes = []
        seen_ep: set[int] = set()
        for e in episodes:
            ep = e.get("ep") if isinstance(e, dict) else None
            if not isinstance(ep, int) or isinstance(ep, bool) or ep < 1:
                errors.append(f"{where} episodes 里每一项的 ep 要是正整数")
                continue
            if ep in seen_ep:
                errors.append(f"{where} episodes 里第 {ep} 集写了两次")
            seen_ep.add(ep)
            if e.get("url") and not is_url(e["url"]):
                errors.append(f"{where} 第 {ep} 集的 url 要以 http:// 或 https:// 开头")
            if e.get("likes") is not None and (not isinstance(e["likes"], int) or isinstance(e["likes"], bool) or e["likes"] < 0):
                errors.append(f"{where} 第 {ep} 集的 likes 要是整数")
            if e.get("date") and not DATE.match(str(e["date"])):
                errors.append(f"{where} 第 {ep} 集的 date 要写成 YYYY-MM-DD")

        log = d.get("log", []) if isinstance(d.get("log", []), list) else []
        if not log:
            errors.append(f"{where} 至少要有一条更新记录 log")
        for e in log:
            if not isinstance(e, dict) or not DATE.match(str(e.get("date", ""))):
                errors.append(f"{where} 更新记录的 date 要写成 YYYY-MM-DD")
                continue
            ep = e.get("ep")
            if ep is not None and (not isinstance(ep, int) or isinstance(ep, bool) or ep < 1):
                errors.append(f"{where} {e['date']} 的 ep 要是正整数，不知道集数就写 null")
            if ep is None and not str(e.get("note", "")).strip():
                errors.append(f"{where} {e['date']} 没写集数时，要在 note 里说明是什么动态")
            if e.get("source") and not is_url(e["source"]):
                errors.append(f"{where} {e['date']} 的 source 要以 http:// 或 https:// 开头")
        for s in d.get("sources", []) if isinstance(d.get("sources", []), list) else []:
            if not isinstance(s, dict) or not is_url(s.get("url")):
                errors.append(f"{where} sources 里每一项都要有以 http(s):// 开头的 url")
    return errors


def check_launchers() -> list[str]:
    """根目录的 .bat 里只能有英文字符，换行要是 Windows 的格式。
    中文 Windows 按 GBK 读 .bat，里面只要有中文（哪怕只在注释里）就会读乱，甚至把半句话当成命令执行：
    2026 年 12 月的定时更新就是这么坏掉的（注释里的 _update\\auto.log 被读成了改系统日期的 date 命令，一直等人输入）。
    要显示的中文都放到 tools/ 的 Python 里去说。文件名是中文没关系。"""
    errors = []
    for f in sorted(ROOT.glob("*.bat")):
        raw = f.read_bytes()
        if any(b > 0x7E or (b < 0x20 and b not in (0x09, 0x0A, 0x0D)) for b in raw):
            errors.append(f"{f.name} 里有中文或别的非英文字符。.bat 里只能写英文，中文提示放到 tools/ 的 Python 里，否则在中文 Windows 上会被读乱")
        rest = raw.replace(b"\r\n", b"")  # 去掉成对的 CRLF 之后，不该再剩单独的 \r 或 \n
        if b"\r" in rest or b"\n" in rest:
            errors.append(f"{f.name} 的换行不是 Windows 的格式（CRLF）")
    unattended = ROOT / "定时更新.bat"  # 这一个是没人在电脑前时运行的：不能等人按键，也不能等人输入
    if unattended.exists():
        lines = [x.strip().lower() for x in unattended.read_bytes().decode("ascii", "replace").splitlines()]
        lines = [x for x in lines if x and not x.startswith(("rem", "::"))]
        if any(re.search(r"\b(pause|choice)\b|\bset\s+/p\b", x) for x in lines):
            errors.append("定时更新.bat 里有等人按键或输入的命令（pause 之类）。它是没人在电脑前时运行的，会一直卡在那儿")
        if any(re.match(r"\"?[\w:\\. -]*\bpy(thonw?)?(\.exe)?\"?\s", x + " ") and "<nul" not in x for x in lines):
            errors.append("定时更新.bat 里运行 Python 的那一行要带上 <nul：万一有什么东西等输入，会马上得到「没有输入」，而不是一直等下去")
    return errors


def log_text(entry: dict) -> str:
    parts = []
    if entry.get("ep"):
        parts.append(f"确认更新到第 {entry['ep']} 集")
    if entry.get("note"):
        parts.append(entry["note"])
    return " · ".join(parts) or "有新动态"


def build_feed(db: dict, site_url: str) -> str:
    site_url = site_url.rstrip("/") + "/"
    items = []
    for d in db["dramas"]:
        for e in d.get("log", []):
            items.append((e["date"], e.get("ep") or 0, d, e))
    items.sort(key=lambda x: (x[0], x[1]), reverse=True)

    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "<channel>",
        "<title>剧探 DramaScout · 最近更新</title>",
        f"<link>{escape(site_url)}</link>",
        f'<atom:link href="{escape(site_url)}feed.xml" rel="self" type="application/rss+xml"/>',
        "<description>抖音创作者自制 AI 短剧的更新记录</description>",
        "<language>zh-CN</language>",
    ]
    for date, _ep, d, e in items[:FEED_ITEMS]:
        when = datetime.strptime(date, "%Y-%m-%d").replace(hour=12, tzinfo=timezone.utc)
        link = f"{site_url}#/d/{quote(d['id'])}"
        by = "、".join(d.get("creators") or []) or (d.get("account") or {}).get("name") or ""
        desc = d.get("summary", "")
        if by:
            desc = f"作者：{by}。{desc}"
        out += [
            "<item>",
            f"<title>{escape('《' + d['title'] + '》' + log_text(e))}</title>",
            f"<link>{escape(link)}</link>",
            f'<guid isPermaLink="false">{escape(d["id"] + "@" + date + "#" + str(e.get("ep") or 0))}</guid>',
            f"<pubDate>{format_datetime(when)}</pubDate>",
            f"<description>{escape(desc)}</description>",
            "</item>",
        ]
    out += ["</channel>", "</rss>", ""]
    return "\n".join(out)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # Windows 终端默认不是 UTF-8
    try:
        db = json.loads(DATA.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        print(f"data/dramas.json 不是合法的 JSON：第 {err.lineno} 行第 {err.colno} 列，{err.msg}", file=sys.stderr)
        return 1

    errors = check(db)
    if errors:
        print(f"data/dramas.json 有 {len(errors)} 处需要改：", file=sys.stderr)
        for e in errors:
            print("  - " + e, file=sys.stderr)
        return 1
    errors = check_launchers()
    if errors:
        print("启动用的 .bat 文件有问题：", file=sys.stderr)
        for e in errors:
            print("  - " + e, file=sys.stderr)
        return 1
    print(f"数据没问题：{len(db['dramas'])} 部剧，{sum(len(d['log']) for d in db['dramas'])} 条更新记录。")

    if "--check" in sys.argv:
        return 0
    site_url = os.environ.get("SITE_URL") or "http://127.0.0.1:8794/"
    FEED.write_text(build_feed(db, site_url), encoding="utf-8", newline="\n")
    print(f"已生成 feed.xml（链接指向 {site_url}）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
