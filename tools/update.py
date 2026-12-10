"""给一部剧记一条更新，不用手改 JSON。

用法：
    python tools/update.py the-accident 12
    python tools/update.py the-accident 12 --date 2026-12-08 --note "第二季开播" --source https://...
    python tools/update.py the-accident 12 --title "第12集：舞会" --url https://www.douyin.com/video/...
                                                                    （带上这一集的标题和链接，详情页的分集列表里会多一行）
    python tools/update.py guixu --note "作者宣布停更一个月"        （不知道集数时只写说明）
    python tools/update.py the-accident --status 已完结 --note "大结局"
    python tools/update.py --list                                   （看所有剧的 id 和当前集数）

日期不写就是今天。写完会自动检查一遍数据。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="给一部剧记一条更新")
    p.add_argument("id", nargs="?", help="剧的 id，用 --list 查")
    p.add_argument("ep", nargs="?", type=int, help="更新到第几集")
    p.add_argument("--date", default=date.today().isoformat(), help="确认日期，默认今天")
    p.add_argument("--note", default="", help="补充说明")
    p.add_argument("--source", default="", help="来源链接")
    p.add_argument("--title", default="", help="这一集的标题")
    p.add_argument("--url", default="", help="这一集在抖音的视频链接")
    p.add_argument("--status", choices=sorted(build.STATUSES), help="同时修改状态")
    p.add_argument("--list", action="store_true", help="列出所有剧")
    args = p.parse_args()

    db = json.loads(build.DATA.read_text(encoding="utf-8"))
    dramas = {d["id"]: d for d in db["dramas"]}

    if args.list or not args.id:
        for d in db["dramas"]:
            eps = max((e.get("ep") or 0 for e in d["log"]), default=0)
            print(f"{d['id']:<32} {('第 ' + str(eps) + ' 集') if eps else '集数未知':<10} {d['title']}")
        return 0

    d = dramas.get(args.id)
    if d is None:
        print(f"没有 id 是「{args.id}」的剧。用 --list 看看有哪些。", file=sys.stderr)
        return 1
    if args.ep is None and not args.note and not args.status:
        print("至少要给一个集数、一段 --note 说明，或者一个 --status。", file=sys.stderr)
        return 1

    if args.ep is not None or args.note:
        current = max((e.get("ep") or 0 for e in d["log"]), default=0)
        if args.ep is not None and args.ep < current:
            print(f"《{d['title']}》已经记到第 {current} 集了，比你给的第 {args.ep} 集还新。没有改动。", file=sys.stderr)
            return 1
        d["log"].append({"date": args.date, "ep": args.ep, "note": args.note, "source": args.source or args.url})
        d["log"].sort(key=lambda e: (e["date"], e.get("ep") or 0))
    if args.ep is not None and (args.url or args.title):
        eps = [e for e in d.get("episodes", []) if e.get("ep") != args.ep]
        eps.append({"ep": args.ep, "title": args.title, "url": args.url, "date": args.date})
        d["episodes"] = sorted(eps, key=lambda e: e["ep"])
    if args.status:
        d["status"] = args.status
    db["updated"] = max(db.get("updated", ""), args.date, date.today().isoformat())

    errors = build.check(db)
    if errors:
        print("这次改动没有保存，因为数据检查没过：", file=sys.stderr)
        for e in errors:
            print("  - " + e, file=sys.stderr)
        return 1
    build.DATA.write_text(json.dumps(db, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    what = f"第 {args.ep} 集" if args.ep is not None else (args.note or f"状态改为 {args.status}")
    print(f"已记录：《{d['title']}》{args.date} {what}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
