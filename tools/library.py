"""片库的名额和排名：网站上始终只放数据最好的 150 部。

    python tools/library.py rank     看排在最后的 30 部，和再往下一名是谁
    python tools/library.py trim     超过 150 部时，把排在最后的移到 data/archive.json（已下架，资料全部保留）

排名看「普通一集有多少赞」，也就是每集点赞的中位数，不看最高那一集，免得只有一集火的剧排到前面。
刚发不到 3 天的集点赞还在涨，先不算（除非去掉之后不足 2 集）。中位数一样时，比单集最高点赞。
"""
from __future__ import annotations

import datetime as dt
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

CAP = 150
FRESH_DAYS = 3
COMEBACK = 1.1  # 下架的剧要比最后一名高出一成才回来，免得来回换
ARCHIVE = build.ROOT / "data" / "archive.json"


def settled_likes(d: dict) -> list[int]:
    """按集数排好的点赞数，去掉刚发几天、还在涨的集。"""
    eps = [e for e in sorted(d.get("episodes", []), key=lambda e: e["ep"]) if isinstance(e.get("likes"), int)]
    as_of = (d.get("heat") or {}).get("asOf")
    if as_of:
        cut = (dt.date.fromisoformat(as_of) - dt.timedelta(days=FRESH_DAYS)).isoformat()
        old = [e for e in eps if (e.get("date") or "") <= cut]
        if len(old) >= 2:
            eps = old
    return [e["likes"] for e in eps]


def score(d: dict) -> tuple[float, int]:
    likes = settled_likes(d)
    return (statistics.median(likes) if likes else 0, (d.get("heat") or {}).get("topLikes") or 0)


def ranked(dramas: list[dict]) -> list[dict]:
    return sorted(dramas, key=score, reverse=True)


def load_archive(path: Path = ARCHIVE) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"dramas": []}


def save(path: Path, data: dict) -> None:
    put(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def put(path: Path, content: bytes) -> None:
    """把内容写进文件：先写到旁边的临时文件，再整个换上去，不会剩下半截。换的那一下，别的程序要是刚好开着这个文件，
    Windows 会说「拒绝访问」：等一下再试，最多试五秒。实在不行就报错，但不留下临时文件。"""
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_bytes(content)
        for attempt in range(50):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.1)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def rebalance(db: dict, archive: dict, today: str, checked: set[str] = frozenset()) -> tuple[list[dict], list[dict]]:
    """让片库保持最多 150 部。checked 是这次刚读过最新数据的已下架剧，只有它们能回来。
    返回（重新上架的，下架的）。直接修改 db 和 archive。"""
    back = []
    for d in ranked([a for a in archive["dramas"] if a["id"] in checked]):
        if len(db["dramas"]) >= CAP and score(d)[0] <= score(ranked(db["dramas"])[CAP - 1])[0] * COMEBACK:
            break
        archive["dramas"].remove(d)
        d.pop("removedAt", None)
        db["dramas"].append(d)
        back.append(d)
    out = ranked(db["dramas"])[CAP:]
    gone = {d["id"] for d in out}
    db["dramas"] = [d for d in db["dramas"] if d["id"] not in gone]
    for d in out:
        d["removedAt"] = today
        archive["dramas"].append(d)
    return [d for d in back if d["id"] not in gone], out


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    db = json.loads(build.DATA.read_text(encoding="utf-8"))
    cmd = sys.argv[1] if len(sys.argv) > 1 else "rank"
    if cmd == "trim":
        archive = load_archive()
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        _, out = rebalance(db, archive, today)
        errors = build.check(db)
        if errors:
            print("数据检查没通过，没有改动：" + "；".join(errors[:5]), file=sys.stderr)
            return 1
        if out:
            save(ARCHIVE, archive)
            save(build.DATA, db)
        for d in out:
            print(f"下架《{d['title']}》：普通一集 {score(d)[0]:.0f} 赞")
        print(f"现在 {len(db['dramas'])} 部，已下架 {len(archive['dramas'])} 部。")
        return 0
    order = ranked(db["dramas"])
    for i, d in enumerate(order, 1):
        if i > len(order) - 30:
            print(f"{i:>4}  {score(d)[0]:>9.0f} 赞  {d['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
