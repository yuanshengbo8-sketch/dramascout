"""定时更新：到时间了才真正运行更新助手。

Windows 的定时任务每小时、以及每次开机登录后几分钟，悄悄运行一次这个文件（不弹窗口）。它只做一件事：
看看离上一次成功更新过了多久，满 72 小时就运行更新助手（tools/assistant.py），不满就立刻退出。
所以电脑睡眠、关机、错过了时间都没关系：下次电脑开着的时候，一小时内会补上。

    python tools/auto.py             到时间了才更新（定时任务用的就是这个）
    python tools/auto.py --now       不管到没到时间，马上更新一次
    python tools/auto.py --status    只看现在的状态，什么都不做

没成功的话过 3 小时再试；被抖音的验证拦住的话一天试一次（验证要你本人在 Ego 浏览器里通过，
通过后双击「更新助手.bat」就能马上接着跑，不用等）；Ego 浏览器没开着的话什么都读不了，
下一个小时再来看一眼，等它开了就更新。手动双击「更新助手.bat」成功一次，也算一次更新，72 小时从那时重新算。

运行记录在 _update/auto.log，状态记在 _update/auto.json 和 _update/last-run.json。
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runlock  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "_update"
STATE = BASE / "auto.json"  # 定时更新自己的记账：上次什么时候试的、结果怎样
LAST_RUN = BASE / "last-run.json"  # 更新助手每次跑完写的结果（手动双击跑的也写）
LOG = BASE / "auto.log"
REPORT = BASE / "report.html"
NOTICE = BASE / "auto-notice.html"

EVERY_HOURS = 72  # 离上次成功更新满这么久才再更新
SLACK_MINUTES = 10  # 差这么一点不到也算到了：定时任务每小时来一次，每次来的那一刻前后差几秒，不让这几秒害它多等一个小时
RETRY_HOURS = 3  # 没成功的话，隔这么久再试
BLOCKED_RETRY_HOURS = 24  # 被抖音验证拦住的话，隔这么久再试
FAST_RETRIES = 3  # 连续失败超过这么多次，改成一天试一次
MAX_RUN_MINUTES = 150  # 一次更新最多跑这么久（只算电脑醒着的时间）
NET_WAIT_SECONDS = 180  # 刚醒来网络可能还没连上，最多等这么久
POLL_SECONDS = 20  # 更新在跑的时候，隔这么久看一眼它跑完没有
SLEEP_GAP_SECONDS = 120  # 两次看之间隔了这么久以上，说明电脑中间睡着了
LOG_MAX_BYTES = 512 * 1024
UTC = dt.timezone.utc
RESULT_TEXT = {"ok": "成功", "blocked": "被抖音的验证拦住了", "failed": "没有成功", "timeout": "跑得太久，被停下了",
               "crashed": "中途被打断了", "busy": "当时另一个更新正在运行", "running": "正在运行",
               "nobrowser": "Ego 浏览器没开着（或者连不上），什么都没读",
               "waiting": "data 文件夹里有别人没提交的改动，这次先不动"}


def say(text: str) -> None:
    """有窗口的时候（手动运行）在窗口里说一声；定时任务用的是不带窗口的 pythonw，那时什么都不做。"""
    if sys.stdout is not None:
        try:
            print(text, flush=True)
        except (OSError, ValueError):
            pass


def now() -> dt.datetime:
    return dt.datetime.now(UTC)


def parse(text: object) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(text)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def stamp(t: dt.datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="seconds")


def local(t: dt.datetime) -> str:
    """给人看的时间，按这台电脑的时区。"""
    return t.astimezone().strftime("%m 月 %d 日 %H:%M")


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(path: Path, data: dict) -> None:
    runlock.write_json(path, data)  # 先写到旁边再换上去：写到一半断电，原来的那份还在


def last_success() -> dt.datetime | None:
    """上一次完整更新是什么时候——按它开始的时间算（旧记录里没有开始时间的，按结束时间）。
    72 小时要从开始算起：从结束算的话，每一轮都比上一轮晚半个多小时，慢慢就挪到半夜去了。"""
    rec = load(LAST_RUN)
    done, began = parse(rec.get("lastFullSuccess")), parse(rec.get("lastFullSuccessStarted"))
    return began if began and done and began <= done and done - began < dt.timedelta(hours=12) else done


def decide(state: dict, ok_at: dt.datetime | None, t: dt.datetime, force: bool = False) -> tuple[bool, str, dt.datetime | None]:
    """现在要不要更新。返回（要不要，原因，不更新的话最早什么时候再说）。"""
    if force:
        return True, "要求马上更新", None
    if ok_at and ok_at > t:  # 记录里的时间在将来（电脑的钟调过，或者记录写坏了）：不能信，当成没有成功的记录
        ok_at = None
    every = dt.timedelta(hours=EVERY_HOURS)
    if ok_at and t - ok_at < every - dt.timedelta(minutes=SLACK_MINUTES):
        return False, f"离上次成功更新还不到 {EVERY_HOURS} 小时", ok_at + every
    tried, result = parse(state.get("lastAttempt")), state.get("lastResult")
    if tried and tried <= t and (not ok_at or tried > ok_at) and result in ("blocked", "failed", "timeout", "crashed"):
        slow = result == "blocked" or failures(state) > FAST_RETRIES
        wait = dt.timedelta(hours=BLOCKED_RETRY_HOURS if slow else RETRY_HOURS)
        if t - tried < wait - dt.timedelta(minutes=SLACK_MINUTES):  # 差几秒就让它再等一个小时的话，3 小时会变成 4 小时
            return False, f"上次{RESULT_TEXT[result]}，过一会儿再试", tried + wait
    return True, "到时间了" if ok_at else "还没有成功更新的记录", None


def failures(state: dict) -> int:
    """连续没成功了几次。记录写坏了就当 0。"""
    try:
        return max(0, int(state.get("failures") or 0))
    except (TypeError, ValueError):
        return 0


def online(wait: int = NET_WAIT_SECONDS) -> bool:
    """刚从睡眠醒来时网络可能还没连上，最多等几分钟。只是试着连一下抖音，不读任何页面。
    等不到也照常往下跑（这里的判断万一不准，不能让它一直拦着不更新）：
    真断网的话，更新助手连续几部读不出来会自己停下，记成没成功，过几个小时再试。"""
    end = time.monotonic() + wait
    while True:
        try:
            socket.create_connection(("www.douyin.com", 443), timeout=8).close()
            return True
        except OSError:
            if time.monotonic() >= end:
                return False
            time.sleep(10)


def catch_up(log) -> None:
    """开始之前，先把 GitHub 上的新改动接到这台电脑上（比如在网页上合并了别人的修改）。
    不这样的话，这台电脑上的数据就比网上的旧，更新完会推不上去，而且之后每次都推不上去。
    两种情况会动手，别的情况（连不上网、没接 GitHub、两边改了同样的东西）一律不动，照常更新，发布那一步自己会说清楚：
    - 网上比这里新，这里没有还没推上去的提交：直接往前接；
    - 两边都有新提交，但这里的只是助手自己存的数据（上次没推上去），网上的又没碰过数据：把这里的挪到网上那些后面。
      不这么做的话，在网页上合并一个跟数据无关的改动，就会让网站从此再也更新不了。"""
    git = shutil.which("git")
    if not git or not (ROOT / ".git").exists():
        return

    def run(*a: str, timeout: int = 60) -> tuple[int, str]:
        code, text = runlock.call([git, "-C", str(ROOT), *a], timeout,
                                  env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never"))
        return (1, "") if code is None else (code, text)

    if run("fetch", "--quiet", timeout=120)[0] != 0:
        return
    code, text = run("rev-list", "--left-right", "--count", "HEAD...@{u}")
    parts = text.split()
    if code != 0 or len(parts) != 2 or not all(x.isdigit() for x in parts):
        return
    ahead, behind = int(parts[0]), int(parts[1])
    if not behind:
        return
    if ahead:
        ours = run("diff", "--name-only", "@{u}...HEAD")
        theirs = run("diff", "--name-only", "HEAD...@{u}")
        apart = (ours[0] == theirs[0] == 0 and set(ours[1].split("\n")) <= {"", "data/dramas.json", "data/archive.json"}
                 and not any(x.strip('"').startswith("data/") for x in theirs[1].split("\n"))
                 and run("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")[1].strip() == "origin/main")
        if apart and run("rebase", "@{u}")[0] == 0:
            log.write(f"先把 GitHub 上的 {behind} 个新提交接到了这台电脑上，上次没推上去的数据排在它们后面。\n".encode("utf-8"))
        else:
            if apart:
                run("rebase", "--abort")
            log.write("GitHub 上和这台电脑上各有对方没有的提交，没有自动合并，照常更新。\n".encode("utf-8"))
    elif run("merge", "--ff-only", "@{u}")[0] == 0:
        log.write(f"先把 GitHub 上的 {behind} 个新提交接到了这台电脑上。\n".encode("utf-8"))
    else:
        log.write("GitHub 上有新提交，但这台电脑上有还没提交的改动挡着，没有接过来，照常更新。\n".encode("utf-8"))
    log.flush()


def run_update(log) -> tuple[int | None, bool]:
    """运行更新助手，输出接到日志里。返回（返回码，是不是超时被停下的）。"""
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")  # 定时任务用的是不带窗口的 pythonw，更新助手要用普通的 python
    python = console if exe.name.lower() == "pythonw.exe" and console.exists() else exe
    env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1",
               GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")  # 没人在电脑前：git 要密码就直接失败，别弹窗等着
    proc = subprocess.Popen([str(python), str(ROOT / "tools" / "assistant.py"), "--no-open", "--unattended"], cwd=ROOT, env=env,
                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                            creationflags=runlock.NO_WINDOW)
    awake, last = 0.0, time.monotonic()
    while True:
        try:
            return proc.wait(timeout=POLL_SECONDS), False
        except subprocess.TimeoutExpired:
            pass
        tick = time.monotonic()
        if tick - last < SLEEP_GAP_SECONDS:  # 中间电脑睡着的那一大段不算
            awake += tick - last
        last = tick
        if awake > MAX_RUN_MINUTES * 60:
            runlock.stop(proc)  # 只停自己启动的那个更新助手，连同它开的子进程
            return None, True


def classify(code: int | None, timed_out: bool, started: dt.datetime) -> tuple[str, str]:
    """这次算什么结果。看更新助手自己写的 last-run.json，不只看返回码。"""
    if timed_out:
        return "timeout", f"跑了 {MAX_RUN_MINUTES} 分钟还没完，已经停下，下次接着读"
    if code == 3:
        return "busy", "另一个更新正在运行（多半是你手动双击了更新助手），这次不重复跑"
    last = load(LAST_RUN).get("last")
    last = last if isinstance(last, dict) else {}
    done = parse(last.get("finished"))
    if not done or done < started - dt.timedelta(seconds=5):
        return "failed", f"更新助手没有跑完就退出了（返回码 {code}），细节在 _update\\auto.log 最后几行"
    note = str(last.get("note") or "")
    if last.get("ok"):
        return "ok", note
    if last.get("browser") == "skipped":
        return "waiting", note or "data 文件夹里有还没提交的改动（可能有人正在手动改数据），这次什么都没动"
    if last.get("browser") == "nobrowser":
        return "nobrowser", note or "Ego 浏览器没开着。打开 Ego 浏览器（要登录着抖音），一小时内会自动开始更新"
    if last.get("blocked"):
        return "blocked", note or "抖音弹出了验证。请到 Ego 浏览器里手动通过，再双击「更新助手.bat」，会从停下的地方接着读"
    return "failed", note or f"返回码 {code}"


def rotate() -> None:
    try:
        if LOG.stat().st_size > LOG_MAX_BYTES:
            os.replace(LOG, LOG.with_name("auto.log.1"))
    except OSError:
        pass


def tell(state: dict, result: str, note: str, started: dt.datetime) -> None:
    """让人知道结果：成功了打开报告；没成功也打开（报告或者一页说明），但同一种情况一天最多打扰一次。
    不同的情况各算各的：早上因为「Ego 没开」提醒过一次，下午碰上抖音的验证，照样要提醒——那个得你本人去过。"""
    if result == "busy" or not hasattr(os, "startfile"):
        return
    t = now()
    told = state.get("told") if isinstance(state.get("told"), dict) else {}
    state.pop("toldAt", None)  # 旧版本留下的记法
    if result == "ok":
        state.pop("told", None)
    else:
        last = parse(told.get(result))
        if last and last <= t and t - last < dt.timedelta(hours=24):
            return
        state["told"] = dict(told, **{result: stamp(t)})
    try:
        fresh = REPORT.stat().st_mtime >= started.timestamp() - 5
    except OSError:
        fresh = False
    page = REPORT
    if not fresh:  # 更新助手没写出新报告（中途退出、超时），旧报告会误导人，换成一页说明
        if result == "ok":
            return
        e = html.escape
        NOTICE.write_text(
            "<!doctype html><html lang=zh-CN><meta charset=utf-8><title>剧探定时更新没有成功</title>"
            "<body style=\"font:16px/1.8 -apple-system,'Microsoft YaHei',sans-serif;max-width:720px;margin:40px auto;padding:0 20px\">"
            f"<h1 style='font-size:24px'>剧探定时更新这次{e(RESULT_TEXT.get(result, '没有成功'))}</h1>"
            f"<p>时间：{e(local(started))}（这台电脑的时间）</p><p>情况：{e(note)}</p>"
            f"<p>已经连续 {failures(state)} 次没有成功。过几个小时它会自己再试。</p>"
            "<p>想马上试：双击项目文件夹里的「更新助手.bat」。<br>还是不行：把 <code>_update\\auto.log</code> 这个文件发给 Claude 看。</p></body></html>",
            encoding="utf-8")
        page = NOTICE
    try:
        os.startfile(page)  # noqa: S606
    except OSError:
        pass


def check(force: bool) -> int:
    state, t = load(STATE), now()
    if state.get("lastResult") == "running":  # 上次开始了却没有收尾：电脑关机了，或者进程被强行结束
        state.update(lastResult="crashed", lastNote="上一次更新中途被打断了（电脑关机，或者进程被结束）",
                     failures=failures(state) + 1)
    ok_at, tried = last_success(), parse(state.get("lastAttempt"))
    if ok_at and ok_at > t:  # 时间在将来的记录不能信（见 decide）
        ok_at = None
    if ok_at and tried and ok_at > tried:  # 之后手动更新成功过，以前的失败不算了
        state["failures"] = 0
    due, why, later = decide(state, ok_at, t, force)
    state["lastCheck"] = stamp(t)
    if not due:
        save(STATE, state)
        say(f"现在不用更新：{why}。最早 {local(later)} 再更新。想马上更新，双击「更新助手.bat」。")
        return 0
    save(STATE, state)
    if update_running():  # 你手动双击的更新助手正在跑：这次什么都不碰（包括不去接 GitHub 上的改动），下个小时再来看
        say("另一个更新正在运行（多半是你手动双击了更新助手），这次不重复跑。")
        return 0
    say(f"开始更新（{why}），大约要半个多小时。这个窗口不用管，跑完会自己关掉；进度记在 _update\\auto.log。")
    reachable = online()
    started = now()
    state.update(lastAttempt=stamp(started), lastResult="running", lastNote="")
    save(STATE, state)
    rotate()
    with LOG.open("ab") as log:
        log.write(f"\n==== {local(started)} 定时更新开始（{why}）\n".encode("utf-8"))
        if not reachable:
            log.write(f"等了 {NET_WAIT_SECONDS} 秒还是连不上抖音，照常试一次。\n".encode("utf-8"))
        log.flush()
        catch_up(log)
        code, timed_out = run_update(log)
        result, note = classify(code, timed_out, started)
        log.write(f"==== {local(now())} 结束：{RESULT_TEXT[result]}。{note}\n".encode("utf-8"))
    state.update(lastResult=result, lastNote=note)
    if result == "ok":
        state["failures"] = 0
    elif result not in ("busy", "nobrowser", "waiting"):  # 这几种不是真的试过了：不算失败，下一个小时照常再来
        state["failures"] = failures(state) + 1
    tell(state, result, note, started)
    save(STATE, state)
    say(f"结束：{RESULT_TEXT[result]}。{note}")
    return 0 if result in ("ok", "busy") else 1


def ago(span: dt.timedelta) -> str:
    minutes = max(0, int(span.total_seconds() // 60))
    if minutes < 90:
        return f"{minutes} 分钟"
    if minutes < 48 * 60:
        return f"{minutes // 60} 小时"
    return f"{minutes // (24 * 60)} 天"


def status_text(mode: str = "hourly") -> str:
    """现在的状态，给人看的几行字。mode 是定时任务的情况：hourly 每小时检查 / old 旧的三天一次 / off 没开。"""
    state, t = load(STATE), now()
    ok_at, checked, tried = last_success(), parse(state.get("lastCheck")), parse(state.get("lastAttempt"))
    lines = ["上次成功更新：" + (f"{local(ok_at)}（{ago(t - ok_at)}前）" if ok_at else "还没有记录")]
    due, why, later = decide(state, ok_at, t)
    if update_running():
        lines.append("现在：有一个更新正在运行，一般要半个多小时")
    elif mode == "off":
        lines.append("下次自动更新：定时更新没有开，不会自动更新。想更新就双击「更新助手.bat」")
    elif mode == "old":  # 旧设置什么时候真的会跑，说不准（那一刻电脑关着就错过了），所以这里不报时间
        lines.append("下次自动更新：说不准。现在用的还是旧的定时设置（每 3 天在固定的时间运行一次，那一刻电脑没开就错过了）。"
                     "双击一次「开启定时更新.bat」换成新的")
    elif due:
        lines.append(f"下次自动更新：{why}，定时任务下一次来检查时就会开始（一小时内）")
    else:
        lines.append(f"下次自动更新：最早 {local(later)}（{why}）")
    if mode != "off" or checked:
        lines.append("定时任务上次来检查：" + (f"{local(checked)}（{ago(t - checked)}前）" if checked else "还没有来过"))
    if tried and state.get("lastResult") not in (None, "running"):
        note = f"。{state['lastNote']}" if state.get("lastNote") else ""
        lines.append(f"上次自动尝试：{local(tried)}，{RESULT_TEXT.get(state['lastResult'], state['lastResult'])}{note}")
    return "\n".join(lines)


def update_running() -> bool:
    """更新助手（不管是定时的还是手动双击的）现在是不是正在跑。"""
    lock = runlock.hold(BASE / "run.lock")
    if lock is None:
        return True
    lock.close()
    return False


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="剧探定时更新")
    p.add_argument("--now", action="store_true", help="不管到没到时间，马上更新一次")
    p.add_argument("--status", action="store_true", help="只看现在的状态")
    args = p.parse_args()
    BASE.mkdir(exist_ok=True)
    if args.status:
        print(status_text())
        return 0
    lock = runlock.hold(BASE / "auto.lock")
    if lock is None:
        say("上一次检查还没结束（多半正在更新），这次不重复跑。")
        return 0
    try:
        return check(args.now)
    except Exception:  # noqa: BLE001  没有窗口，出了错只能写进日志
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"==== {local(now())} 定时更新自己出错了：\n{traceback.format_exc()}\n")
        return 1
    finally:
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
