"""自测：python tools/selftest.py

检查定时更新（auto.py）、更新助手（assistant.py）和它读页面的脚本（assistant_read.mjs）、
定时任务的设置（schedule.py）、启动用的 .bat。
不联网、不开真的浏览器、不碰真实数据和真实的定时任务：浏览器和 ego-browser 命令都换成假的，
所有东西都在临时文件夹里做，大约一分钟。"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto  # noqa: E402
import runlock  # noqa: E402

T = dt.datetime(2026, 12, 28, 12, 0, tzinfo=dt.timezone.utc)
H = lambda n: dt.timedelta(hours=n)  # noqa: E731


def state(result=None, tried_ago=None, failures=0):
    s = {"failures": failures}
    if result:
        s["lastResult"] = result
    if tried_ago is not None:
        s["lastAttempt"] = auto.stamp(T - H(tried_ago))
    return s


class Decide(unittest.TestCase):
    def due(self, st, ok_ago, force=False):
        ok_at = None if ok_ago is None else T - H(ok_ago)
        return auto.decide(st, ok_at, T, force)

    def test_first_time_is_due(self):
        self.assertTrue(self.due({}, None)[0])

    def test_recent_success_waits_until_72h(self):
        due, _, later = self.due({}, 10)
        self.assertFalse(due)
        self.assertEqual(later, T + H(62))

    def test_exactly_72h_is_due(self):
        self.assertFalse(self.due({}, 71.8)[0])
        self.assertTrue(self.due({}, 72)[0])
        self.assertTrue(self.due({}, 200)[0])

    def test_a_few_seconds_short_of_72h_does_not_cost_another_hour(self):
        # 定时任务每小时来一次，每次来的那一刻前后差几秒：差这一点就让它再等一个小时的话，每三天就多拖一小时
        self.assertTrue(self.due({}, 72 - 20 / 3600)[0])
        self.assertTrue(self.due({}, 72 - 9 / 60)[0])
        self.assertFalse(self.due({}, 72 - 11 / 60)[0])

    def test_missed_for_days_is_due_at_once(self):  # 睡了三天半醒来
        self.assertTrue(self.due(state("ok", 160), 159)[0])

    def test_failure_retries_after_3h(self):
        for result in ("failed", "timeout", "crashed"):
            due, _, later = self.due(state(result, 1, 1), 80)
            self.assertFalse(due, result)
            self.assertEqual(later, T + H(2))
            self.assertTrue(self.due(state(result, 3, 1), 80)[0], result)

    def test_blocked_retries_once_a_day(self):
        self.assertFalse(self.due(state("blocked", 10, 1), 80)[0])
        self.assertFalse(self.due(state("blocked", 23.8, 1), None)[0])
        self.assertTrue(self.due(state("blocked", 24, 1), 80)[0])

    def test_many_failures_slow_down(self):
        self.assertTrue(self.due(state("failed", 5, auto.FAST_RETRIES), 80)[0])
        self.assertFalse(self.due(state("failed", 5, auto.FAST_RETRIES + 1), 80)[0])
        self.assertTrue(self.due(state("failed", 25, auto.FAST_RETRIES + 1), 80)[0])

    def test_manual_success_after_failure_clears_the_wait(self):
        # 自动那次 100 小时前失败了，之后（80 小时前）手动成功过：现在满 72 小时，直接该更新
        self.assertTrue(self.due(state("failed", 100, 2), 80)[0])
        # 自动那次 2 小时前失败，1 小时前手动成功：不用再试，等 72 小时
        due, _, later = self.due(state("failed", 2, 2), 1)
        self.assertFalse(due)
        self.assertEqual(later, T + H(71))

    def test_busy_and_ok_do_not_delay(self):
        self.assertTrue(self.due(state("busy", 0.2), 80)[0])
        self.assertTrue(self.due(state("nobrowser", 0.2), 80)[0])  # 浏览器没开：下一个小时就再看
        self.assertTrue(self.due(state("ok", 80), 80)[0])

    def test_retry_that_comes_a_few_seconds_early_is_not_put_off_for_another_hour(self):
        for result, hours in (("failed", 3), ("blocked", 24)):
            self.assertTrue(self.due(state(result, hours - 5 / 3600, 1), None)[0], result)
            self.assertFalse(self.due(state(result, hours - 1, 1), None)[0], result)

    def test_clock_moved_back_does_not_block_forever(self):
        self.assertTrue(self.due({}, -5)[0])  # 记录里的成功时间在「未来」
        self.assertTrue(self.due(state("failed", -5, 1), 80)[0])  # 记录里的尝试时间在「未来」

    def test_success_time_in_the_future_does_not_switch_off_the_waiting_after_a_failure(self):
        # 成功时间在「未来」的记录不能信，但也不能因此每个小时都重试：刚失败过，照样等 3 小时
        due, _, later = self.due(state("failed", 1, 1), -5)
        self.assertFalse(due)
        self.assertEqual(later, T + H(2))
        self.assertTrue(self.due(state("failed", 4, 1), -5)[0])

    def test_force(self):
        self.assertTrue(self.due(state("blocked", 1, 9), 1, force=True)[0])

    def test_garbage_state_is_treated_as_empty(self):
        self.assertTrue(self.due({"lastAttempt": "不是时间", "lastResult": "failed", "failures": "x"}, None)[0])


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.keep = (auto.BASE, auto.STATE, auto.LAST_RUN, auto.LOG, auto.REPORT, auto.NOTICE)
        auto.BASE = self.dir
        auto.STATE, auto.LAST_RUN, auto.LOG = self.dir / "auto.json", self.dir / "last-run.json", self.dir / "auto.log"
        auto.REPORT, auto.NOTICE = self.dir / "report.html", self.dir / "auto-notice.html"

    def tearDown(self):
        auto.BASE, auto.STATE, auto.LAST_RUN, auto.LOG, auto.REPORT, auto.NOTICE = self.keep
        self.tmp.cleanup()

    def last(self, **kw):
        auto.LAST_RUN.write_text(json.dumps({"last": kw}), encoding="utf-8")

    def test_load_survives_missing_and_broken_files(self):
        self.assertEqual(auto.load(self.dir / "nope.json"), {})
        (self.dir / "bad.json").write_text("{ 写坏了", encoding="utf-8")
        self.assertEqual(auto.load(self.dir / "bad.json"), {})
        (self.dir / "list.json").write_text("[1,2]", encoding="utf-8")
        self.assertEqual(auto.load(self.dir / "list.json"), {})

    def test_save_then_load(self):
        auto.save(auto.STATE, {"a": "中文"})
        self.assertEqual(auto.load(auto.STATE), {"a": "中文"})
        self.assertFalse((self.dir / "auto.json.tmp").exists())

    def test_last_success(self):
        self.assertIsNone(auto.last_success())
        auto.save(auto.LAST_RUN, {"lastFullSuccess": "2026-12-20T00:00:00+00:00"})
        self.assertEqual(auto.last_success(), dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc))
        # 记了开始时间的，72 小时从开始算起（不然每一轮都比上一轮晚半个多小时）
        auto.save(auto.LAST_RUN, {"lastFullSuccess": "2026-12-20T00:40:00+00:00", "lastFullSuccessStarted": "2026-12-20T00:02:00+00:00"})
        self.assertEqual(auto.last_success(), dt.datetime(2026, 12, 20, 0, 2, tzinfo=dt.timezone.utc))
        # 开始时间对不上的（比结束还晚、早了大半天、写坏了）不用它
        for began in ("2026-12-21T00:00:00+00:00", "2026-12-18T00:00:00+00:00", "乱写的"):
            auto.save(auto.LAST_RUN, {"lastFullSuccess": "2026-12-20T00:40:00+00:00", "lastFullSuccessStarted": began})
            self.assertEqual(auto.last_success(), dt.datetime(2026, 12, 20, 0, 40, tzinfo=dt.timezone.utc), began)

    def test_classify(self):
        started = T
        self.assertEqual(auto.classify(None, True, started)[0], "timeout")
        self.assertEqual(auto.classify(3, False, started)[0], "busy")
        self.assertEqual(auto.classify(1, False, started)[0], "failed")  # 没有结果文件
        self.last(finished=auto.stamp(T - H(5)), ok=True)
        self.assertEqual(auto.classify(0, False, started)[0], "failed")  # 结果是上一次的，这次没写
        self.last(finished=auto.stamp(T + H(1)), ok=True, note="检查了 50 / 50 部剧")
        self.assertEqual(auto.classify(0, False, started), ("ok", "检查了 50 / 50 部剧"))
        self.last(finished=auto.stamp(T + H(1)), ok=False, blocked=True)
        self.assertEqual(auto.classify(2, False, started)[0], "blocked")
        self.last(finished=auto.stamp(T + H(1)), ok=False, blocked=True, browser="user", note="任务在你手上")
        self.assertEqual(auto.classify(2, False, started), ("blocked", "任务在你手上"))  # 用助手自己写的说明
        self.last(finished=auto.stamp(T + H(1)), ok=False, blocked=False, browser="nobrowser", note="Ego 浏览器没开")
        self.assertEqual(auto.classify(6, False, started), ("nobrowser", "Ego 浏览器没开"))
        self.last(finished=auto.stamp(T + H(1)), ok=False, blocked=False, note="推送到 GitHub 没成功")
        self.assertEqual(auto.classify(4, False, started), ("failed", "推送到 GitHub 没成功"))
        self.last(finished=auto.stamp(T + H(1)), ok=False, blocked=False, browser="skipped", note="data 文件夹里有还没提交的改动")
        self.assertEqual(auto.classify(5, False, started), ("waiting", "data 文件夹里有还没提交的改动"))
        auto.LAST_RUN.write_text('{"last": "乱写的"}', encoding="utf-8")
        self.assertEqual(auto.classify(0, False, started)[0], "failed")

    def test_lock_is_exclusive_and_released(self):
        first = runlock.hold(self.dir / "x.lock")
        self.assertIsNotNone(first)
        self.assertIsNone(runlock.hold(self.dir / "x.lock"))
        first.close()
        again = runlock.hold(self.dir / "x.lock")
        self.assertIsNotNone(again)
        again.close()

    def test_status_text_never_crashes(self):
        self.assertIn("还没有记录", auto.status_text())
        auto.save(auto.LAST_RUN, {"lastFullSuccess": auto.stamp(auto.now() - H(5))})
        auto.save(auto.STATE, {"lastCheck": auto.stamp(auto.now() - H(0.5)), "lastAttempt": auto.stamp(auto.now() - H(6)),
                               "lastResult": "ok", "lastNote": "检查了 50 / 50 部剧"})
        text = auto.status_text()
        self.assertIn("最早", text)
        self.assertIn("成功", text)
        old = auto.status_text("old")  # 旧的三天一次的设置：什么时候真的会跑说不准，不能报一个时间出来
        self.assertNotIn("最早", old)
        self.assertIn("开启定时更新.bat", old)


STUB = r'''"""假的更新助手，只给自测用：按 STUB_MODE 装出各种结局。"""
import datetime as dt, json, os, sys, time
from pathlib import Path
base = Path(__file__).resolve().parent.parent / "_update"
mode = os.environ.get("STUB_MODE", "ok")
def rec(**kw):
    kw["finished"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    f = base / "last-run.json"
    old = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    old["last"] = kw
    if kw.get("ok"):
        old["lastFullSuccess"] = kw["finished"]
    f.write_text(json.dumps(old), encoding="utf-8")
print("假助手", mode, sys.argv[1:], "stdin 读到：", repr(sys.stdin.read()), "git 不许弹窗：", os.environ.get("GIT_TERMINAL_PROMPT"), os.environ.get("GCM_INTERACTIVE"), flush=True)
if mode == "ok":
    (base / "report.html").write_text("报告", encoding="utf-8"); rec(ok=True, note="检查了 50 / 50 部剧"); sys.exit(0)
if mode == "blocked":
    (base / "report.html").write_text("报告", encoding="utf-8"); rec(ok=False, blocked=True); sys.exit(2)
if mode == "nobrowser":
    (base / "report.html").write_text("报告", encoding="utf-8"); rec(ok=False, blocked=False, browser="nobrowser", note="Ego 浏览器没有开着"); sys.exit(6)
if mode == "waiting":
    (base / "report.html").write_text("报告", encoding="utf-8"); rec(ok=False, blocked=False, browser="skipped", note="data 文件夹里有还没提交的改动"); sys.exit(5)
if mode == "pushfail":
    (base / "report.html").write_text("报告", encoding="utf-8"); rec(ok=False, blocked=False, note="推送到 GitHub 没成功"); sys.exit(4)
if mode == "crash":
    raise RuntimeError("假装崩了")
if mode == "busy":
    sys.exit(3)
if mode == "hang":
    (base / "stub.pid").write_text(str(os.getpid()), encoding="utf-8"); time.sleep(600)
'''


def alive(pid: int) -> bool:
    import subprocess
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace").stdout
    return str(pid) in out


@unittest.skipUnless(sys.platform == "win32", "定时更新只在 Windows 上用")
class Whole(unittest.TestCase):
    """从头到尾跑一遍定时更新，更新助手换成假的。"""

    def setUp(self):
        import os
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "tools").mkdir()
        (root / "tools" / "assistant.py").write_text(STUB, encoding="utf-8")
        self.keep = {k: getattr(auto, k) for k in ("ROOT", "BASE", "STATE", "LAST_RUN", "LOG", "REPORT", "NOTICE", "online",
                                                    "POLL_SECONDS", "MAX_RUN_MINUTES", "say")}
        auto.say = lambda text: None  # 自测的时候不往窗口里说话
        auto.ROOT, auto.BASE = root, root / "_update"
        auto.BASE.mkdir()
        auto.STATE, auto.LAST_RUN, auto.LOG = auto.BASE / "auto.json", auto.BASE / "last-run.json", auto.BASE / "auto.log"
        auto.REPORT, auto.NOTICE = auto.BASE / "report.html", auto.BASE / "auto-notice.html"
        auto.online = lambda wait=0: True
        auto.POLL_SECONDS = 0.2
        self.opened = []
        self.startfile = os.startfile
        os.startfile = lambda path: self.opened.append(Path(path).name)
        self.env = os.environ.get("STUB_MODE")

    def tearDown(self):
        import os
        os.startfile = self.startfile
        for k, v in self.keep.items():
            setattr(auto, k, v)
        if self.env is None:
            os.environ.pop("STUB_MODE", None)
        else:
            os.environ["STUB_MODE"] = self.env
        self.tmp.cleanup()

    def go(self, mode, force=False):
        import os
        os.environ["STUB_MODE"] = mode
        code = auto.check(force)
        return code, auto.load(auto.STATE)

    def test_success_then_quiet_for_72h(self):
        code, st = self.go("ok")
        self.assertEqual((code, st["lastResult"], st["failures"]), (0, "ok", 0))
        self.assertEqual(self.opened, ["report.html"])
        log = auto.LOG.read_text(encoding="utf-8")
        self.assertIn("定时更新开始", log)
        self.assertIn("'--no-open', '--unattended'", log)  # 告诉助手：没人在电脑前
        self.assertIn("stdin 读到： ''", log)  # 键盘输入接的是空的，不会有东西卡着等人敲
        self.assertIn("git 不许弹窗： 0 never", log)
        self.assertIn("结束：成功", log)
        tried = st["lastAttempt"]
        code, st = self.go("crash")  # 还不到 72 小时：根本不会启动助手
        self.assertEqual((code, st["lastAttempt"], st["lastResult"]), (0, tried, "ok"))
        self.assertEqual(self.opened, ["report.html"])

    def test_blocked_opens_report_and_waits_a_day(self):
        code, st = self.go("blocked")
        self.assertEqual((code, st["lastResult"], st["failures"]), (1, "blocked", 1))
        self.assertEqual(self.opened, ["report.html"])
        tried = st["lastAttempt"]
        code, st = self.go("ok")  # 一天之内不再试
        self.assertEqual((st["lastAttempt"], st["lastResult"]), (tried, "blocked"))
        code, st = self.go("ok", force=True)  # 要求马上更新就不等
        self.assertEqual((st["lastResult"], st["failures"]), ("ok", 0))

    def test_crash_shows_notice_once_and_retries_later(self):
        code, st = self.go("crash")
        self.assertEqual((code, st["lastResult"], st["failures"]), (1, "failed", 1))
        self.assertEqual(self.opened, ["auto-notice.html"])
        self.assertIn("假装崩了", auto.LOG.read_text(encoding="utf-8"))
        tried = st["lastAttempt"]
        code, st = self.go("ok")  # 3 小时内不重试
        self.assertEqual(st["lastAttempt"], tried)
        code, st = self.go("crash", force=True)
        self.assertEqual((st["lastResult"], st["failures"]), ("failed", 2))
        self.assertEqual(self.opened, ["auto-notice.html"])  # 一天内不再弹第二次

    def test_push_failure_is_not_success(self):
        code, st = self.go("pushfail")
        self.assertEqual((code, st["lastResult"], st["lastNote"]), (1, "failed", "推送到 GitHub 没成功"))
        self.assertIsNone(auto.last_success())
        self.assertEqual(self.opened, ["report.html"])

    def test_closed_browser_is_retried_every_hour_without_counting_as_a_failure(self):
        code, st = self.go("nobrowser")
        self.assertEqual((code, st["lastResult"], st.get("failures", 0), st["lastNote"]), (1, "nobrowser", 0, "Ego 浏览器没有开着"))
        self.assertEqual(self.opened, ["report.html"])  # 告诉人一声
        first = st["lastAttempt"]
        import time
        time.sleep(1.1)
        code, st = self.go("nobrowser")  # 下一个小时来检查：不用等 3 小时，直接再试
        self.assertNotEqual(st["lastAttempt"], first)
        self.assertEqual(self.opened, ["report.html"])  # 但一天只打扰一次
        code, st = self.go("ok")  # 浏览器开了
        self.assertEqual((st["lastResult"], st["failures"]), ("ok", 0))

    def test_a_different_kind_of_trouble_gets_its_own_notice(self):
        code, st = self.go("nobrowser")
        self.assertEqual(self.opened, ["report.html"])
        code, st = self.go("blocked")  # 同一天又碰上了验证：这个得本人去过，不能因为早上提醒过别的就不说
        self.assertEqual(st["lastResult"], "blocked")
        self.assertEqual(self.opened, ["report.html", "report.html"])
        code, st = self.go("blocked", force=True)
        self.assertEqual(self.opened, ["report.html", "report.html"])  # 同一种情况一天只提醒一次
        code, st = self.go("ok", force=True)
        self.assertNotIn("told", st)  # 成功以后，提醒过什么都清掉

    def test_someone_elses_unfinished_edit_is_waited_out_without_counting_as_a_failure(self):
        code, st = self.go("waiting")
        self.assertEqual((code, st["lastResult"], st.get("failures", 0)), (1, "waiting", 0))
        self.assertEqual(self.opened, ["report.html"])
        first = st["lastAttempt"]
        import time
        time.sleep(1.1)
        code, st = self.go("ok")  # 下一个小时来检查：那边改完提交了，直接更新，不用等 3 小时
        self.assertNotEqual(st["lastAttempt"], first)
        self.assertEqual(st["lastResult"], "ok")

    def test_manual_update_in_progress_is_left_completely_alone(self):
        import runlock
        lock = runlock.hold(auto.BASE / "run.lock")  # 有人手动双击的更新助手正在跑
        try:
            code, st = self.go("ok")
        finally:
            lock.close()
        self.assertEqual(code, 0)
        self.assertNotIn("lastAttempt", st)  # 不算试过，也不算失败
        self.assertFalse(auto.LOG.exists())  # 日志里一个字都没有：更新助手没有被再叫起来一次
        self.assertFalse(auto.LAST_RUN.exists())
        self.assertEqual(self.opened, [])
        code, st = self.go("ok")  # 那边跑完了：下一个小时照常
        self.assertEqual(st["lastResult"], "ok")

    def test_busy_is_not_a_failure(self):
        code, st = self.go("busy")
        self.assertEqual((code, st["lastResult"], st.get("failures", 0)), (0, "busy", 0))
        self.assertEqual(self.opened, [])
        code, st = self.go("ok")  # 下一次检查马上可以再试
        self.assertEqual(st["lastResult"], "ok")

    def test_hang_is_stopped_and_cleaned_up(self):
        auto.MAX_RUN_MINUTES = 1.5 / 60  # 1.5 秒
        code, st = self.go("hang")
        self.assertEqual((code, st["lastResult"], st["failures"]), (1, "timeout", 1))
        pid = int((auto.BASE / "stub.pid").read_text(encoding="utf-8"))
        self.assertFalse(alive(pid), "卡住的助手应该已经被结束")

    def test_interrupted_run_is_noticed(self):
        auto.save(auto.STATE, {"lastAttempt": auto.stamp(auto.now() - H(1)), "lastResult": "running"})
        code, st = self.go("ok")  # 上次没收尾 → 记成被打断，3 小时内不重试
        self.assertEqual((st["lastResult"], st["failures"]), ("crashed", 1))
        code, st = self.go("ok", force=True)
        self.assertEqual((st["lastResult"], st["failures"]), ("ok", 0))

    def test_network_check_never_blocks_the_update(self):
        auto.online = lambda wait=0: False  # 联网检查说连不上：记一笔，照常试
        code, st = self.go("ok")
        self.assertEqual((code, st["lastResult"]), (0, "ok"))
        self.assertIn("连不上抖音，照常试一次", auto.LOG.read_text(encoding="utf-8"))

    def test_runs_without_a_console_window(self):
        """用 pythonw（定时任务就是这么启动的）跑真的 auto.py，确认没有窗口也能跑完、能留下记录。"""
        import os
        import shutil
        import subprocess
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if not pythonw.exists():
            self.skipTest("这台电脑的 Python 没有 pythonw.exe")
        tools = Path(__file__).resolve().parent
        for name in ("auto.py", "runlock.py"):
            shutil.copy(tools / name, auto.ROOT / "tools" / name)
        patch = auto.ROOT / "tools" / "go.pyw"  # 换掉联网检查，别的原样
        patch.write_text("import os, sys\nsys.stdout = sys.stderr = None\n"  # 定时任务启动的 pythonw 就是这样：没有可以说话的地方
                         "import auto\nauto.online = lambda wait=0: True\n"
                         "os.startfile = lambda path: open(auto.BASE / 'opened.txt', 'a').write(str(path) + '\\n')\n"  # 自测不真的打开浏览器
                         "sys.argv = ['auto.py']\nsys.exit(auto.main())\n", encoding="utf-8")
        env = dict(os.environ, STUB_MODE="blocked")
        r = subprocess.run([str(pythonw), str(patch)], cwd=auto.ROOT, env=env, stdin=subprocess.DEVNULL, timeout=120)
        st = auto.load(auto.STATE)
        self.assertEqual((r.returncode, st.get("lastResult")), (1, "blocked"), auto.LOG.read_text(encoding="utf-8") if auto.LOG.exists() else "没有日志")
        self.assertIn("结束：被抖音的验证拦住了", auto.LOG.read_text(encoding="utf-8"))
        self.assertIn("report.html", (auto.BASE / "opened.txt").read_text())


class Launchers(unittest.TestCase):
    def test_bat_files_are_plain_english(self):
        import build
        self.assertEqual(build.check_launchers(), [])

    def test_scheduled_bat_does_not_wait_for_a_key(self):
        text = (auto.ROOT / "定时更新.bat").read_text(encoding="ascii").lower()
        self.assertNotIn("pause", text)
        self.assertIn("tools\\auto.py", text)

    def test_check_catches_what_broke_the_scheduled_update(self):
        import build
        keep = build.ROOT
        good = b"@echo off\r\nset PYTHONUTF8=1\r\npython tools\\auto.py %* <nul\r\n"
        cases = {  # 文件内容 -> 报出来的话里该有什么（None 是不该报错）
            good: None,
            "@echo off\r\nrem 定时任务用的。\r\npython tools\\auto.py <nul\r\n".encode("utf-8"): "只能写英文",  # 2026-12 坏掉的原因：注释里的中文
            b"\xef\xbb\xbf" + good: "只能写英文",  # 文件开头的 BOM
            good.replace(b"\r\n", b"\n"): "换行",
            good + b"pause\r\n": "等人按键",
            good.replace(b" <nul", b""): "<nul",
            b"@echo off\r\n\"C:\\Program Files\\Python\\python.exe\" tools\\auto.py\r\n": "<nul",
        }
        with tempfile.TemporaryDirectory() as tmp:
            build.ROOT = Path(tmp)
            try:
                for raw, said in cases.items():
                    with self.subTest(said=said, raw=raw[:30]):
                        (build.ROOT / "定时更新.bat").write_bytes(raw)
                        errors = build.check_launchers()
                        if said is None:
                            self.assertEqual(errors, [])
                        else:
                            self.assertTrue(any(said in e for e in errors), errors)
                (build.ROOT / "定时更新.bat").write_bytes(good)
                (build.ROOT / "更新助手.bat").write_bytes(b"@echo off\r\npython tools\\assistant.py %*\r\npause\r\n")
                self.assertEqual(build.check_launchers(), [])  # 双击用的那几个可以 pause：有人在电脑前
            finally:
                build.ROOT = keep


FAKE_EGO = r'''"""假的 ego-browser 命令，只给自测用。真正的浏览器换成 mock.mjs 里那个假的，脚本交给 node 去跑。"""
import os, subprocess, sys, time
from pathlib import Path
here = Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\n")
mode = (here / "mode.txt").read_text(encoding="utf-8").strip() if (here / "mode.txt").exists() else ""
node = (here / "node.txt").read_text(encoding="utf-8").strip()
if mode == "admin":
    print("ego lite closed the connection because ego-browser is running as administrator. Run ego-browser from a terminal that is not elevated.")
    sys.exit(1)
if mode == "down":
    print("Failed to connect to ego_cli bootstrap")
    sys.exit(1)
if mode == "silent":
    sys.exit(0)
if "-e" in args:  # 开始前问一声在不在
    asked = (here / "calls.log").read_text(encoding="utf-8").count(" -e ")
    if mode == "waking" and asked < 3:  # 刚被叫起来，头两次还没准备好
        print("Agent note: ego-browser cannot connect to the ego_cli bootstrap")
        sys.exit(1)
    if mode == "sleepy":
        time.sleep(8)
    sys.exit(subprocess.run([node, "-e", args[args.index("-e") + 1]]).returncode)
if mode == "down-later":  # 问的时候在，真要用的时候连不上
    print("Failed to connect to ego_cli bootstrap")
    sys.exit(1)
if mode == "stuck":  # 命令自己卡死，连时限都不管
    with open(here / "stuck.pids", "a", encoding="utf-8") as f:
        f.write(str(os.getpid()) + "\n")
    time.sleep(120)
limit = int(args[args.index("--timeout-ms") + 1]) / 1000
script = (here / "mock.mjs").read_bytes() + b"\n" + sys.stdin.buffer.read()
proc = subprocess.Popen([node, "--input-type=module", "-"], stdin=subprocess.PIPE,
                        env=dict(os.environ, MOCK_STATE=str(here / "mock.json")))
proc.stdin.write(script)
proc.stdin.close()
try:
    code = proc.wait(timeout=limit)
except subprocess.TimeoutExpired:  # 真的 Ego 也是这样：到了时限就把脚本停掉，报 EGO_DEADLINE
    proc.kill()
    proc.wait()
    print("Error: EGO_DEADLINE: the script ran past its timeout", flush=True)
    code = 1
sys.exit(code)
'''

MOCK_BROWSER = r'''
// 假的 Ego 浏览器环境，只给自测用。状态记在 MOCK_STATE 指的那个文件里，这样每一段（每段都是一个新的 node 进程）接得上。
// 网址里的记号：bad 页面永远加载不出内容；verify 是验证页面；toverify 打开时被带到验证页面；hang 打开时真的卡死；
// slow 打开要五分钟；nocommit 打开超时、页面没换；stale 说是打开了、其实没换；latecommit 超时但页面已经换了；
// takeover 打开时你接管了任务。
// 合集网址（/collection/编号）和真的抖音一样：打开后跳到第一集的播放页（/video/…），页面源码里带着合集编号。
// 编号里的记号：gone 合集删掉了（不跳，写着视频不存在，旁边还推荐着别的「第 N 集」）；empty 不跳、什么都没有；
// other 跳到了一个不相干的播放页；related 页面上只有「相关推荐」那一栏写着「第 N 集」，没有合集自己的那一列；
// notfound 已经被带到「视频不存在」之后的精选页；feed 被带到了精选里一个不相干的视频上（上面也列着「第 N 集」）；
// swap 一开始是对的，点「加载更多」的时候页面被带走了；more3 要点三次「加载更多」才列全（一共 12 集）；
// long 怎么点都点不完；morepop 点了一下「加载更多」验证就跳出来了。
// 作者主页网址里的 scrollpop：往下翻的时候验证跳出来了。新剧视频网址里的 drift：等着的时候页面被带到了别处；
// deadcol：这位作者的合集已经删了。
// 状态里 sticky 为真时浏览器卡在当前页面上，哪儿也去不了。
{
  const mfs = await import("node:fs");
  const FILE = process.env.MOCK_STATE;
  let st = { space: null, passed: false, healed: false, broken: false, log: [] };
  try { st = Object.assign(st, JSON.parse(mfs.readFileSync(FILE, "utf8"))); } catch { /* 第一次用 */ }
  const save = () => mfs.writeFileSync(FILE, JSON.stringify(st, null, 1), "utf8");
  const note = (line) => { st.log.push(line); save(); };
  let vnow = 1.7e12;
  Date.now = () => vnow;  // 假的时钟：等待不花真的时间
  const PAUSED = "Control of this task space is with the user, either through task.handOff() or a takeover in the browser, so browser commands are paused";
  const GONE = "This task space is no longer assigned to the agent";
  const guard = () => {
    if (!st.space || st.space.ownership === "user") throw new Error(GONE);
    if (st.space.ownership === "agentDelegatedToUser") throw new Error(PAUSED);
  };
  const timeout = (committed) => Object.assign(new Error("Timeout 20000ms exceeded"), { name: "PageNavigationTimeoutError", committed });
  const makePage = (tab) => ({
    goto: async (u) => {
      guard();
      note("goto " + u);
      if (tab.popup && !st.passed) throw new Error("mock: 验证已经跳出来了，不能离开这个页面");
      if (/hang/.test(u)) await new Promise((r) => setTimeout(r, 1e9));
      if (/takeover/.test(u)) { st.space.ownership = "agentDelegatedToUser"; save(); throw new Error(PAUSED); }
      if (/slow/.test(u)) vnow += 300000;
      if (/nocommit/.test(u)) throw timeout(false);
      if (/stale/.test(u) || st.sticky) return;
      const col = (u.match(/\/collection\/([\w-]+)/) || [])[1] || "";
      tab.url = /toverify/.test(u) ? "https://www.douyin.com/verify-redirect"
        : /notfound/.test(col) ? "https://www.douyin.com/jingxuan?previous_page=web_video_404_link&modal_id=1"
        : /feed/.test(col) ? "https://www.douyin.com/jingxuan?modal_id=1"
        : col && !/gone|empty/.test(col) ? "https://www.douyin.com/video/6641300000000000001" : u;
      tab.from = u;                          // 当初要打开的网址（跳转以后，页面的表现还是看它）
      tab.html = /other/.test(col) ? "" : col;  // 页面源码里带着的合集编号
      tab.looks = 0;
      tab.clicks = 0;      // 「加载更多」点了几次
      tab.popup = false;   // 页面上有没有跳出验证
      save();
      if (/latecommit/.test(u)) throw timeout(true);
    },
    waitForTimeout: async (ms) => {
      vnow += ms;
      if (/restpop/.test(tab.from || "") && ms >= 3500 && ms < 5000) { tab.popup = true; save(); }  // 读完一部、歇一会儿的时候跳出验证
      if (/colspop/.test(tab.from || "") && tab.head) { tab.popup = true; save(); }  // 等合集列表的那几秒里跳出验证
    },
    evaluate: async (fn, arg) => {
      guard();
      const src = String(fn);
      if (/drift/.test(tab.from || "") && src.includes('a[href*="/user/"]')) { tab.url = "https://www.douyin.com/jingxuan?modal_id=9"; save(); }
      const url = tab.url || "", key = url + " " + (tab.from || "");
      if (src.includes("粉丝") && /showSubTab/.test(url)) { tab.head = true; save(); }
      const good = !(/bad/.test(key) && !st.healed) && !(/verify/.test(url) && !st.passed) && !/empty/.test(key) && url !== "about:blank";
      const mix = src.includes('[data-e2e="aweme-mix"] a[href');  // 只在合集自己那一列里找集数的那几句
      const mine = url.includes(arg) || (/\/video\/\d+/.test(url) && (tab.html || "").includes(arg));
      const own = good && !/related/.test(key);  // 合集自己那一列里有没有集数
      if (src.includes("你要观看的视频不存在")) {  // 看一眼合集页现在是什么情况
        if (!mix) throw new Error("mock: 集数必须只在合集自己那一列（aweme-mix）里找");
        return { href: url, here: url.includes(arg), mine, gone: /gone/.test(url) || /video_404/.test(url), eps: own, elsewhere: good };
      }
      if (src.includes("点击加载更多")) {  // 找「点击加载更多」这个按钮；arg 为真才真的点下去
        if (tab.popup && !st.passed) throw new Error("mock: 验证已经跳出来了，不能再在页面上找按钮、点按钮");
        if (/swap/.test(key)) { tab.url = "https://www.douyin.com/video/6641300000000000777"; tab.html = ""; save(); return false; }
        if (/lagmore/.test(key)) {  // 按钮点一下就不见了，过五秒下一批才加载出来
          if (tab.until && vnow < tab.until) return false;
          if ((tab.clicks || 0) >= 3) return false;
          if (arg) { tab.clicks = (tab.clicks || 0) + 1; tab.until = vnow + 5000; save(); }
          return true;
        }
        const more = /long/.test(key) || (/more3/.test(key) && (tab.clicks || 0) < 3) || (/morepop/.test(key) && !tab.clicks);
        if (more && arg) { tab.clicks = (tab.clicks || 0) + 1; if (/morepop/.test(key)) tab.popup = true; save(); }
        return more;
      }
      if (src.includes("seen.add(href)")) {  // 读合集里的每一集
        if (!mix) throw new Error("mock: 集数必须只在合集自己那一列（aweme-mix）里读");
        const count = 3 + 3 * (tab.clicks || 0);
        return { mine, eps: own ? Array.from({ length: count }, (_, i) => i + 1).map((n) => ({ n, title: "第" + n + "回", href: "https://www.douyin.com/video/664130000000000000" + n, extra: "1.2万" })) : [] };
      }
      if (src.includes("new Set([...document") && src.includes(".size")) return 3 + 3 * (tab.clicks || 0) - (tab.until && vnow < tab.until ? 3 : 0);
      if (src.replace(/\s/g, "") === "()=>location.href") return url;
      if (src.includes("captcha")) return (/verify/.test(url) || !!tab.popup) && !st.passed;
      if (src.includes("scrollTo") && tab.popup && !st.passed) { note("scrolled on top of a verification"); }
      if (src.includes("scrollTo")) { if (/scrollpop/.test(key)) { tab.popup = true; save(); } return undefined; }
      if (src.includes("head:")) return { head: "某作者 | 关注 | 12 | 粉丝 | 34.5万 | 获赞 | 100万", cols: st.cols ? st.cols : /newauthor/.test(url) ? [{ href: "https://www.douyin.com/collection/7777" + (/deadcol/.test(url) ? "gone" : ""), text: "《新剧甲》 12.3万播放" }] : [] };
      if (src.includes('endsWith("/self")')) return "https://www.douyin.com/user/newauthor" + (/deadcol/.test(key) ? "deadcol" : "");
      if (src.includes("seen.add(h)")) {
        if (!good) return [];
        if (url.includes("/search/")) return [{ href: "https://www.douyin.com/video/6641300000000000009", text: "12:34 25.3万 《新剧甲》第一集 #AI短剧 @新作者 3天前" }];
        return [{ href: "https://www.douyin.com/video/6641300000000000001", text: "1.2万 第1集 开始" }];
      }
      return good;  // 页面上有没有内容
    },
    close: async () => { guard(); st.space.tabs = st.space.tabs.filter((t) => t !== tab); note("close " + tab.label); },
  });
  const makeTask = () => ({
    tabs: async () => { guard(); return st.space.tabs.map((t) => ({ label: t.label, page: makePage(t), url: t.url || "", openedBy: t.openedBy })); },
    page: (label) => { const t = st.space.tabs.find((x) => x.label === label); if (!t) throw new Error("page " + label + " was closed"); return makePage(t); },
    newPage: async () => { guard(); st.space.made = (st.space.made || 0) + 1; const t = { label: "p" + st.space.made, openedBy: "agent", url: "" }; st.space.tabs.push(t); note("newPage " + t.label); return makePage(t); },
    finish: async (opt) => { guard(); note("finish " + JSON.stringify(opt)); st.space = null; save(); },
    handOff: async () => {
      if (st.dieOnHandOff) process.exit(1);
      if (st.hangOnHandOff) await new Promise((r) => setTimeout(r, 1e9));
      guard(); st.space.ownership = "agentDelegatedToUser"; note("handOff"); },
  });
  const need = (own) => { if (!st.space || st.space.ownership !== own) throw new Error("task space is not " + own); };
  globalThis.listTaskSpaces = async () => {
    if (st.broken) throw new Error("boom: 浏览器说不出话");
    return st.space ? [{ id: st.space.id, name: st.space.name, ownership: st.space.ownership }] : [];
  };
  globalThis.createTaskSpace = async (name) => {  // 真的 Ego 也是这样：新建的任务自带一个标签页 p1
    st.space = { id: "ts1", name, ownership: "agent", tabs: [{ label: "p1", openedBy: "agent", url: "" }], made: 1 };
    note("create");
    return makeTask();
  };
  globalThis.useTaskSpace = async () => { need("agent"); note("use"); return makeTask(); };
  globalThis.claimTaskSpace = async () => { need("user"); st.space.ownership = "agent"; note("claim"); return makeTask(); };
  globalThis.takeOverTaskSpace = async () => { need("agentDelegatedToUser"); st.space.ownership = "agent"; note("takeOver"); return makeTask(); };
}
'''

SPACE = "剧探 更新助手"


class FakeBrowser:
    """假的 ego-browser 命令，加上它背后那个假的浏览器。放在 root/bin 里。"""

    def __init__(self, root: Path):
        import shutil
        self.bin = root / "bin"
        self.bin.mkdir()
        (self.bin / "fake_ego.py").write_text(FAKE_EGO, encoding="utf-8")
        (self.bin / "mock.mjs").write_text(MOCK_BROWSER, encoding="utf-8")
        (self.bin / "node.txt").write_text(shutil.which("node") or "", encoding="utf-8")
        if sys.platform == "win32":
            self.exe = self.bin / "ego-browser.cmd"
            self.exe.write_text(f'@"{sys.executable}" "{self.bin / "fake_ego.py"}" %*\r\n', encoding="mbcs", newline="")
        else:
            self.exe = self.bin / "ego-browser"
            self.exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{self.bin / "fake_ego.py"}" "$@"\n', encoding="utf-8")
            self.exe.chmod(0o755)
        self.real_which = shutil.which
        shutil.which = lambda name, *a, **k: str(self.exe) if name == "ego-browser" else self.real_which(name, *a, **k)

    def close(self):
        import shutil
        shutil.which = self.real_which

    def mode(self, text: str):
        (self.bin / "mode.txt").write_text(text, encoding="utf-8")

    def state(self) -> dict:
        f = self.bin / "mock.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"space": None, "log": []}

    def set(self, **kw):
        st = self.state()
        st.update(kw)
        (self.bin / "mock.json").write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")

    def space(self, ownership: str, tabs=None):
        """浏览器里已经有一个「剧探 更新助手」的任务。"""
        tabs = [{"label": "p1", "openedBy": "agent", "url": ""}] if tabs is None else tabs
        self.set(space={"id": "ts1", "name": SPACE, "ownership": ownership, "tabs": tabs, "made": 5})

    def log(self) -> list[str]:
        return self.state().get("log", [])

    def calls(self) -> list[str]:
        f = self.bin / "calls.log"
        return f.read_text(encoding="utf-8").splitlines() if f.exists() else []

    def sessions(self) -> list[str]:
        return [c for c in self.calls() if "--session" in c]


def drama_jobs(kinds, queries=(), cands=()):
    """每个 kind 一部剧，kind 会出现在作者主页的网址里（见 MOCK_BROWSER 开头的说明）。单数的那几部有合集。
    col 开头的几种：主页正常，毛病出在合集页上——colgone 合集删掉了；colempty 合集页上什么都没有；
    colbad 跳到了播放页、但一直加载不出来；colother 跳到了一个不相干的播放页。"""
    rows = []
    for i, kind in enumerate(kinds, 1):
        user = "ok" if kind.startswith("col") else kind
        col = f"https://www.douyin.com/collection/77{i}" + (kind[3:] if kind.startswith("col") else "")
        rows.append({"id": f"d{i}", "title": f"第 {i} 部", "profile": f"https://www.douyin.com/user/{user}{i}",
                     "col": col if i % 2 or kind.startswith("col") else ""})
    return {"dramas": rows, "queries": list(queries), "cands": list(cands)}


@unittest.skipUnless(__import__("shutil").which("node"), "这台电脑没有 node")
class Browser(unittest.TestCase):
    """读页面的整条路：assistant.run_browser 一段一段地叫 ego-browser 去跑 assistant_read.mjs。
    ego-browser 和浏览器都是假的，不联网；等待用的是假时钟，不花真的时间。"""

    KNOBS = ("SESSION_MS", "CHUNK_BUDGET_MS", "JOB_MS", "GRACE_SECONDS", "STRIKE_WAIT_SECONDS", "TAIL_SECONDS", "READY_SECONDS", "READY_WAIT_SECONDS")

    def setUp(self):
        import assistant
        self.a = assistant
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fake = FakeBrowser(self.root)
        self.work = self.root / "work"
        self.work.mkdir()
        self.keep = {k: getattr(assistant, k) for k in self.KNOBS}
        assistant.STRIKE_WAIT_SECONDS, assistant.TAIL_SECONDS, assistant.READY_WAIT_SECONDS = 0, 0.1, 0

    def tearDown(self):
        self.fake.close()
        for k, v in self.keep.items():
            setattr(self.a, k, v)
        self.tmp.cleanup()

    def browse(self, jobs, **kw):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            state, text = self.a.run_browser(self.work, jobs, **kw)
        return state, text, out.getvalue()

    def outs(self, sub="out") -> dict:
        return {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in (self.work / sub).glob("*.json")}

    def gotos(self, part: str) -> int:
        return sum(1 for line in self.fake.log() if line.startswith("goto ") and part in line)

    # ---- 正常读完

    def test_reads_everything_a_few_at_a_time(self):
        self.a.CHUNK_BUDGET_MS = 30_000
        state, text, printed = self.browse(drama_jobs(["ok"] * 6, queries=["AI短剧"]))
        self.assertEqual((state, text), ("ok", ""), printed)
        outs = self.outs()
        self.assertEqual(sorted(outs), ["d1", "d2", "d3", "d4", "d5", "d6"])
        self.assertFalse(any(o.get("error") for o in outs.values()), outs)
        self.assertEqual([e["n"] for e in outs["d1"]["eps"]], [1, 2, 3])  # 有合集的读了合集
        self.assertNotIn("eps", outs["d2"])  # 没合集的只读主页作品
        self.assertIn("粉丝", outs["d2"]["profile"]["head"])
        self.assertIn("新剧甲", self.outs("search")["1"]["vids"][0]["text"])
        sessions = self.fake.sessions()
        self.assertGreaterEqual(len(sessions), 3, sessions)  # 分成了好几段
        self.assertEqual(len(set(sessions)), len(sessions))  # 每一段用一个新的名字
        self.assertTrue(all("--timeout-ms 600000" in c and "--session dramascout-" in c for c in sessions), sessions)
        self.assertIn("[1/6] 第 1 部：读好了，合集里 3 条", printed)  # 进度一条一条显示出来
        self.assertIn("[6/6] 第 6 部：读好了", printed)
        self.assertIn("搜索 1/1「AI短剧」：1 条结果", printed)
        self.assertIsNone(self.fake.state()["space"])  # 都读完了：浏览器里的任务已经结束，标签页也关了
        self.assertIn('finish {"keep":[]}', self.fake.log())
        self.assertEqual(self.fake.log().count("create"), 1)  # 几段用的是同一个任务、同一个标签页
        self.assertNotIn("newPage", " ".join(self.fake.log()))
        self.assertFalse((self.work / "current.json").exists())
        went = [line[5:] for line in self.fake.log() if line.startswith("goto ")]
        self.assertGreater(len(went), 20)
        for before, page in zip([""] + went, went):  # 每打开一个页面之前，都先回到了空白页
            if page != "about:blank":
                self.assertEqual(before, "about:blank", page)

    def test_finish_false_keeps_the_task_for_the_next_step(self):
        state, _, _ = self.browse(drama_jobs(["ok", "ok"]), finish=False)
        self.assertEqual(state, "ok")
        self.assertEqual(self.fake.state()["space"]["ownership"], "agent")  # 任务留着，等核对完新剧再结束
        state, _, _ = self.browse({"cands": []})  # 没有新剧要核对：只把任务结束掉
        self.assertEqual(state, "ok")
        self.assertIsNone(self.fake.state()["space"])

    def test_nothing_to_do_touches_nothing(self):
        self.assertEqual(self.browse({"dramas": []}, finish=False)[0], "ok")
        self.assertEqual(self.fake.calls(), [])  # 没有要读的、也不用收尾：连 ego-browser 都不叫
        self.assertEqual(self.browse({"cands": []})[0], "ok")
        self.assertNotIn("create", self.fake.log())  # 浏览器里没有留下的任务：不会为了「结束」特地开一个

    def test_candidates_are_checked(self):
        cand = {"id": "6641300000000000009", "video": "https://www.douyin.com/video/6641300000000000009",
                "text": "《新剧甲》第一集 #AI短剧", "author": "新作者", "likes": 253000}
        state, _, printed = self.browse({"cands": [cand]})
        self.assertEqual(state, "ok", printed)
        got = self.outs("cand")["6641300000000000009"]
        self.assertEqual(got["profileUrl"], "https://www.douyin.com/user/newauthor")
        self.assertEqual(got["col"]["name"], "新剧甲")
        self.assertEqual(len(got["eps"]), 3)
        self.assertIn("核对新剧 1/1 新作者：新剧甲", printed)

    # ---- 个别页面读不成

    def test_scattered_failures_do_not_stop_the_run(self):
        state, _, printed = self.browse(drama_jobs(["bad"] * 4 + ["ok"] + ["bad"] * 4 + ["ok"]))
        self.assertEqual(state, "ok", printed)
        outs = self.outs()
        self.assertEqual(len(outs), 10)
        self.assertEqual(sorted(k for k, o in outs.items() if not o.get("error")), ["d10", "d5"])
        self.assertEqual(outs["d1"]["error"], "作者主页没加载出来")
        self.assertIn("[1/10] 第 1 部：没读成（作者主页没加载出来）", printed)

    def test_gives_up_after_five_failures_in_a_row_even_across_chunks(self):
        self.a.CHUNK_BUDGET_MS = 30_000  # 一段只够读一部读不出来的
        state, text, printed = self.browse(drama_jobs(["ok"] + ["bad"] * 5 + ["ok", "ok"], queries=["AI短剧"]), finish=False)
        self.assertEqual(state, "giveup", printed)
        self.assertIn("连续 5 个页面都没打开", text)
        self.assertIn("先停下了", text)
        self.assertEqual(sorted(self.outs()), ["d1", "d2", "d3", "d4", "d5", "d6"])  # 第 6 部之后不再读
        self.assertEqual(self.outs("search"), {})
        self.assertGreaterEqual(len(self.fake.sessions()), 5)  # 确实跨了好几段，「连续几个」是接着数的
        self.assertEqual(self.fake.state()["space"]["ownership"], "agent")  # 浏览器里的任务留着，下次接着用

    def test_deleted_collection_falls_back_to_the_profile(self):
        # 合集删掉了：页面写着「视频不存在」，旁边还推荐着别的片子的「第 N 集」——不能把那些当成这部剧的
        state, _, printed = self.browse(drama_jobs(["colgone"]))
        self.assertEqual(state, "ok", printed)
        out = self.outs()["d1"]
        self.assertTrue(out["colGone"])
        self.assertNotIn("error", out)
        self.assertNotIn("eps", out)
        self.assertIn("合集打不开，按主页作品算", printed)
        self.assertEqual(self.gotos("/collection/771gone"), 1)  # 页面明说没了，不用再试第二遍

    def test_collection_whose_page_was_already_taken_to_the_not_found_feed_is_dead(self):
        # 抖音在「视频不存在」之后会把页面带到精选里去；网址里还留着 404 的记号时，也认得出这是合集没了
        state, _, printed = self.browse(drama_jobs(["colnotfound"]))
        self.assertEqual(state, "ok", printed)
        out = self.outs()["d1"]
        self.assertTrue(out.get("colGone"), out)
        self.assertNotIn("eps", out)

    def test_unrelated_video_the_page_was_taken_to_is_never_read(self):
        # 被带到了精选里一个不相干的视频上，它旁边也列着「第 N 集」：一集都不能算在这部剧头上，也不能说合集没了
        state, _, printed = self.browse(drama_jobs(["colfeed"]))
        self.assertEqual(state, "ok", printed)
        out = self.outs()["d1"]
        self.assertIn("被带到了别的页面", out["error"])
        self.assertNotIn("eps", out)
        self.assertNotIn("colGone", out)

    def test_page_taken_away_while_loading_more_is_thrown_away(self):
        state, _, printed = self.browse(drama_jobs(["colswap"]))
        self.assertEqual(state, "ok", printed)
        out = self.outs()["d1"]
        self.assertEqual(out["error"], "打开的不是这个合集的页面")
        self.assertNotIn("eps", out)

    def test_collection_page_with_nothing_on_it_is_not_called_dead(self):
        # 页面空着（没加载出来、网不好）不等于合集没了：试两次都不行，只算这部剧这次没读成
        state, _, printed = self.browse(drama_jobs(["colempty"]))
        self.assertEqual(state, "ok", printed)
        out = self.outs()["d1"]
        self.assertEqual(out["error"], "合集页没加载出来")
        self.assertNotIn("colGone", out)
        self.assertNotIn("eps", out)
        self.assertEqual(self.gotos("/collection/771empty"), 2)

    def test_collection_that_only_failed_to_load_is_not_called_dead(self):
        # 跳到了播放页、但这次没加载出来：只算这部剧没读成，下次再读。不能说人家的合集失效了
        state, _, printed = self.browse(drama_jobs(["colbad", "ok"]))
        self.assertEqual(state, "ok", printed)
        outs = self.outs()
        self.assertEqual(outs["d1"]["error"], "合集页没加载出来")
        self.assertNotIn("colGone", outs["d1"])
        self.assertNotIn("eps", outs["d1"])
        self.assertEqual(self.gotos("/collection/771bad"), 2)
        self.assertNotIn("error", outs["d2"])

    def test_episode_links_outside_the_collections_own_list_are_ignored(self):
        # 页面上只有「相关推荐」那一栏里别的片子写着「第 N 集」：那不是这部剧的，一集都不能算
        state, _, printed = self.browse(drama_jobs(["colrelated"]))
        self.assertEqual(state, "ok", printed)
        out = self.outs()["d1"]
        self.assertIn("没找到合集自己的那一列", out["error"])
        self.assertNotIn("eps", out)
        self.assertNotIn("colGone", out)

    def test_some_other_page_is_never_read_as_the_collection(self):
        # 被带到了一个不相干的播放页（页面里没有这个合集的编号）：上面列的集数不能算在这部剧头上
        state, _, printed = self.browse(drama_jobs(["colother"]))
        self.assertEqual(state, "ok", printed)
        out = self.outs()["d1"]
        self.assertEqual(out["error"], "打开的不是这个合集的页面")
        self.assertNotIn("eps", out)
        self.assertNotIn("colGone", out)

    def test_browser_that_cannot_leave_a_page_reads_nothing(self):
        # 浏览器卡在上一个页面上（上面还是别的剧的内容）：一个字都不能读，连着几个都这样就停
        self.fake.space("agent", [{"label": "p1", "openedBy": "agent", "url": "https://www.douyin.com/user/ok99"}])
        self.fake.set(sticky=True)
        state, text, printed = self.browse(drama_jobs(["ok"] * 7))
        self.assertEqual(state, "giveup", printed)
        outs = self.outs()
        self.assertEqual(len(outs), 5)
        self.assertTrue(all("浏览器离不开上一个页面" in o["error"] and "profile" not in o for o in outs.values()), outs)

    def test_page_that_never_arrives_is_a_failure_not_a_wrong_read(self):
        # 第 2 部的页面没打开，浏览器还停在第 1 部的页面上：必须记成没读成，不能把第 1 部的内容当成第 2 部的
        for kind in ("nocommit", "stale"):
            with self.subTest(kind):
                for f in (self.work / "out").glob("*.json"):
                    f.unlink()
                state, _, printed = self.browse(drama_jobs(["ok", kind, "ok"]))
                self.assertEqual(state, "ok", printed)
                outs = self.outs()
                self.assertTrue(outs["d2"].get("error"), outs["d2"])
                self.assertNotIn("profile", outs["d2"])
                self.assertFalse(outs["d1"].get("error") or outs["d3"].get("error"))

    def test_slow_load_that_did_switch_pages_is_still_read(self):
        state, _, printed = self.browse(drama_jobs(["latecommit"]))
        self.assertEqual(state, "ok", printed)
        self.assertNotIn("error", self.outs()["d1"])

    def test_very_slow_one_is_cut_off_and_not_retried(self):
        state, _, printed = self.browse(drama_jobs(["slow", "ok"]))
        self.assertEqual(state, "ok", printed)
        outs = self.outs()
        self.assertTrue(outs["d1"].get("error"))
        self.assertNotIn("error", outs["d2"])
        self.assertEqual(self.gotos("/user/slow1"), 1)  # 已经超时的那一部，不再重试第二遍
        self.assertEqual(len(self.fake.sessions()), 2)  # 这一段的时间被它用完了，下一部留到下一段

    def test_search_without_results_is_an_error_but_not_fatal(self):
        state, _, printed = self.browse(drama_jobs(["ok"], queries=["bad words", "AI短剧"]))
        self.assertEqual(state, "ok", printed)
        found = self.outs("search")
        self.assertEqual(found["1"]["error"], "搜索结果没加载出来")
        self.assertEqual(len(found["2"]["vids"]), 1)

    def test_same_day_rerun_skips_what_was_read_and_retries_what_failed(self):
        jobs = drama_jobs(["ok", "bad"])
        self.assertEqual(self.browse(jobs)[0], "ok")
        self.assertTrue(self.outs()["d2"].get("error"))
        self.fake.set(healed=True, log=[])  # 第 2 部的页面现在好了
        state, _, printed = self.browse(jobs)
        self.assertEqual(state, "ok", printed)
        self.assertNotIn("error", self.outs()["d2"])
        self.assertEqual(self.gotos("/user/ok1"), 0)  # 读成过的不重读
        self.assertIn("今天已经读好 1 部，接着读剩下的 1 部", printed)

    # ---- 验证、任务在用户手上

    def test_verification_between_two_pages_is_not_walked_away_from(self):
        for kind, where in (("restpop", "打开 https://www.douyin.com/user/ok2?showSubTab=compilation 之前"), ("colspop", "作者主页 https://www.douyin.com/user/colspop1")):
            with self.subTest(kind):
                self.fake.set(space=None, passed=False, log=[])
                jobs = drama_jobs(["x", "ok"])
                jobs["dramas"][0].update(id=kind, profile=f"https://www.douyin.com/user/{kind}1", col="")
                jobs["dramas"][1]["id"] = kind + "-next"
                state, text, printed = self.browse(jobs)
                self.assertEqual(state, "blocked", printed)
                self.assertTrue(text.startswith(where), text)
                self.assertNotIn(kind + "-next", self.outs())
                self.fake.set(passed=True)
                self.assertEqual(self.browse(jobs)[0], "ok")
                (self.work / "prof" / "ok2.json").unlink()

    def test_browser_that_is_still_starting_up_is_given_time(self):
        self.fake.mode("waking")
        state, _, printed = self.browse(drama_jobs(["ok"]))
        self.assertEqual(state, "ok", printed)
        self.assertNotIn("error", self.outs()["d1"])

    def test_no_scrolling_on_top_of_a_verification(self):
        self.browse(drama_jobs(["ok", "scrollpop", "ok"]))
        self.assertNotIn("scrolled on top of a verification", self.fake.log())

    def test_verification_is_remembered_even_if_handing_over_fails(self):
        for how in ("dieOnHandOff", "hangOnHandOff"):
            with self.subTest(how):
                self.fake.set(space=None, log=[], **{"dieOnHandOff": False, "hangOnHandOff": False, how: True})
                self.a.SESSION_MS, self.a.GRACE_SECONDS = 4000, 5  # 交的时候卡死：这一段到时限被停掉
                state, text, printed = self.browse(drama_jobs(["ok", "verify", "ok", "ok"]))
                self.assertEqual(state, "blocked", printed)
                self.assertIn("/user/verify2", text)
                self.assertEqual(self.gotos("/user/ok3"), 0)  # 没有接着往下翻

    def test_searches_that_all_fail_do_not_spoil_the_run(self):
        jobs = drama_jobs(["ok"], queries=[{"q": i, "text": f"bad{i}", "total": 6} for i in range(1, 7)])
        jobs["queries"] = [q["text"] for q in jobs["queries"]]
        state, text, printed = self.browse(jobs)
        self.assertEqual(state, "ok", printed)
        self.assertEqual(sum(1 for o in self.outs("search").values() if o.get("error")), 6)
        self.assertIsNone(self.fake.state()["space"])  # 浏览器里的任务照样收了尾

    def test_slow_loading_collection_is_waited_for(self):
        self.fake.set(cols=[{"href": "https://www.douyin.com/collection/771lagmore/1", "text": "某剧 12.3万 播放 更新至 12 集"}])
        state, _, printed = self.browse(drama_jobs(["collagmore"]))
        self.assertEqual(state, "ok", printed)
        self.assertEqual(len(self.outs()["d1"]["eps"]), 12)

    def test_collection_with_fewer_episodes_than_announced_is_still_accepted(self):
        self.fake.set(cols=[{"href": "https://www.douyin.com/collection/771/1", "text": "某剧 12.3万 播放 更新至 5 集"}])
        state, _, printed = self.browse(drama_jobs(["ok"]))
        self.assertEqual(state, "ok", printed)
        self.assertEqual(len(self.outs()["d1"]["eps"]), 3)  # 作者隐藏了两集：等过了还是三集，就按三集算

    def test_long_collection_is_listed_in_full(self):
        state, _, printed = self.browse(drama_jobs(["colmore3"]))
        self.assertEqual(state, "ok", printed)
        self.assertEqual([e["n"] for e in self.outs()["d1"]["eps"]], list(range(1, 13)))  # 点了三次「加载更多」，12 集都在

    def test_collection_that_never_finishes_listing_is_not_read_by_halves(self):
        # 只读到一半的话，后面那些集会被当成「不在合集里了」：宁可算这部剧这次没读成
        state, _, printed = self.browse(drama_jobs(["collong"]))
        self.assertEqual(state, "ok", printed)
        out = self.outs()["d1"]
        self.assertIn("还没列全", out["error"])
        self.assertNotIn("eps", out)
        self.assertEqual(self.gotos("/collection/771long"), 1)  # 再试一遍也是一样，不重试

    def test_verification_while_loading_more_stops_before_the_next_click(self):
        jobs = drama_jobs(["colmorepop", "ok"])
        state, where, printed = self.browse(jobs)  # 假浏览器里：验证跳出来以后还去找按钮就会报错
        self.assertEqual(state, "blocked", printed)
        self.assertEqual(where, "合集页 https://www.douyin.com/collection/771morepop")
        self.assertEqual(self.outs(), {})
        self.assertEqual(self.fake.state()["space"]["ownership"], "agentDelegatedToUser")
        self.fake.set(passed=True)  # 用户过了验证
        state, _, printed = self.browse(jobs)
        self.assertEqual(state, "ok", printed)
        self.assertFalse(any(o.get("error") for o in self.outs().values()))

    def test_verification_on_a_page_that_says_gone_is_verification(self):
        # 被验证拦住的时候，页面上写什么都不作数：不能据此说人家的合集没了
        state, where, printed = self.browse(drama_jobs(["colgoneverify", "ok"]))
        self.assertEqual(state, "blocked", printed)
        self.assertEqual(where, "合集页 https://www.douyin.com/collection/771goneverify")
        self.assertEqual(self.outs(), {})  # 没有留下「合集打不开了」的记录

    def test_verification_that_pops_up_while_scrolling_is_noticed(self):
        state, where, printed = self.browse(drama_jobs(["ok", "scrollpop", "ok"]))
        self.assertEqual(state, "blocked", printed)
        self.assertEqual(where, "作者主页 https://www.douyin.com/user/scrollpop2")
        self.assertEqual(sorted(self.outs()), ["d1"])
        self.assertEqual(self.outs("prof").keys(), {"ok1"})  # 被验证盖住的那一页没有存下来

    def test_collection_pages_that_changed_their_look_do_not_count_as_being_offline(self):
        # 页面都打开了，只是找不到合集自己的那一列：是抖音改了页面，不是断网。不能读了五部就停，把后面没毛病的也耽误了
        state, _, printed = self.browse(drama_jobs(["colrelated"] * 6 + ["ok"]))
        self.assertEqual(state, "ok", printed)
        outs = self.outs()
        self.assertTrue(all(outs[f"d{i}"].get("layout") and "合集自己的那一列" in outs[f"d{i}"]["error"] for i in range(1, 7)), outs)
        self.assertNotIn("error", outs["d7"])

    def test_dramas_that_failed_last_time_do_not_count_towards_giving_up(self):
        jobs = drama_jobs(["bad"] * 6 + ["ok"])
        for j in jobs["dramas"][:6]:
            j["shaky"] = True  # 这六部上次就没读成：是它们自己的页面有毛病
        state, _, printed = self.browse(jobs)
        self.assertEqual(state, "ok", printed)
        self.assertEqual(sorted(k for k, o in self.outs().items() if not o.get("error")), ["d7"])

    def test_a_failing_old_acquaintance_in_between_does_not_reset_the_count(self):
        jobs = drama_jobs(["bad"] * 4 + ["bad", "bad", "ok"])
        jobs["dramas"][4]["shaky"] = True
        state, text, printed = self.browse(jobs, finish=False)
        self.assertEqual(state, "giveup", printed)  # 4 部 + （上次就坏的那部不算）+ 1 部 = 连着 5 部
        self.assertEqual(sorted(self.outs()), ["d1", "d2", "d3", "d4", "d5", "d6"])

    def test_profile_read_for_a_collection_is_read_again_deeper_when_it_is_all_there_is(self):
        # 同一位作者的三部剧：有合集的只翻一屏；没合集的全靠主页上的作品，要翻得深，不能拿前面那份浅的凑数
        jobs = {"dramas": [{"id": "d1", "title": "有合集的", "profile": "https://www.douyin.com/user/ok1", "col": "https://www.douyin.com/collection/771"},
                           {"id": "d2", "title": "没合集的", "profile": "https://www.douyin.com/user/ok1", "col": ""},
                           {"id": "d3", "title": "又一部有合集的", "profile": "https://www.douyin.com/user/ok1", "col": "https://www.douyin.com/collection/773"}]}
        state, _, printed = self.browse(jobs)
        self.assertEqual(state, "ok", printed)
        self.assertEqual(self.gotos("/user/ok1"), 4)  # 主页读了两遍（一遍两个页面）：浅的一遍，深的一遍；第三部用深的那份
        self.assertTrue(self.outs("prof")["ok1"]["deep"])
        self.assertTrue(self.outs()["d2"]["profile"]["deep"])

    def test_candidate_whose_video_page_was_taken_elsewhere_is_not_read(self):
        cand = {"id": "6641300000000000009", "video": "https://www.douyin.com/video/6641300000000000009?drift",
                "text": "《新剧甲》第一集 #AI短剧", "author": "新作者", "likes": 253000}
        state, _, printed = self.browse({"cands": [cand]})
        self.assertEqual(state, "ok", printed)
        got = self.outs("cand")["6641300000000000009"]
        self.assertIn("这条视频打不开了", got["error"])
        self.assertNotIn("profileUrl", got)  # 被带去的那个页面上的作者，不是这部剧的作者

    def test_candidate_whose_collection_is_gone_is_marked(self):
        cand = {"id": "6641300000000000009", "video": "https://www.douyin.com/video/6641300000000000009?deadcol",
                "text": "《新剧甲》第一集 #AI短剧", "author": "新作者", "likes": 253000}
        state, _, printed = self.browse({"cands": [cand]})
        self.assertEqual(state, "ok", printed)
        got = self.outs("cand")["6641300000000000009"]
        self.assertTrue(got.get("colGone"), got)
        self.assertNotIn("eps", got)
        self.assertNotIn("error", got)
        self.assertIn("核对新剧 1/1 新作者：合集打不开了", printed)

    def test_verification_stops_and_hands_the_task_to_the_user(self):
        jobs = drama_jobs(["ok", "verify", "ok"])
        state, where, printed = self.browse(jobs)
        self.assertEqual(state, "blocked", printed)
        self.assertEqual(where, "作者主页 https://www.douyin.com/user/verify2")
        self.assertEqual((self.work / "BLOCKED.txt").read_text(encoding="utf-8"), where)
        self.assertEqual(sorted(self.outs()), ["d1"])  # 验证那一部没有留下「读不成」的记录，过了验证会重读
        self.assertEqual(self.fake.state()["space"]["ownership"], "agentDelegatedToUser")  # 任务交到了用户手上
        self.assertFalse((self.work / "current.json").exists())

        # 没人在电脑前（定时更新）：任务在用户手上，就不动它
        self.fake.set(log=[])
        state, _, printed = self.browse(jobs, take_back=False)
        self.assertEqual(state, "user", printed)
        self.assertEqual(self.fake.log(), [])  # 一个页面操作都没做
        self.assertEqual(self.fake.state()["space"]["ownership"], "agentDelegatedToUser")

        # 用户过了验证，自己双击了「更新助手」：接回来，从停下的地方接着读
        self.fake.set(passed=True)
        state, _, printed = self.browse(jobs)
        self.assertEqual(state, "ok", printed)
        self.assertIn("takeOver", self.fake.log())
        outs = self.outs()
        self.assertEqual(sorted(outs), ["d1", "d2", "d3"])
        self.assertFalse(any(o.get("error") for o in outs.values()))
        self.assertEqual(self.gotos("/user/ok1"), 0)
        self.assertFalse((self.work / "BLOCKED.txt").exists())

    def test_redirect_to_a_verification_page_counts_as_verification(self):
        # 被带到别的网址上的验证页面：不能当成「页面没打开」记一笔就算了
        state, where, printed = self.browse(drama_jobs(["ok", "toverify", "ok"]))
        self.assertEqual(state, "blocked", printed)
        self.assertIn("打开 https://www.douyin.com/user/toverify2", where)
        self.assertEqual(sorted(self.outs()), ["d1"])
        self.assertEqual(self.fake.state()["space"]["ownership"], "agentDelegatedToUser")

    def test_finished_task_that_still_has_pages_is_picked_up_again(self):
        # 上次已经结束、只是还留着页面的任务（不是交到用户手上的）：定时运行也可以认领回来接着用，不然会一直卡着
        self.fake.space("user", [{"label": "p2", "openedBy": "unknown", "url": "https://example.com/users-own-page"}])
        state, _, printed = self.browse(drama_jobs(["ok"]), take_back=False)
        self.assertEqual(state, "ok", printed)
        self.assertIn("claim", self.fake.log())
        self.assertNotIn("error", self.outs()["d1"])
        self.assertEqual(self.gotos("users-own-page"), 0)

    def test_user_taking_over_mid_run_stops_at_once(self):
        state, _, printed = self.browse(drama_jobs(["ok", "takeover", "ok"]))
        self.assertEqual(state, "user", printed)
        self.assertEqual(sorted(self.outs()), ["d1"])  # 被打断的那一部不记成读不成，下次重读
        self.assertEqual(self.gotos("/user/ok3"), 0)  # 之后一个页面都不再碰
        self.assertEqual(self.gotos("/user/takeover2"), 1)  # 也不重试

    # ---- 标签页

    def test_reuses_its_own_tab_and_leaves_the_users_tabs_alone(self):
        self.fake.space("agent", [{"label": "p1", "openedBy": "agent", "url": ""}, {"label": "p2", "openedBy": "agent", "url": ""},
                                  {"openedBy": "unknown", "url": "https://example.com/users-own-page"}])
        state, _, printed = self.browse(drama_jobs(["ok"]), finish=False)
        self.assertEqual(state, "ok", printed)
        tabs = self.fake.state()["space"]["tabs"]
        self.assertEqual([t.get("label") for t in tabs], ["p1", None])  # 多开的 p2 关掉了，用户自己的页面没动
        self.assertEqual(tabs[1]["url"], "https://example.com/users-own-page")
        self.assertNotIn("newPage", " ".join(self.fake.log()))

    def test_opens_a_new_tab_when_its_own_was_closed(self):
        self.fake.space("agent", [])  # 自己的标签页被关掉了
        state, _, printed = self.browse(drama_jobs(["ok"]), finish=False)
        self.assertEqual(state, "ok", printed)
        self.assertIn("newPage p6", self.fake.log())

    # ---- 浏览器卡死、连不上

    def test_hang_is_stopped_and_the_stuck_one_is_skipped(self):
        self.a.SESSION_MS = 6000
        state, _, printed = self.browse(drama_jobs(["ok", "hang", "ok"]))
        self.assertEqual(state, "ok", printed)
        outs = self.outs()
        self.assertEqual(outs["d2"]["error"], "读这一个的时候浏览器卡住了")
        self.assertFalse(outs["d1"].get("error") or outs["d3"].get("error"))
        self.assertIn("读「d2」的时候卡住了，先跳过它", printed)
        self.assertEqual(self.gotos("/user/hang2"), 1)

    def test_three_bad_chunks_in_a_row_and_it_stops(self):
        self.fake.mode("down-later")
        state, text, _ = self.browse(drama_jobs(["ok", "ok"]))
        self.assertEqual(state, "error")
        self.assertIn("连不上 Ego 浏览器", text)
        self.assertIn("Failed to connect to ego_cli bootstrap", text)
        self.assertEqual(len(self.fake.sessions()), self.a.MAX_STRIKES)
        self.assertEqual(self.outs(), {})

    def test_script_error_is_reported_in_its_own_words(self):
        self.fake.set(broken=True)
        state, text, _ = self.browse(drama_jobs(["ok"]))
        self.assertEqual(state, "error")
        self.assertIn("boom: 浏览器说不出话", text)

    @unittest.skipUnless(sys.platform == "win32", "用到 Windows 的 tasklist")
    def test_command_that_never_returns_is_stopped(self):
        self.a.SESSION_MS, self.a.GRACE_SECONDS = 1000, 1
        self.fake.mode("stuck")
        state, text, _ = self.browse(drama_jobs(["ok"]))
        self.assertEqual(state, "error")
        self.assertIn("没有回应，已经把它停掉", text)
        pids = [int(x) for x in (self.fake.bin / "stuck.pids").read_text(encoding="utf-8").split()]
        self.assertEqual(len(pids), self.a.MAX_STRIKES)
        self.assertFalse(any(alive(p) for p in pids), "卡住的命令应该都已经被结束")

    def test_browser_that_is_not_there(self):
        for mode, said in (("down", "连不上 Ego 浏览器"), ("admin", "不要右键选「以管理员身份运行」"), ("silent", "什么都没说就退出了")):
            with self.subTest(mode):
                self.fake.mode(mode)
                state, text, _ = self.browse(drama_jobs(["ok"]))
                self.assertEqual(state, "nobrowser")
                self.assertIn(said, text)
        self.assertEqual(self.fake.sessions(), [])  # 问了一声不在，就没有再往下叫
        self.assertEqual(self.outs(), {})

    def test_browser_that_does_not_answer(self):
        self.a.READY_SECONDS = 1
        self.fake.mode("sleepy")
        state, text, _ = self.browse(drama_jobs(["ok"]))
        self.assertEqual(state, "nobrowser")
        self.assertIn("等了 1 秒没有回应", text)

    def test_missing_browser_command(self):
        import shutil
        fake_which = shutil.which
        shutil.which = lambda name, *a, **k: None if name == "ego-browser" else fake_which(name, *a, **k)
        try:
            state, text, _ = self.browse(drama_jobs(["ok"]))
        finally:
            shutil.which = fake_which
        self.assertEqual(state, "nobrowser")
        self.assertIn("没有找到 Ego 浏览器", text)

    # ---- 小零件

    def test_blame_only_writes_inside_its_own_folder(self):
        for sub in ("out", "search", "cand"):
            (self.work / sub).mkdir(exist_ok=True)
        elsewhere = self.root / "elsewhere.json"

        def stuck_on(file, run="r1"):
            (self.work / "current.json").write_text(json.dumps({"run": run, "file": str(file), "stub": {"id": "x"}}), encoding="utf-8")
            return self.a.blame(self.work, "r1", "卡住了")

        self.assertEqual(stuck_on(self.work / "out" / "x.json"), "x")
        self.assertEqual(json.loads((self.work / "out" / "x.json").read_text(encoding="utf-8")), {"id": "x", "error": "卡住了", "run": "r1"})
        self.assertFalse((self.work / "current.json").exists())
        self.assertEqual(stuck_on(elsewhere), "")  # 别的地方的文件：不写
        self.assertEqual(stuck_on(self.work / "out" / ".." / ".." / "elsewhere.json"), "")
        self.assertEqual(stuck_on(self.work / "prof" / "x.json"), "")
        self.assertFalse(elsewhere.exists())
        self.assertEqual(stuck_on(self.work / "out" / "y.json", run="别的一轮"), "")  # 不是这一轮留下的：不算
        self.assertFalse((self.work / "out" / "y.json").exists())
        self.assertEqual(self.a.blame(self.work, "r1", "卡住了"), "")  # 没有正在读的

    def test_remaining(self):
        for sub in ("out", "search", "cand"):
            (self.work / sub).mkdir(exist_ok=True)
        jobs = drama_jobs(["ok"] * 4, queries=["甲", "乙"])
        put = lambda name, data: (self.work / name).write_text(json.dumps(data), encoding="utf-8")  # noqa: E731
        put("out/d1.json", {"id": "d1", "profile": {}})  # 读成了
        put("out/d2.json", {"id": "d2", "error": "没读成", "run": "上一轮"})  # 以前没读成：这一轮再试
        put("out/d3.json", {"id": "d3", "error": "没读成", "run": "r1"})  # 这一轮试过了：不再试
        (self.work / "out" / "d4.json").write_text("{ 写坏了", encoding="utf-8")  # 文件坏了：重读
        put("search/1.json", {"q": "甲", "vids": []})  # 老版本留下的、没有 error 的：算读过
        left = self.a.remaining(self.work, jobs, "r1")
        self.assertEqual([(j["id"], j["n"], j["total"]) for j in left["dramas"]], [("d2", 2, 4), ("d4", 4, 4)])
        self.assertEqual(left["queries"], [{"q": 2, "text": "乙", "total": 2}])
        self.assertEqual(left["cands"], [])

    def test_progress_lines_are_shown_once_and_only_when_complete(self):
        import contextlib
        import io
        log = self.work / "progress.log"
        log.write_bytes("第一行\n第二行写到一半".encode("utf-8"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            seen = self.a.show_progress(log, 0)
            with log.open("ab") as f:
                f.write("，写完了\n".encode("utf-8"))
            seen = self.a.show_progress(log, seen)
            self.assertEqual(self.a.show_progress(log, seen), seen)
            self.assertEqual(self.a.show_progress(self.work / "没有这个文件", 7), 7)
        self.assertEqual(out.getvalue(), "  第一行\n  第二行写到一半，写完了\n")


class Assistant(unittest.TestCase):
    """更新助手从头到尾（assistant.main）。数据用的是临时文件夹里的一份拷贝，不发布、不联网。"""

    def setUp(self):
        import shutil
        import assistant
        import build
        self.a, self.build = assistant, build
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        self.data = self.root / "data" / "dramas.json"
        shutil.copy(build.DATA, self.data)
        if build.DATA.with_name("archive.json").exists():
            shutil.copy(build.DATA.with_name("archive.json"), self.data.with_name("archive.json"))
        self.keep = {k: getattr(assistant, k) for k in ("ROOT", "run_browser", "publish", "rebuild", "STRIKE_WAIT_SECONDS", "TAIL_SECONDS", "READY_WAIT_SECONDS")}
        self.real_data, self.argv = build.DATA, sys.argv
        assistant.ROOT = self.root
        assistant.rebuild = lambda: None  # 不去动真的 feed.xml
        assistant.STRIKE_WAIT_SECONDS, assistant.TAIL_SECONDS, assistant.READY_WAIT_SECONDS = 0, 0.1, 0
        self.fake = None

    def tearDown(self):
        if self.fake:
            self.fake.close()
        for k, v in self.keep.items():
            setattr(self.a, k, v)
        self.build.DATA, sys.argv = self.real_data, self.argv
        self.tmp.cleanup()

    def main(self, *args):
        import contextlib
        import io
        sys.argv = ["assistant.py", "--data", str(self.data), "--no-open", *args]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.a.main()
        return code, out.getvalue()

    def as_the_real_thing(self):
        """让助手把临时文件夹里这份数据当成正式的那份：会写 last-run.json、会走到发布那一步（发布换成假的）。"""
        self.build.DATA = self.data
        self.published = []
        self.a.publish = lambda today: (self.published.append(today), ("same", "数据和网上的一样，不需要发布"))[1]

    def last_run(self) -> dict:
        return json.loads((self.root / "_update" / "last-run.json").read_text(encoding="utf-8"))

    def pretend(self, state, text="", read=0):
        """把读页面那一步换成假的：返回给定的结果，并假装读成了前 read 部（粉丝数变了）。"""
        self.seen_kw = []

        def fake(work, jobs, **kw):
            self.seen_kw.append(kw)
            (work / "out").mkdir(parents=True, exist_ok=True)
            for j in (jobs.get("dramas") or [])[:read]:
                (work / "out" / f"{j['id']}.json").write_text(json.dumps(
                    {"id": j["id"], "profile": {"head": "某作者 | 粉丝 | 98.7万", "cols": [], "works": []}}), encoding="utf-8")
            return (state, text) if jobs.get("dramas") else ("ok", "")
        self.a.run_browser = fake

    def backups(self) -> list:
        return list((self.root / "_update" / "backup").glob("dramas-*.json")) if (self.root / "_update" / "backup").exists() else []

    def test_only_one_run_at_a_time(self):
        lock = runlock.hold(self.root / "_update" / "run.lock")
        before = self.data.read_bytes()
        code, out = self.main("--no-browser", "--no-find-new")
        lock.close()
        self.assertEqual(code, 3)
        self.assertIn("另一个更新正在运行", out)
        self.assertEqual(self.data.read_bytes(), before)
        code, _ = self.main("--no-browser", "--no-find-new")  # 锁放开之后就能跑了
        self.assertEqual(code, 0)

    def test_nothing_read_means_nothing_saved(self):
        before = self.data.read_bytes()
        code, out = self.main("--no-browser", "--no-find-new")
        self.assertEqual(code, 0)
        self.assertIn("这次没有读到新内容，网站数据没有变化", out)
        self.assertEqual(self.data.read_bytes(), before)  # 连「资料更新于」的日期都不动
        self.assertEqual(self.backups(), [])

    def test_changes_are_saved_with_a_backup(self):
        before = self.data.read_bytes()
        self.pretend("ok", read=3)
        code, out = self.main("--no-find-new")
        self.assertEqual(code, 0, out)
        self.assertIn("改动已保存", out)
        db = json.loads(self.data.read_text(encoding="utf-8"))
        self.assertEqual(sum(1 for d in db["dramas"] if (d.get("heat") or {}).get("followers") == 987000), 3)
        self.assertEqual(db["updated"], dt.datetime.now(self.a.TZ).date().isoformat())
        self.assertEqual([b.read_bytes() for b in self.backups()], [before])

    def test_does_not_overwrite_someone_elses_edit(self):
        def someone_edits_meanwhile(work, jobs, **kw):  # 假装读页面的这半个小时里，有人手动改了数据
            db = json.loads(self.data.read_text(encoding="utf-8"))
            db["dramas"][0]["title"] += "（手动改的）"
            self.data.write_text(json.dumps(db, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            return "ok", ""
        self.a.run_browser = someone_edits_meanwhile
        code, out = self.main("--no-find-new")
        self.assertEqual(code, 5)
        self.assertIn("这次没有保存", out)
        self.assertIn("（手动改的）", json.loads(self.data.read_text(encoding="utf-8"))["dramas"][0]["title"])
        self.assertEqual(self.backups(), [])

    def test_unattended_never_takes_the_task_back(self):
        self.pretend("ok")
        self.main("--no-find-new")
        self.assertTrue(all(kw["take_back"] for kw in self.seen_kw), self.seen_kw)  # 有人双击：可以接回来
        self.assertEqual([kw["finish"] for kw in self.seen_kw], [False, True])  # 先读剧，核对完新剧才收尾
        self.pretend("ok")
        self.main("--no-find-new", "--unattended")
        self.assertFalse(any(kw["take_back"] for kw in self.seen_kw), self.seen_kw)  # 定时运行：不接

    def test_how_each_ending_is_reported(self):
        self.as_the_real_thing()
        cases = [("blocked", "作者主页 https://x", 2, "抖音弹出了验证", True),
                 ("user", "", 2, "这个任务在你手上", True),
                 ("nobrowser", "连不上 Ego 浏览器。", 6, "弄好以后再双击一次「更新助手.bat」", False),
                 ("giveup", "连续 5 个页面都没打开，助手先停下了。", 4, "连续 5 个页面都没打开", False),
                 ("error", "Ego 浏览器那边连着几次没有正常回应。", 4, "没有正常回应", False)]
        for state, text, want, said, blocked in cases:
            with self.subTest(state):
                self.pretend(state, text, read=2)
                code, out = self.main("--no-find-new")
                self.assertEqual(code, want, out)
                self.assertIn(said, out)
                last = self.last_run()["last"]
                self.assertEqual((last["ok"], last["blocked"], last["browser"], last["exit"]), (False, blocked, state, want))
                self.assertIn(said, last["note"] + out)
                self.assertNotIn("lastFullSuccess", self.last_run())  # 都不算一次完整的更新
        self.assertEqual(len(self.published), len(cases))  # 读到的那一点照样保存、照样发布
        report = (self.root / "_update" / "report.html").read_text(encoding="utf-8")
        self.assertIn("没有正常回应", report)

    def test_unattended_message_when_the_browser_is_closed(self):
        self.as_the_real_thing()
        self.pretend("nobrowser", "连不上 Ego 浏览器。")
        code, out = self.main("--no-find-new", "--unattended")
        self.assertEqual(code, 6)
        self.assertIn("定时更新一小时内会自己再试", self.last_run()["last"]["note"])

    def test_too_few_read_is_not_a_full_update(self):
        self.as_the_real_thing()
        self.pretend("ok", read=10)  # 50 部里只读成 10 部
        code, out = self.main("--no-find-new")
        self.assertEqual(code, 0, out)
        last = self.last_run()
        self.assertFalse(last["last"]["ok"])
        self.assertIn("只读成了 10 部", last["last"]["note"])
        self.assertNotIn("lastFullSuccess", last)

    def into_git(self):
        """把临时文件夹变成一个 git 仓库，数据提交进去（和真的项目文件夹一样）。"""
        import shutil
        import subprocess
        git = shutil.which("git")
        if not git:
            self.skipTest("这台电脑没有 git")
        for args in (("init", "-b", "main"), ("config", "user.name", "selftest"), ("config", "user.email", "selftest@example.invalid"),
                     ("config", "commit.gpgsign", "false"), ("add", "data"), ("commit", "-m", "first")):
            subprocess.run([git, "-C", str(self.root), *args], check=True, capture_output=True)

    def test_unattended_run_leaves_someone_elses_unfinished_edit_alone(self):
        self.as_the_real_thing()
        self.into_git()
        db = json.loads(self.data.read_text(encoding="utf-8"))
        db["dramas"][0]["title"] += "（改到一半）"  # 有人正在手动改数据，还没提交
        self.data.write_text(json.dumps(db, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        before = self.data.read_bytes()
        self.pretend("ok", read=50)
        code, out = self.main("--no-find-new", "--unattended")
        self.assertEqual(code, 5, out)
        self.assertIn("还没提交的改动", out)
        self.assertEqual(self.seen_kw, [])  # 一个页面都没去读
        self.assertEqual(self.published, [])  # 更没有把半截改动发布出去
        self.assertEqual(self.data.read_bytes(), before)
        last = self.last_run()
        self.assertEqual((last["last"]["ok"], last["last"]["browser"], last["last"]["exit"]), (False, "skipped", 5))
        self.assertNotIn("lastFullSuccess", last)
        self.assertIn("还没提交的改动", (self.root / "_update" / "report.html").read_text(encoding="utf-8"))
        code, out = self.main("--no-find-new")  # 有人在电脑前双击的：照常
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.published), 1)

    def test_its_own_unpublished_save_does_not_block_the_next_unattended_run(self):
        self.as_the_real_thing()  # 这里的「发布」是假的：数据存了，但没有提交
        self.into_git()
        self.pretend("ok", read=50)
        code, out = self.main("--no-find-new", "--unattended")
        self.assertEqual(code, 0, out)
        self.assertIn("改动已保存", out)
        self.pretend("ok", read=50)
        code, out = self.main("--no-find-new", "--unattended")  # data 里有没提交的改动，但那是助手自己上次存的
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.seen_kw), 2)

    def test_broken_notebook_files_do_not_stop_the_update(self):
        base = self.root / "_update"
        today = dt.datetime.now(self.a.TZ).date().isoformat()
        (base / today).mkdir(parents=True)
        (base / "state.json").write_text("{ 写到一半断电了", encoding="utf-8")
        (base / today / "plan.json").write_text("", encoding="utf-8")
        self.pretend("ok", read=3)
        code, out = self.main("--no-find-new")
        self.assertEqual(code, 0, out)
        self.assertIn("改动已保存", out)
        self.assertTrue((base / "state.json.bad").exists())  # 写坏的那份挪到一边留着
        self.assertIsInstance(json.loads((base / "state.json").read_text(encoding="utf-8")), dict)
        self.assertEqual(len(json.loads((base / today / "plan.json").read_text(encoding="utf-8"))), 50)

    def test_data_file_held_by_another_program_changes_nothing_and_can_be_retried(self):
        import library
        self.as_the_real_thing()
        self.into_git()
        self.reads({})
        db_path, ar_path = self.data, self.data.with_name("archive.json")
        before = (db_path.read_bytes(), ar_path.read_bytes())
        real = library.put

        def put(path, content):  # 已下架名单存进去了，在库名单怎么也存不进去
            if path == db_path:
                raise PermissionError(13, "另一个程序正在使用此文件")
            real(path, content)
        library.put = put
        try:
            code, out = self.main("--no-find-new", "--unattended")
        finally:
            library.put = real
        self.assertEqual(code, 4, out)
        self.assertIn("数据还是原来的样子", out)
        self.assertEqual((db_path.read_bytes(), ar_path.read_bytes()), before)  # 两份都是原样，没有只换一份
        self.assertEqual(self.published, [])
        self.assertFalse(self.last_run()["last"]["ok"])
        code, out = self.main("--no-find-new", "--unattended")  # 下一次：没有被当成「别人改到一半」，正常存、正常发布
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.published), 1)

    def test_drama_in_both_lists_is_never_saved_or_published(self):
        self.as_the_real_thing()
        db = json.loads(self.data.read_text(encoding="utf-8"))
        ar_path = self.data.with_name("archive.json")
        ar = json.loads(ar_path.read_text(encoding="utf-8"))
        ar["dramas"].append(dict(db["dramas"][0], removedAt="2026-12-20"))
        ar_path.write_text(json.dumps(ar, ensure_ascii=False), encoding="utf-8")
        before = self.data.read_bytes()
        self.reads({})
        code, out = self.main("--no-find-new")
        self.assertEqual(code, 1, out)
        self.assertIn("同时在「在库」和「已下架」两份名单里", out)
        self.assertEqual((self.data.read_bytes(), self.published), (before, []))

    def reads(self, bad: dict):
        """把读页面那一步换成假的：bad 里的那几部读不成（值是写进结果里的内容），别的都读成。"""
        def fake(work, jobs, **kw):
            if jobs.get("dramas"):
                self.jobs = jobs
            (work / "out").mkdir(parents=True, exist_ok=True)
            for j in jobs.get("dramas") or []:
                body = dict(bad[j["id"]], id=j["id"]) if j["id"] in bad else {"id": j["id"], "profile": {"head": "某作者 | 粉丝 | 98.7万", "cols": [], "works": []}}
                (work / "out" / f"{j['id']}.json").write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
            return "ok", ""
        self.a.run_browser = fake

    def test_drama_that_keeps_failing_is_named_and_marked_for_the_reader(self):
        self.as_the_real_thing()
        self.reads({})
        code, out = self.main("--no-find-new")
        self.assertEqual(code, 0, out)
        self.assertEqual([j for j in self.jobs["dramas"] if j.get("shaky")], [])
        today = dt.datetime.now(self.a.TZ).date().isoformat()
        base = self.root / "_update"
        who = json.loads((base / today / "plan.json").read_text(encoding="utf-8"))[35]
        name = next(j["title"] for j in self.jobs["dramas"] if j["id"] == who)
        state = json.loads((base / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["tried"][who], {"day": today})
        state["tried"][who] = {"day": "2026-12-25", "fails": 1, "why": "作者主页没加载出来"}  # 三天前那次它没读成
        (base / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        self.reads({who: {"error": "作者主页没加载出来"}})
        code, out = self.main("--no-find-new")
        self.assertEqual(code, 0, out)
        self.assertEqual([j["id"] for j in self.jobs["dramas"] if j.get("shaky")], [who])  # 告诉读页面的：这部上次就没读成
        state = json.loads((base / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["tried"][who], {"day": today, "fails": 2, "why": "作者主页没加载出来"})
        report = (base / "report.html").read_text(encoding="utf-8")
        self.assertIn(f"《{name}》已经连着 2 次更新都没读成", report)
        self.assertTrue(self.last_run()["last"]["ok"])  # 一部老毛病不耽误这次算数
        code, out = self.main("--no-find-new")  # 同一天再跑一次：不重复记数
        state = json.loads((base / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["tried"][who]["fails"], 2)
        self.reads({})
        code, out = self.main("--no-find-new")  # 读成了：以前的不算了
        state = json.loads((base / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["tried"][who], {"day": today})

    def test_collection_pages_that_changed_their_look_are_reported_as_such(self):
        self.as_the_real_thing()
        self.reads({})
        self.main("--no-find-new")
        ids = [j["id"] for j in self.jobs["dramas"] if j["col"]][:3]
        self.reads({i: {"error": "合集页上没找到合集自己的那一列（可能是抖音改了页面的样子）", "layout": True} for i in ids})
        code, out = self.main("--no-find-new")
        self.assertEqual(code, 4, out)
        self.assertIn("抖音的合集页好像改版了：这次有 3 部剧", out)
        last = self.last_run()["last"]
        self.assertFalse(last["ok"])
        self.assertIn("请把这句话告诉 Claude", last["note"])

    def test_candidate_whose_collection_is_gone_is_turned_down(self):
        cand = {"id": "6641300000000000009", "video": "https://www.douyin.com/video/6641300000000000009", "text": "《新剧甲》第一集", "author": "新作者", "likes": 253000}
        out = {"profileUrl": "https://www.douyin.com/user/newauthor", "colGone": True, "profile": {"head": "", "cols": [], "works": []},
               "col": {"href": "https://www.douyin.com/collection/7777", "text": "《新剧甲》", "name": "新剧甲"}}
        r = self.a.judge(cand, out, 0, "2026-12-28")
        self.assertEqual(r["why"], "它的合集在抖音上打不开了")
        self.assertEqual(r["url"], cand["video"])  # 报告里给的链接不能是那个打不开的合集

    @unittest.skipUnless(__import__("shutil").which("node"), "这台电脑没有 node")
    def test_whole_update_through_the_fake_browser(self):
        """一次完整的更新：50 部剧、5 个搜索词、核对搜到的新剧，全部经过假的浏览器，一直到写好结果。"""
        self.fake = FakeBrowser(self.root)
        self.as_the_real_thing()
        before = self.data.read_bytes()
        code, out = self.main("--unattended")
        self.assertEqual(code, 0, out)
        last = self.last_run()
        self.assertEqual((last["last"]["ok"], last["last"]["browser"], last["last"]["wanted"], last["last"]["read"]), (True, "ok", 50, 50), out)
        self.assertEqual(last["lastFullSuccess"], last["last"]["finished"])
        self.assertEqual(last["lastFullSuccessStarted"], last["last"]["started"])  # 72 小时从开始的时候算
        self.assertIn("检查了 50 / 50 部剧", out)
        self.assertIn("核对了 1 部搜到的新剧", out)
        self.assertEqual(self.published, [dt.datetime.now(self.a.TZ).date().isoformat()])
        self.assertIsNone(self.fake.state()["space"])  # 浏览器里的任务结束了
        self.assertGreater(len(self.fake.sessions()), 3)
        self.assertNotEqual(self.data.read_bytes(), before)
        self.assertEqual(self.build.check(json.loads(self.data.read_text(encoding="utf-8"))), [])
        self.assertEqual(len(self.backups()), 1)
        state = json.loads((self.root / "_update" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["queryIndex"], state["queryStart"] + 5)  # 今天这组词搜成了，下次换下一组
        self.assertTrue((self.root / "_update" / "report.html").exists())

        # 同一天再跑一次：读过的都不重读，数据不变，不留第二份备份
        calls = len(self.fake.sessions())
        code, out = self.main("--unattended")
        self.assertEqual(code, 0, out)
        self.assertIn("网站数据没有变化", out)
        self.assertEqual(len(self.backups()), 1)
        self.assertLessEqual(len(self.fake.sessions()) - calls, 1)
        self.assertEqual(self.gotos(), 0)

    def gotos(self) -> int:
        """最近这一次运行里打开了几个页面（上一次的记录在 test 里清掉）。"""
        log = self.fake.log()
        last_finish = max((i for i, line in enumerate(log) if line.startswith("finish")), default=-1)
        return sum(1 for line in log[last_finish + 1:] if line.startswith("goto "))

    @unittest.skipUnless(__import__("shutil").which("node"), "这台电脑没有 node")
    def test_browser_closed_changes_nothing_and_keeps_the_search_words(self):
        self.fake = FakeBrowser(self.root)
        self.fake.mode("down")
        self.as_the_real_thing()
        before = self.data.read_bytes()
        code, out = self.main("--unattended")
        self.assertEqual(code, 6, out)
        self.assertEqual(self.data.read_bytes(), before)
        self.assertEqual(self.backups(), [])
        last = self.last_run()["last"]
        self.assertEqual((last["ok"], last["browser"], last["read"]), (False, "nobrowser", 0))
        state = json.loads((self.root / "_update" / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("queryDay", state)  # 一个词都没搜成：下次还从这一组开始，不跳过
        self.fake.mode("")  # 浏览器开了，再来
        code, out = self.main("--unattended")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.last_run()["last"]["ok"])

    @unittest.skipUnless(__import__("shutil").which("node"), "这台电脑没有 node")
    def test_unattended_run_waits_for_the_user_after_a_verification(self):
        self.fake = FakeBrowser(self.root)
        self.fake.space("agentDelegatedToUser")  # 上次遇到验证，任务交给了用户，还没处理
        self.as_the_real_thing()
        code, out = self.main("--unattended")
        self.assertEqual(code, 2, out)
        self.assertIn("这个任务在你手上，助手没有动它", out)
        last = self.last_run()["last"]
        self.assertEqual((last["ok"], last["blocked"], last["browser"]), (False, True, "user"))
        self.assertEqual(self.fake.log(), [])
        code, out = self.main()  # 用户回来双击了「更新助手」
        self.assertEqual(code, 0, out)
        self.assertIn("takeOver", self.fake.log())
        self.assertTrue(self.last_run()["last"]["ok"])


class Publish(unittest.TestCase):
    """发布到 GitHub 的那一步：用临时文件夹里的一个小仓库和一个假的「远端」来试。"""

    def setUp(self):
        import shutil
        import subprocess
        import assistant
        self.a = assistant
        self.git = shutil.which("git")
        if not self.git:
            self.skipTest("这台电脑没有 git")
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root, self.remote = base / "site", base / "remote.git"
        (self.root / "data").mkdir(parents=True)
        (self.root / "data" / "dramas.json").write_text("{}\n", encoding="utf-8")
        (self.root / "other.txt").write_text("别的文件\n", encoding="utf-8")
        subprocess.run([self.git, "init", "--bare", "-b", "main", str(self.remote)], check=True, capture_output=True)
        self.g("init", "-b", "main")
        for k, v in (("user.name", "selftest"), ("user.email", "selftest@example.invalid"), ("core.autocrlf", "false"),
                     ("commit.gpgsign", "false")):
            self.g("config", k, v)
        self.g("add", "-A")
        self.g("commit", "-m", "first")
        self.g("remote", "add", "origin", str(self.remote))
        self.g("push", "-u", "origin", "main")
        self.keep = assistant.ROOT
        assistant.ROOT = self.root

    def tearDown(self):
        if getattr(self, "tmp", None):
            self.a.ROOT = self.keep
            self.tmp.cleanup()

    def g(self, *args, cwd=None):
        import subprocess
        r = subprocess.run([self.git, *args], cwd=cwd or self.root, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise AssertionError(f"git {args} 失败：{r.stderr}")
        return r.stdout.strip()

    def change_data(self, text):
        (self.root / "data" / "dramas.json").write_text(text, encoding="utf-8")

    def test_nothing_to_publish(self):
        self.assertEqual(self.a.publish("2026-12-28")[0], "same")

    def test_publishes_only_the_data(self):
        self.change_data('{"a": 1}\n')
        (self.root / "other.txt").write_text("改到一半的别的文件\n", encoding="utf-8")
        (self.root / "stray.txt").write_text("新冒出来的文件\n", encoding="utf-8")
        self.assertEqual(self.a.publish("2026-12-28")[0], "pushed")
        self.assertEqual(self.g("rev-parse", "HEAD"), self.g("rev-parse", "main", cwd=self.remote))
        self.assertEqual(self.g("show", "--name-only", "--format=", "HEAD"), "data/dramas.json")
        self.assertIn("更新助手：2026-12-28", self.g("log", "-1", "--format=%s"))
        status = self.g("status", "--porcelain")
        self.assertIn("other.txt", status)  # 别的改动原样留着，没有被一起发布
        self.assertIn("stray.txt", status)

    def test_push_failure_is_reported_and_retried_next_time(self):
        self.change_data('{"a": 2}\n')
        self.remote.rename(self.remote.with_name("gone.git"))  # 假装连不上 GitHub
        self.assertEqual(self.a.publish("2026-12-28")[0], "push-failed")
        self.remote.with_name("gone.git").rename(self.remote)
        self.assertEqual(self.a.publish("2026-12-29")[0], "pushed")  # 下次运行，上次没推上去的一起推
        self.assertEqual(self.g("rev-parse", "HEAD"), self.g("rev-parse", "main", cwd=self.remote))

    def test_commit_failure_is_reported(self):
        hook = self.root / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho no >&2\nexit 1\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        self.change_data('{"a": 3}\n')
        self.assertEqual(self.a.publish("2026-12-28")[0], "commit-failed")

    def test_never_publishes_from_another_branch(self):
        # 网站是从 main 发布的。文件夹切到了别的线上（有人正在这里试改动）：推上去网站也不会变，还会把那条线带上 GitHub
        self.g("checkout", "-b", "trying-something")
        self.change_data('{"a": 4}\n')
        head = self.g("rev-parse", "HEAD")
        state, text = self.a.publish("2026-12-28")
        self.assertEqual(state, "push-failed")
        self.assertIn("不在发布网站用的那条线（main）上", text)
        self.assertEqual(self.g("rev-parse", "HEAD"), head)  # 什么都没有提交
        self.assertEqual(self.g("diff", "--cached", "--name-only"), "")  # 也没有往暂存区里放东西
        self.assertEqual(self.g("ls-remote", "--heads", str(self.remote)).split()[1:], ["refs/heads/main"])
        self.g("checkout", "main")  # 切回来就好了（没提交的改动跟着过来）
        self.assertEqual(self.a.publish("2026-12-28")[0], "pushed")

    def test_other_files_in_the_data_folder_are_left_alone(self):
        (self.root / "data" / "archive.tmp").write_text("半截", encoding="utf-8")
        prints = ["x"]
        self.assertFalse(self.a.foreign_edits({}, prints))  # 不是那两个数据文件：不拦着更新
        self.change_data('{"a": 6}\n')
        self.assertTrue(self.a.foreign_edits({}, prints))
        self.assertEqual(self.a.publish("2026-12-28")[0], "pushed")
        self.assertNotIn("archive.tmp", self.g("ls-tree", "-r", "--name-only", "origin/main"))

    def test_another_program_holding_git_is_reported_not_ignored(self):
        lock = self.root / ".git" / "index.lock"  # 别的程序（编辑器、另一条 git 命令）正占着
        lock.write_text("", encoding="utf-8")
        self.change_data('{"a": 5}\n')
        import time
        began = time.monotonic()
        state, text = self.a.publish("2026-12-28")
        self.assertEqual(state, "commit-failed")
        self.assertIn("提交时出错了，没有发布", text)
        self.assertGreater(time.monotonic() - began, 1.5)  # 等了等、又试了两次
        lock.unlink()
        self.assertEqual(self.a.publish("2026-12-28")[0], "pushed")

    def test_folder_without_git(self):
        import shutil
        shutil.rmtree(self.root / ".git", onerror=lambda f, p, e: (Path(p).chmod(0o700), f(p)))
        self.assertEqual(self.a.publish("2026-12-28")[0], "local")


MEIRENPI_WORKS = [  # 一位作者主页上真实出现过的写法（新的在前）
    ("7724261083367689472", "3469 《美人皮》第八集. 逆命术重现人间，百年不老的秘密终于被揭开，一场争夺寿命的较量正式开始#抖音精选app #AI创作浪潮计划 #惊悚"),
    ("7724260543523081510", "830 《第七集》第七集. 麻了兄弟们#抖音精选app #AI创作浪潮计划 #人性"),
    ("7722740104938179880", "7.5万 《美人皮》第六集. 【本作品使用@LibTV制作】.神秘老妇救下了林悦，却说出了她身上所有的诡异变化。当老妇掏出身份证的那一刻，林悦彻底傻眼"),
    ("7722125717940604179", "9.1万 《美人皮》第五集. 【本作品使用@LibTV制作】林悦抢走了别人的美貌和气运，却不知道，自己正在用寿命供养两个活了百年的怪物！#LibTV#"),
    ("7721649155570994451", "6.2万 《美人皮》第四集。违规重发 本作品使用@LibTV制作，比美人皮更可怕的，是一个为了活命而彻底失去底线的女人#libtv #libtv创作者"),
    ("7721278634589310242", "2.8万 《美人皮》1-3合集， 本作品使用LibTV制作,22分钟加长版，没看过的宝子抓紧，一定不要错过哦!#LibTV"),
    ("7720938376492305691", "12.8万 《美人皮》第三集. 『本作品使用LibTV制作』，林悦遭受反噬后，为了恢复原貌，再次冒险尝试还颜术。"),
    ("7720510655048011035", "9.9万 《美人皮》第二集. 『本作品使用@LibTV制作』，林悦靠偷走三个女人的美貌走上人生巅峰，却在最风光的那一晚遭到了反噬。#libtv"),
    ("7720233280141937958", "15.6万 《美人皮》第一集. 『本作品使用@LibTV制作』,一张人皮面膜，七天绝美容颜。当美貌也可以掠夺，人性的贪婪究竟有多可怕？#libtv"),
    ("7716468167001902345", "1685 《镇物录》自制AI作品， #抖音精选app #AI创作浪潮计划 #惊悚"),
]


class Episodes(unittest.TestCase):
    """从作者写的文字里认集数、起标题，把新的一集并进数据（assistant.apply_one）。"""

    def setUp(self):
        import assistant
        self.a = assistant

    def drama(self):
        ids = ["7720233280141937958", "7720510655048011035", "7720938376492305691"]
        return {"id": "meirenpi", "title": "美人皮", "status": "连载中", "premiere": "2026-12-17", "account": {"url": "https://www.douyin.com/user/x"},
                "episodes": [{"ep": i + 1, "title": f"第 {i + 1} 集", "url": f"https://www.douyin.com/video/{k}", "date": self.a.vid_date(k)} for i, k in enumerate(ids)],
                "extras": [], "log": [], "heat": {}}

    def apply(self, works, d=None, others=()):
        d = d or self.drama()
        notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old")}
        out = {"profile": {"head": "某作者 | 粉丝 | 12.3万", "cols": [], "works": [{"href": f"https://www.douyin.com/video/{k}", "text": t} for k, t in works]}}
        self.a.apply_one(d, out, "2026-12-28", notes, others)
        return d, notes

    def test_titles(self):
        d = self.drama()
        for text, want in (
                ("《美人皮》第八集. 逆命术重现人间，百年不老的秘密终于被揭开#抖音精选app", "逆命术重现人间，百年不老的秘密终于被揭开"),
                ("《美人皮》第五集. 【本作品使用@LibTV制作】林悦抢走了别人的美貌和气运！#LibTV", "林悦抢走了别人的美貌和气运！"),  # 声明后面才是介绍
                ("《美人皮》第二集. 『本作品使用@LibTV制作』，林悦遭到了反噬。#libtv", "林悦遭到了反噬"),
                ("《美人皮》第四集。违规重发 本作品使用@LibTV制作，比美人皮更可怕的", "第 4 集"),  # 只剩一句「违规重发」：不当标题
                ("《美人皮》第三集！ #AI创作者浪潮计划", "第 4 集"),  # 只剩一个标点
                ("《美人皮》：5号车厢 「本片由FlovaAI创作」 9 号车厢方向的孩童嬉笑声还在飘", "5号车厢"),  # 声明前面有标题：用前面的
                ("第 4 集：《换脸》 本作品使用LibTV制作", "换脸"),
                ("《美人皮》第四集 | 她到底是谁？", "她到底是谁？")):
            with self.subTest(text[:24]):
                self.assertEqual(self.a.clean_title(text, d, 4), want)

    def test_new_episodes_with_an_untitled_one_in_between(self):
        d, notes = self.apply(MEIRENPI_WORKS)
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4, 5, 6, 7, 8])  # 中间不留窟窿
        by = {e["ep"]: e for e in d["episodes"]}
        self.assertEqual(by[7]["url"], "https://www.douyin.com/video/7724260543523081510")  # 没写剧名的那一条，正好是缺的第 7 集
        self.assertEqual((by[7]["title"], by[7]["likes"]), ("麻了兄弟们", 830))
        self.assertEqual(by[4]["title"], "第 4 集")
        self.assertEqual(by[5]["title"], "林悦抢走了别人的美貌和气运，却不知道，自己正在用寿命供养两个活了百年的怪物！")
        self.assertTrue(by[6]["title"].startswith("神秘老妇救下了林悦"))  # 以前第 5、6 集的标题都成了「.」，第 6 集还因为「重名」被漏掉
        self.assertEqual(by[1]["likes"], 156000)
        self.assertEqual([x["url"][-19:] for x in d["extras"]], ["7721278634589310242"])  # 1-3 合集是连看版，不算一集
        line = notes["new_eps"][0]
        self.assertIn("第 7 集「麻了兄弟们」（2026-12-28，作者没写剧名，是按集数和发布时间认的）", line)
        self.assertNotIn("缺第", line)
        self.assertEqual(d["log"][-1]["ep"], 8)

    def test_gap_is_left_open_and_reported_when_unsure(self):
        gap = "中间没有第 7 集：助手没认出是哪一条"
        cases = {
            "没有那一条": [w for w in MEIRENPI_WORKS if "第七集" not in w[1]],
            "写着别的名字": [(k, t.replace("《第七集》第七集", "《镇物录》第七集")) for k, t in MEIRENPI_WORKS],
            "有两条都像": MEIRENPI_WORKS[:2] + [("7724260000000000000", "500 第七集 重新发一下")] + MEIRENPI_WORKS[2:],
            "不是在前后两集之间发的": [(("7722000000000000000" if "第七集" in t else k), t) for k, t in MEIRENPI_WORKS],
        }
        for name, works in cases.items():
            with self.subTest(name):
                d, notes = self.apply(works)
                self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4, 5, 6, 8])
                self.assertIn(gap, notes["new_eps"][0])
        with self.subTest("是这位作者另一部剧的"):
            works = [(k, t.replace("《第七集》第七集", "镇物录 第七集")) for k, t in MEIRENPI_WORKS]
            d, notes = self.apply(works, others=[{"title": "镇物录"}])
            self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4, 5, 6, 8])

    # —— 作者把一集删掉重发 ——
    # 文字照抄自《我不是丧尸》的合集页：第 11 集原来的视频没了，合集里换了一条新的「第十一集」，后面又出了两集。
    REISSUE = [("7721310661481640817", "丧尸村续集《我不是丧尸》第十一集 #丧尸村 #明日之后 #明日之后八周年"),
               ("7721672702607594361", "我不是丧尸《十二集》修改版 #丧尸村"),
               ("7723160241043455419", "我不是那啥《十三集》 #丧尸村")]
    ZOMBIE_IDS = ["7704912438689816825", "7705724251073204145", "7707142938728599433", "7708452981235480825", "7709431358230216634",
                  "7711236813498629306", "7712723621727571697", "7713783435224435835", "7716403932884536251", "7717488985798963898",
                  "7720527648363652785"]
    CN = "零一二三四五六七八九十"

    def zombie(self, n=11):
        ids = self.ZOMBIE_IDS[:n]
        return {"id": "sangshicun-xuji", "title": "我不是丧尸", "aka": "丧尸村续集", "status": "连载中", "premiere": "2026-11-06",
                "url": "https://www.douyin.com/collection/7711375975518308386", "account": {"url": "https://www.douyin.com/user/z"},
                "episodes": [{"ep": i + 1, "title": "", "url": f"https://www.douyin.com/video/{k}", "date": self.a.vid_date(k), "likes": 1000} for i, k in enumerate(ids)],
                "extras": [], "heat": {},
                "log": [{"date": self.a.vid_date(ids[-1]), "ep": len(ids), "note": "", "source": f"https://www.douyin.com/video/{ids[-1]}"}]}

    def collect(self, d, listed, new):
        """合集页上列着 listed 里这几集（库里已有的）和 new 里的新视频。"""
        eps = [{"n": i + 1, "href": e["url"], "title": f"丧尸村续集《我不是丧尸》第{self.CN[e['ep']] if e['ep'] <= 10 else '十' + self.CN[e['ep'] - 10]}集 #丧尸村", "extra": "2.0万"}
               for i, e in enumerate(d["episodes"]) if e["ep"] in listed]
        eps += [{"n": len(eps) + i + 1, "href": f"https://www.douyin.com/video/{k}", "title": t, "extra": "1.5万"} for i, (k, t) in enumerate(new)]
        notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old")}
        out = {"profile": {"head": "某作者 | 粉丝 | 12.3万", "cols": [], "works": []}, "eps": eps}
        self.a.apply_one(d, out, "2026-12-28", notes, ())
        return d, notes

    def test_reuploaded_episode_gets_its_link_replaced_not_a_new_number(self):
        d, notes = self.collect(self.zombie(), range(1, 11), self.REISSUE)
        eps = {e["ep"]: e for e in d["episodes"]}
        self.assertEqual(sorted(eps), list(range(1, 14)), notes)
        self.assertEqual(eps[11]["url"], "https://www.douyin.com/video/7721310661481640817")  # 第 11 集换成了新发的那条
        self.assertEqual(eps[11]["date"], "2026-12-20")
        self.assertEqual(eps[11]["likes"], 15000)
        self.assertEqual(eps[12]["url"], "https://www.douyin.com/video/7721672702607594361")
        self.assertEqual(eps[12]["title"], "")              # 「修改版」不算标题；这部剧别的集标题都空着，新的也空着
        self.assertEqual(eps[13]["title"], "我不是那啥")
        self.assertEqual(len(notes["fixed"]), 1)
        self.assertIn("第 11 集换成了作者重新发的那条", notes["fixed"][0])
        self.assertEqual(len(notes["new_eps"]), 1)
        self.assertIn("第 12 集", notes["new_eps"][0])
        self.assertNotIn("第 11 集", notes["new_eps"][0])
        self.assertNotIn("7720527648363652785", json.dumps(d))  # 旧链接哪儿都不留，更新记录里的也换了
        self.assertEqual(d["log"][0]["source"], "https://www.douyin.com/video/7721310661481640817")

    def test_nothing_is_swapped_while_the_old_video_is_still_in_the_collection(self):
        # 第 11 集原来的视频还在合集里，又来了一条除了「第十一集」什么都没写的：是同一集的另一个版本。
        # 不顶掉原来的，也不当成第 12 集加进去（以前会），在报告里请人看一眼
        d, notes = self.collect(self.zombie(), range(1, 12), self.REISSUE[:1])
        eps = {e["ep"]: e for e in d["episodes"]}
        self.assertEqual(eps[11]["url"], "https://www.douyin.com/video/7720527648363652785")
        self.assertEqual(sorted(eps), list(range(1, 12)))
        self.assertEqual(notes["new_eps"], [])
        self.assertEqual(len(notes["fixed"]), 1)
        self.assertIn("和第 11 集集数相同", notes["fixed"][0])
        self.assertIn("像是另一个版本", notes["older"][0][1][0][1])

    def test_new_season_in_a_tidied_collection_never_rewrites_old_episodes(self):
        # 作者把老的几集都移出了合集，新一季从第一集重新数：老的 6 集一条都不能被换掉，新的接着往下排
        d = self.zombie(6)
        new = [("7721310661481640817", "《我不是丧尸》新篇 第一集 #丧尸村"), ("7721672702607594361", "《我不是丧尸》新篇 第二集 #丧尸村")]
        before = [(e["ep"], e["url"]) for e in d["episodes"]]
        d, notes = self.collect(d, (), new)
        self.assertEqual([(e["ep"], e["url"]) for e in d["episodes"]][:6], before)
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(notes["fixed"], [])

    def test_old_episode_with_a_newer_twin_is_left_for_the_owner(self):
        # 很早的一集（第 2 集）在合集里没了，合集里多了一条新的「第二集」：拿不准，不换也不加，报告里请人看
        d = self.zombie()
        before = [(e["ep"], e["url"]) for e in d["episodes"]]
        d, notes = self.collect(d, [1] + list(range(3, 12)), [("7721310661481640817", "丧尸村续集《我不是丧尸》第二集 重新发一下 #丧尸村")])
        self.assertEqual([(e["ep"], e["url"]) for e in d["episodes"]], before)
        self.assertEqual(len(notes["fixed"]), 1)
        self.assertIn("没有自动换，请你看一眼", notes["fixed"][0])
        self.assertEqual(notes["new_eps"], [])

    def test_same_story_told_over_two_episodes_keeps_both(self):
        # 一个故事分两集讲，两集标题一样、集数不一样：第二条是新的一集，不是重发
        d = self.zombie(3)
        d, notes = self.collect(d, range(1, 4), [("7721310661481640817", "《我不是丧尸》第四集 活人金身庙 #丧尸村"),
                                                 ("7721672702607594361", "《我不是丧尸》第五集 活人金身庙 #丧尸村")])
        self.assertEqual([(e["ep"], e["title"]) for e in d["episodes"]][3:], [(4, "活人金身庙"), (5, "活人金身庙")])

    def test_same_title_again_without_a_number_is_a_repost(self):
        # 标题一样、又没写是第几集：多半是重发，不加（原来那条还在合集里，所以也不换链接）
        d = self.zombie(3)
        d, notes = self.collect(d, range(1, 4), [("7721310661481640817", "《我不是丧尸》活人金身庙 #丧尸村")])
        d, notes = self.collect(d, range(1, 5), [("7721672702607594361", "《我不是丧尸》活人金身庙 #丧尸村")])
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4])
        self.assertEqual(d["episodes"][3]["url"], "https://www.douyin.com/video/7721310661481640817")
        self.assertEqual(notes["fixed"], [])

    def test_untitled_repost_replaces_its_twin_once_the_twin_is_gone(self):
        # 同上，但原来那条已经不在合集里了：这就是删掉重发，换链接
        d = self.zombie(3)
        d, notes = self.collect(d, range(1, 4), [("7721310661481640817", "《我不是丧尸》活人金身庙 #丧尸村")])
        d, notes = self.collect(d, range(1, 4), [("7721672702607594361", "《我不是丧尸》活人金身庙 #丧尸村")])
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4])
        self.assertEqual(d["episodes"][3]["url"], "https://www.douyin.com/video/7721672702607594361")
        self.assertIn("第 4 集换成了作者重新发的那条", notes["fixed"][0])

    # —— 久未更新 ——
    def stale(self, works=(), new=()):
        d = self.zombie(3)  # 最后一集是 2026-11-12
        d["status"] = "连载中"
        eps = [{"n": i + 1, "href": e["url"], "title": f"丧尸村续集《我不是丧尸》第{self.CN[e['ep']]}集", "extra": "2.0万"} for i, e in enumerate(d["episodes"])]
        eps += [{"n": len(eps) + i + 1, "href": f"https://www.douyin.com/video/{k}", "title": t, "extra": "1.5万"} for i, (k, t) in enumerate(new)]
        notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old")}
        out = {"profile": {"head": "某作者 | 粉丝 | 12.3万", "cols": [], "works": [{"href": f"https://www.douyin.com/video/{k}", "text": t} for k, t in works]}, "eps": eps}
        self.a.apply_one(d, out, "2027-03-01", notes, ())
        return d, notes

    def test_quiet_for_two_months_is_marked_stale(self):
        d, notes = self.stale()
        self.assertEqual(d["status"], "久未更新")
        self.assertIn("最后一集是 2026-11-12", notes["status"][0])

    def test_not_stale_while_the_author_keeps_adding_to_the_collection(self):
        # 合集里新添了一条没写剧名、也没写集数的视频（认不成正片，不加），但这说明作者还在更新：不能标成久未更新
        d, notes = self.stale(new=[("7745000000000000000", "新的故事开始了 #丧尸村")])
        self.assertEqual(len(d["episodes"]), 3)
        self.assertEqual(d["status"], "连载中")
        self.assertEqual(notes["status"], [])

    def test_not_stale_while_the_author_keeps_posting_about_it(self):
        # 主页上新发了写着剧名的视频（不在合集里、集数也接不上，不加）：同样说明还在更新
        d, notes = self.stale(works=[("7745000000000000000", "3.2万 《我不是丧尸》工厂篇 第二集 #丧尸村")])
        self.assertEqual(len(d["episodes"]), 3)
        self.assertEqual(d["status"], "连载中")

    def test_stale_drama_comes_back_when_the_author_posts_again(self):
        d = self.zombie(3)
        d["status"] = "久未更新"
        notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old")}
        out = {"profile": {"head": "某作者 | 粉丝 | 12.3万", "cols": [], "works": [{"href": "https://www.douyin.com/video/7745000000000000000", "text": "3.2万 《我不是丧尸》工厂篇 第二集 #丧尸村"}]}}
        self.a.apply_one(d, out, "2027-03-01", notes, ())
        self.assertEqual(d["status"], "连载中")
        self.assertIn("还在发这部剧的视频", notes["status"][0])

    def test_no_swap_without_a_collection(self):
        # 没有合集的剧：没法知道哪一条没了，主页上再出现「第三集」只当它是重发的，数据什么都不动，报告里说一声
        d = self.drama()
        before = json.dumps(d["episodes"], ensure_ascii=False)
        d, notes = self.apply([("7721649155570994451", "8.1万 《美人皮》第三集. 重发一下")], d)
        self.assertEqual(json.dumps(d["episodes"], ensure_ascii=False), before)
        self.assertEqual(len(notes["fixed"]), 1)
        self.assertIn("没有当成新的一集", notes["fixed"][0])

    def test_untitled_video_is_not_taken_when_nothing_is_missing(self):
        works = [("7725000000000000000", "900 第九集 随便发发")] + MEIRENPI_WORKS  # 最新一条没写剧名：不认
        d, _ = self.apply(works)
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4, 5, 6, 7, 8])
        d, notes = self.apply(MEIRENPI_WORKS, d)  # 再读一遍同样的页面：什么都不多加
        self.assertEqual(len(d["episodes"]), 8)
        self.assertEqual(notes["new_eps"], [])
        self.assertEqual(len(d["extras"]), 1)


    # —— 两轮复核查出来的情况 ——

    def cn(self, n):
        return self.CN[n] if n <= 10 else "十" + self.CN[n - 10]

    def col(self, d, listed, new, works=(), told=None, today="2026-12-28"):
        """合集页上列着 listed 里这几集（库里已有的）和 new 里的新视频；作者主页上有 works。told：以前提醒过什么。"""
        eps = [{"n": i + 1, "href": e["url"], "title": f"丧尸村续集《我不是丧尸》第{self.cn(e['ep'])}集 #丧尸村", "extra": "2.0万"}
               for i, e in enumerate(d["episodes"]) if e["ep"] in listed]
        eps += [{"n": len(eps) + i + 1, "href": f"https://www.douyin.com/video/{k}", "title": t, "extra": "1.5万"} for i, (k, t) in enumerate(new)]
        notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old")}
        if told is not None:
            notes["told"] = told
        out = {"profile": {"head": "某作者 | 粉丝 | 12.3万", "cols": [], "works": [{"href": f"https://www.douyin.com/video/{k}", "text": t} for k, t in works]}, "eps": eps}
        self.a.apply_one(d, out, today, notes, ())
        return d, notes

    def test_reading_the_number_the_author_wrote(self):
        for text, want in (("我在美利坚修旁门左道EP6 #即梦AI", 6), ("《美人皮》第八集. 逆命术", 8), ("丧尸村十三集", 13),
                           ("这一集真的很难做", None), ("最后一集了，谢谢大家", None)):
            self.assertEqual(self.a.author_ep(text), want, text)
        self.assertEqual(self.a.numbers_in("第11集被限流了，连夜爆肝了第12集 #第13集"), {11, 12})  # 井号后面的不算

    def test_untitled_episodes_follow_the_dramas_own_style(self):
        for titles, want in ((["EP01", "EP02"], "EP03"), (["", ""], ""), (["第 1 集", "第 2 集"], "第 3 集"), ([], "第 1 集"), (["EP1", "开端"], "EP3")):
            d = {"title": "美人皮", "episodes": [{"ep": i + 1, "title": t} for i, t in enumerate(titles)]}
            self.assertEqual(self.a.plain_name(d, len(titles) + 1), want, titles)
        d = self.drama()
        for text, want in (("《美人皮》第四集 修改版-她到底是谁", "她到底是谁"), ("《美人皮》第四集：两百块过生日（上）#x", "两百块过生日（上）"),
                           ("【抖音精选App独家】《美人皮》第四集 出土", "出土"), ("《美人皮》第四集（修改版）", "第 4 集")):
            self.assertEqual(self.a.clean_title(text, d, 4), want, text)

    def test_next_episode_posted_the_same_day_is_added(self):
        # 以前是比日期：和库里最新一集同一天发的下一集会被当成「更早的」，以后再也加不进来
        d = self.drama()
        k = str(int("7720938376492305691") + ((10 * 60) << 32))  # 第三集发出去十分钟以后
        self.assertEqual(self.a.vid_date(k), d["episodes"][-1]["date"])
        d, notes = self.apply([(k, "5.5万 《美人皮》第四集. 新的开始 #libtv")], d)
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4])
        self.assertEqual(d["episodes"][3]["url"], f"https://www.douyin.com/video/{k}")

    def test_same_words_under_different_numbers_are_different_episodes(self):
        works = [("7745000000000000002", "5.0万 《美人皮》第五集. 麻了兄弟们 #libtv"), ("7745000000000000001", "5.1万 《美人皮》第四集. 麻了兄弟们 #libtv")]
        d, notes = self.apply(works)
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4, 5])
        self.assertEqual(notes["fixed"], [])

    def test_same_number_and_same_title_again_is_another_version_not_a_new_episode(self):
        d = self.drama()
        d["episodes"][2]["title"] = "换脸"
        works = [("7745000000000000001", "5.1万 《美人皮》第三集. 换脸 #libtv"), ("7720938376492305691", "12.8万 《美人皮》第三集. 换脸 #libtv")]
        d, notes = self.apply(works, d)
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3])
        self.assertEqual(d["episodes"][2]["url"], "https://www.douyin.com/video/7720938376492305691")
        self.assertIn("和第 3 集集数相同", notes["fixed"][0])

    def test_no_swap_while_the_old_video_is_still_on_the_authors_page(self):
        # 第 11 集原来那条不在合集里了，可是作者主页上还在：两条都活着，哪条算数要人来定
        d = self.zombie()
        old = d["episodes"][10]["url"]
        d, notes = self.col(d, range(1, 11), self.REISSUE[:1], works=[("7720527648363652785", "2.0万 丧尸村续集《我不是丧尸》第十一集 #丧尸村")])
        self.assertEqual(d["episodes"][10]["url"], old)
        self.assertEqual(len(d["episodes"]), 11)
        self.assertIn("作者主页上原来那条还在，没有自动换", notes["fixed"][0])

    def test_swapped_episode_does_not_keep_the_old_videos_likes(self):
        d, notes = self.collect(self.zombie(), range(1, 11), self.REISSUE[:1])
        self.assertEqual(d["episodes"][10]["url"], "https://www.douyin.com/video/7721310661481640817")
        self.assertEqual(d["episodes"][10].get("likes"), 15000)  # 新视频自己的点赞数，不是旧视频的那 1000

    def test_caption_that_mentions_the_previous_number_too(self):
        # 「第十一集被限流了，连夜做了第十二集」：是第 12 集，不是第 11 集的另一个版本
        d, notes = self.col(self.zombie(), range(1, 12), [("7721672702607594361", "丧尸村续集《我不是丧尸》第十一集被限流了，连夜爆肝了第十二集 #丧尸村")])
        self.assertEqual([e["ep"] for e in d["episodes"]][-2:], [11, 12])
        self.assertEqual(notes["fixed"], [])

    def test_season_numbers_without_a_collection_follow_on(self):
        # 没有合集，第二季又从 1 数起：「第二季|05」「|06」紧跟着库里最新那集（第二季|04），接着往下排；不连着的不加，提醒一声
        d = self.drama()
        d["episodes"][2]["title"] = "第二季EP04"
        works = [("7745000000000000004", "1.1万 美人皮第三季|01 #libtv"), ("7745000000000000003", "1.1万 美人皮第二季|08 #libtv"),
                 ("7745000000000000002", "1.5万 美人皮|06 本来说好 #libtv"), ("7745000000000000001", "1.4万 美人皮第二季|05 #libtv"),
                 ("7720938376492305691", "1.8万 美人皮，第二季|04 #libtv")]
        d, notes = self.apply(works, d)
        self.assertEqual([(e["ep"], a) for e, a in zip(d["episodes"][3:], ("1", "2"))], [(4, "1"), (5, "2")])
        self.assertEqual(d["episodes"][3]["title"], "第二季EP05")
        self.assertEqual([self.a.vid(e["url"])[-1] for e in d["episodes"][3:]], ["1", "2"])
        self.assertEqual(sum("不确定该排第几集" in x for x in notes["look"]), 2)

    def test_numbered_cases_follow_on_and_keep_their_own_title(self):
        works = [("7745000000000000001", "7.1万 原创悬疑AI《美人皮Ⅱ》第九案：蚊噬三影 #rhtv"), ("7720938376492305691", "1.3万 原创悬疑AI《美人皮Ⅱ》第八案：引蛇出洞 #rhtv")]
        d, notes = self.apply(works)
        self.assertEqual((d["episodes"][-1]["ep"], d["episodes"][-1]["title"]), (4, "第九案：蚊噬三影"))

    def test_episode_that_only_mentions_an_easter_egg_or_the_next_season_is_still_an_episode(self):
        works = [("7745000000000000002", "21万 美人皮 第五集，第一季完结篇 #libtv 第二季正在筹备，预计一月开播"),
                 ("7745000000000000001", "2.0万 自制Ai奇幻《美人皮》第4集丨沉睡的恶魔 始祖的力量。 片尾有莉莉丝的特别彩蛋哦 #libtv")]
        d, notes = self.apply(works)
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 4, 5])
        self.assertIn("沉睡的恶魔", d["episodes"][3]["title"])
        for text in ("《美人皮》第4集片尾彩蛋", "《美人皮》彩蛋", "《美人皮》第5集预告"):
            self.assertTrue(self.a.is_extra(text), text)
        self.assertIsNone(self.a.author_ep("《美人皮》第二季 第3集"))

    def test_merged_cut_written_as_a_bare_range_is_not_a_new_episode(self):
        d, notes = self.apply([("7745000000000000001", "1.0万 《美人皮》 1-3，往事篇。 #libtv")])
        self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3])
        self.assertEqual(len(d["extras"]), 1)

    def test_titles_without_leftovers(self):
        d = self.drama()
        for text, want in (("AI原创热血番剧集（美人皮）第十三集 全片由即梦短剧制作 #x", "第 13 集"),
                           ("自制Ai超自然奇幻《美人皮》EP06丨血脉苏醒 故事简介：来自中国的少年 #x", "血脉苏醒"),
                           ("第六集《美人皮》镜子里的人 #x", "镜子里的人")):
            with self.subTest(text[:20]):
                self.assertEqual(self.a.clean_title(text, d, 13), want)

    def test_reissue_of_a_recent_episode_is_noticed_when_several_new_ones_came_at_once(self):
        # 库里到第 11 集，这次又多了 12、13、14 集，还有一条「第十集 补档」：第 10 集当时算最近的，不能因为刚加了三集就不提
        new = [("772" + str(i) + "000000000000000", f"丧尸村续集《我不是丧尸》第{self.cn(n)}集 #丧尸村") for i, n in ((4, 12), (5, 13), (6, 14))]
        new.append(("7727000000000000000", "丧尸村续集《我不是丧尸》第十集 补档，晚上还有更新 #丧尸村"))
        d, notes = self.col(self.zombie(), range(1, 12), new)
        self.assertEqual([e["ep"] for e in d["episodes"]], list(range(1, 15)))  # 没有多出一个假的第 15 集
        self.assertIn("和第 10 集集数相同", notes["fixed"][0])

    def test_hole_with_untitled_posts_in_it_is_mentioned_every_time(self):
        works = [("7745000000000000009", "1.0万 《美人皮》第六集 #美人皮"), ("7745000000000000002", "2.2万 “财阀涨价” #美人皮"),
                 ("7745000000000000001", "1.2万 “四大银行” #美人皮"), ("7720938376492305691", "1.8万 《美人皮》第三集 #美人皮")]
        d, told = self.drama(), {}
        for _ in range(2):
            d, notes = self.apply(works, d)
            self.assertEqual([e["ep"] for e in d["episodes"]], [1, 2, 3, 6])
            self.assertTrue(any("缺第 4–5 集" in x and "2 条" in x for x in notes["look"]), notes["look"])

    def test_episode_missing_from_the_profile_is_only_listed(self):
        works = [("7720938376492305691", "1.8万 《美人皮》第三集 #x"), ("7720233280141937958", "1.8万 《美人皮》第一集 #x")]
        d, notes = self.apply(works)
        self.assertIn("第 2 集（没有合集", notes["lost"][0])
        self.assertTrue(all(e.get("url") for e in d["episodes"]))

    def test_missed_episode_between_two_seasons_is_pointed_out_and_nothing_is_swapped(self):
        # 第二季从第一集重新数。库里第 6、7、8 集是第二季的第 1、3、4 集（第 2 集当初漏了）；第一季的第 2 集后来不在合集里了。
        # 合集里那条「第二季第二集」不能拿去顶第一季的第 2 集，助手也不能自己把它插进去、改掉后面排好的集数：指出来，等人来补。
        d = self.zombie(8)
        names = ["》第一集", "》第二集", "》第三集", "》第四集", "》第五集", "2》第一集", "2》第三集", "2》第四集"]
        eps = [{"n": i + 1, "href": e["url"], "title": "丧尸村续集《我不是丧尸" + names[i], "extra": "2.0万"} for i, e in enumerate(d["episodes"]) if e["ep"] != 2]
        eps.insert(5, {"n": 9, "href": "https://www.douyin.com/video/7712000000000000000", "title": "丧尸村续集《我不是丧尸2》第二集", "extra": "1.0万"})
        before = json.dumps(d["episodes"], ensure_ascii=False)
        notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old")}
        self.a.apply_one(d, {"profile": {"head": "某作者 | 粉丝 | 12.3万", "cols": [], "works": []}, "eps": eps}, "2026-12-28", notes, ())
        after = json.dumps([{k: v for k, v in e.items() if k != "likes"} for e in d["episodes"]], ensure_ascii=False)
        self.assertEqual(after, json.dumps([{k: v for k, v in e.items() if k != "likes"} for e in json.loads(before)], ensure_ascii=False))
        self.assertEqual(notes["fixed"], [])
        self.assertEqual(len(notes["look"]), 1)
        self.assertIn("正好发在库里第 6 集和第 7 集中间", notes["look"][0])
        self.assertIn("https://www.douyin.com/video/7712000000000000000", notes["look"][0])

    def test_new_season_starting_again_at_one_is_a_new_episode(self):
        # 第一集的视频早就不在合集里了；新一季又从「第一集」数起：这是新的一集，不是第一集重发
        d = self.zombie(8)
        first = d["episodes"][0]["url"]
        d, notes = self.col(d, range(2, 9), [("7745000000000000001", "丧尸村续集《我不是丧尸》第二季 第一集 #丧尸村")])
        self.assertEqual(d["episodes"][0]["url"], first)
        self.assertEqual([e["ep"] for e in d["episodes"]], list(range(1, 10)))
        self.assertEqual(d["episodes"][8]["url"], "https://www.douyin.com/video/7745000000000000001")
        self.assertEqual(notes["fixed"], [])

    def test_a_reminder_is_given_once_not_on_every_run(self):
        told = {}
        d, notes = self.col(self.zombie(), range(1, 12), self.REISSUE[:1], told=told)
        self.assertEqual(len(notes["fixed"]), 1)
        d, notes = self.col(self.zombie(), range(1, 12), self.REISSUE[:1], told=told)  # 同一天再跑：报告还是今天的报告，照样写着
        self.assertEqual(len(notes["fixed"]), 1)
        d, notes = self.col(self.zombie(), range(1, 12), self.REISSUE[:1], told=told, today="2026-12-31")  # 三天后的下一次更新：不再提
        self.assertEqual(notes["fixed"], [])
        self.assertEqual(len(d["episodes"]), 11)  # 还是不加
        self.assertIn("像是另一个版本", notes["older"][0][1][0][1])  # 最下面那张表里一直列着

    def test_finale_is_pointed_out_but_the_status_is_left_alone(self):
        d, notes = self.col(self.zombie(), range(1, 12), [("7721672702607594361", "丧尸村续集《我不是丧尸》第十二集 大结局 #丧尸村")])
        self.assertEqual(d["episodes"][-1]["ep"], 12)
        self.assertEqual(d["status"], "连载中")  # 「已完结」要作者明说才标
        self.assertIn("写着「大结局」", notes["look"][0])

    def test_compilations_and_hashtags_do_not_count_as_still_updating(self):
        d, notes = self.stale(works=[("7745000000000000000", "3.2万 《我不是丧尸》1-3合集 一口气看完 #丧尸村"),
                                     ("7745000000000000001", "1.2万 新片开机了，敬请期待 #我不是丧尸 #丧尸村")])
        self.assertEqual(len(d["episodes"]), 3)
        self.assertEqual(d["status"], "久未更新")
        self.assertIn("最后一集是 2026-11-12", notes["status"][0])


class RealCases(unittest.TestCase):
    """2026-12-28 读到的三部真实的剧，裁成了小样本（tools/selftest_cases.json）。这几部以前都认错过，结果是对着抖音上的页面核过的。"""

    def run_case(self, name):
        import assistant
        self.a = assistant
        case = json.loads(Path(__file__).with_name("selftest_cases.json").read_text(encoding="utf-8"))[name]
        d = case["drama"]
        self.before = {e["ep"]: e["url"] for e in d["episodes"]}
        notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old")}
        assistant.apply_one(d, case["out"], "2026-12-28", notes, ())
        return d, notes, {e["ep"]: assistant.vid(e["url"]) for e in d["episodes"]}

    def test_compliant_version_of_an_episode_is_not_a_new_episode(self):
        # 合集里是 EP1–EP5、「EP6(合规版)」、EP7；原来的 EP6 只在作者主页上。以前：合规版成了第 6 集，标题叫「合规版」。
        d, notes, eps = self.run_case("我在美利坚修旁门左道")
        self.assertEqual(sorted(eps), [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual((eps[6], eps[7]), ("7722754381610831139", "7724261130407005466"))
        self.assertNotIn("7724240990021651731", eps.values())  # 合规版：不算新的一集
        self.assertEqual([e["title"] for e in d["episodes"]][3:], ["EP4", "EP5", "EP6", "EP7"])  # 标题跟着这部剧原来的写法
        self.assertEqual(len(notes["fixed"]), 1)
        self.assertIn("多了一条和第 6 集集数相同的视频", notes["fixed"][0])
        self.assertIn("7724240990021651731", notes["fixed"][0])

    def test_second_season_numbers_never_overwrite_first_season_episodes(self):
        # 第一季第 8、9 集的视频不在合集里了，第二季又出了「第八集」「第九集」；第二季第六集当初漏了。
        # 以前：第二季第八集顶掉了库里的第 8 集。现在：第 8、9 集不动，新的接着往下排，漏的那一集指出来等人补。
        d, notes, eps = self.run_case("别拆穿他们")
        self.assertEqual((self.a.vid(self.before[8]), self.a.vid(self.before[9])), (eps[8], eps[9]))
        self.assertEqual([eps[n] for n in range(17, 23)], ["7721168379058441513", "7721408591755775282", "7721746751048256794",
                                                           "7722951370428435731", "7723405944234724648", "7723990267312770313"])
        self.assertEqual(notes["fixed"], [])
        self.assertNotIn("7721043259111394600", eps.values())
        hole = [x for x in notes["look"] if "像是以前漏掉了" in x]
        self.assertEqual(len(hole), 1)
        self.assertIn("7721043259111394600", hole[0])
        self.assertIn("第 15 集和第 16 集中间", hole[0])
        self.assertTrue(any("写着「最终集」" in x for x in notes["look"]))
        self.assertEqual(d["status"], "连载中")

    def test_reupload_outside_the_collection_is_not_another_episode(self):
        # 合集只列着第二季；「第二季 04」在主页上还有一条重发的，不能当成第 16 集
        d, notes, eps = self.run_case("特殊职业")
        self.assertEqual((eps[14], eps[15]), ("7720963861666385186", "7723813471061577010"))
        self.assertEqual(max(eps), 15)
        self.assertNotIn("7724240358812454179", eps.values())
        self.assertEqual([self.a.vid(self.before[n]) for n in range(1, 12)], [eps[n] for n in range(1, 12)])  # 第一季的不动
        self.assertEqual(notes["fixed"], [])


class CatchUp(unittest.TestCase):
    """开始更新前，先把 GitHub 上的新改动接过来（auto.catch_up）。用临时文件夹里的小仓库和假的「远端」来试。"""

    def setUp(self):
        import shutil
        import subprocess
        self.git = shutil.which("git")
        if not self.git:
            self.skipTest("这台电脑没有 git")
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root, self.remote, self.other = base / "site", base / "remote.git", base / "other"
        subprocess.run([self.git, "init", "--bare", "-b", "main", str(self.remote)], check=True, capture_output=True)
        for folder in (self.root, self.other):
            folder.mkdir()
            self.g("init", "-b", "main", cwd=folder)
            for k, v in (("user.name", "selftest"), ("user.email", "selftest@example.invalid"), ("core.autocrlf", "false"),
                         ("commit.gpgsign", "false")):
                self.g("config", k, v, cwd=folder)
            self.g("remote", "add", "origin", str(self.remote), cwd=folder)
        (self.root / "data.txt").write_text("第一版\n", encoding="utf-8")
        self.g("add", "-A")
        self.g("commit", "-m", "first")
        self.g("push", "-u", "origin", "main")
        self.g("pull", "origin", "main", cwd=self.other)
        self.g("branch", "--set-upstream-to=origin/main", "main", cwd=self.other)
        self.keep = auto.ROOT
        auto.ROOT = self.root

    def tearDown(self):
        if getattr(self, "tmp", None):
            auto.ROOT = self.keep
            self.tmp.cleanup()

    def g(self, *args, cwd=None):
        import subprocess
        r = subprocess.run([self.git, *args], cwd=cwd or self.root, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise AssertionError(f"git {args} 失败：{r.stderr}")
        return r.stdout.strip()

    def someone_pushes(self, text="别人改的\n"):
        (self.other / "data.txt").write_text(text, encoding="utf-8")
        self.g("commit", "-am", "别人的改动", cwd=self.other)
        self.g("push", "origin", "main", cwd=self.other)

    def catch_up(self) -> str:
        import io
        log = io.BytesIO()
        auto.catch_up(log)
        return log.getvalue().decode("utf-8")

    def test_nothing_new(self):
        head = self.g("rev-parse", "HEAD")
        self.assertEqual(self.catch_up(), "")
        self.assertEqual(self.g("rev-parse", "HEAD"), head)

    def test_takes_what_is_new_on_github(self):
        self.someone_pushes()
        self.assertIn("接到了这台电脑上", self.catch_up())
        self.assertEqual((self.root / "data.txt").read_text(encoding="utf-8"), "别人改的\n")
        self.assertEqual(self.g("rev-parse", "HEAD"), self.g("rev-parse", "main", cwd=self.remote))

    def test_leaves_unrelated_unfinished_work_alone(self):
        (self.root / "notes.txt").write_text("改到一半的别的文件\n", encoding="utf-8")
        self.someone_pushes()
        self.assertIn("接到了这台电脑上", self.catch_up())
        self.assertEqual((self.root / "notes.txt").read_text(encoding="utf-8"), "改到一半的别的文件\n")

    def test_does_not_touch_anything_when_local_edits_are_in_the_way(self):
        self.someone_pushes()
        (self.root / "data.txt").write_text("这台电脑上改到一半\n", encoding="utf-8")
        head = self.g("rev-parse", "HEAD")
        self.assertIn("挡着", self.catch_up())
        self.assertEqual(self.g("rev-parse", "HEAD"), head)
        self.assertEqual((self.root / "data.txt").read_text(encoding="utf-8"), "这台电脑上改到一半\n")

    def test_does_not_merge_when_both_sides_have_new_commits(self):
        self.someone_pushes()
        (self.root / "mine.txt").write_text("这台电脑上的新提交\n", encoding="utf-8")
        self.g("add", "-A")
        self.g("commit", "-m", "mine")
        head = self.g("rev-parse", "HEAD")
        self.assertIn("没有自动合并", self.catch_up())
        self.assertEqual(self.g("rev-parse", "HEAD"), head)

    def unpushed_data(self):
        (self.root / "data").mkdir(exist_ok=True)
        (self.root / "data" / "dramas.json").write_text('{"上次没推上去": 1}\n', encoding="utf-8")
        self.g("add", "-A")
        self.g("commit", "-m", "更新助手")

    def test_unpushed_data_is_put_on_top_of_unrelated_changes(self):
        self.someone_pushes()  # 网页上合并了一个跟数据无关的改动
        self.unpushed_data()   # 这台电脑上还有上次没推上去的数据
        self.assertIn("排在它们后面", self.catch_up())
        self.assertEqual(self.g("rev-list", "--left-right", "--count", "HEAD...@{u}").split(), ["1", "0"])
        self.assertEqual((self.root / "data.txt").read_text(encoding="utf-8"), "别人改的\n")
        self.assertIn("上次没推上去", (self.root / "data" / "dramas.json").read_text(encoding="utf-8"))
        self.g("push")

    def test_data_changed_on_both_sides_is_left_for_a_person(self):
        (self.other / "data").mkdir()
        (self.other / "data" / "dramas.json").write_text('{"网上改的": 1}\n', encoding="utf-8")
        self.g("add", "-A", cwd=self.other)
        self.g("commit", "-m", "网上改数据", cwd=self.other)
        self.g("push", "origin", "main", cwd=self.other)
        self.unpushed_data()
        head = self.g("rev-parse", "HEAD")
        self.assertIn("没有自动合并", self.catch_up())
        self.assertEqual(self.g("rev-parse", "HEAD"), head)
        self.assertEqual(self.g("status", "--porcelain"), "")

    def test_quiet_when_github_cannot_be_reached_or_there_is_no_git(self):
        self.remote.rename(self.remote.with_name("gone.git"))
        self.assertEqual(self.catch_up(), "")
        auto.ROOT = Path(self.tmp.name) / "other-folder-without-git"
        auto.ROOT.mkdir()
        self.assertEqual(self.catch_up(), "")


EXPORTED = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>x</Description><URI>\\DramaScoutUpdate</URI></RegistrationInfo>
  <Triggers>
    <TimeTrigger><StartBoundary>2026-12-28T10:02:00</StartBoundary><Enabled>true</Enabled></TimeTrigger>
    <CalendarTrigger>
      <Repetition><Interval>PT1H</Interval><Duration>P1D</Duration><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <StartBoundary>2026-12-28T00:02:00</StartBoundary><Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
    <LogonTrigger><Enabled>true</Enabled><UserId>PC\\someone</UserId><Delay>PT3M</Delay></LogonTrigger>
  </Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-21-1-2-3-1001</UserId><LogonType>InteractiveToken</LogonType></Principal></Principals>
  <Actions Context="Author"><Exec><Command>COMMAND</Command><Arguments>ARGUMENTS</Arguments></Exec></Actions>
</Task>"""
OLD_TASK = """<Task><Triggers><CalendarTrigger><StartBoundary>2026-12-22T15:25:00</StartBoundary>
<ScheduleByDay><DaysInterval>3</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>
<Principals><Principal id="Author"><UserId>S-1-5-21-1-2-3-500</UserId></Principal></Principals>
<Actions><Exec><Command>cmd.exe</Command><Arguments>/c "C:\\somewhere\\定时更新.bat"</Arguments></Exec></Actions></Task>"""


@unittest.skipUnless(sys.platform == "win32", "定时更新只在 Windows 上用")
class Schedule(unittest.TestCase):
    """定时任务的设置（schedule.py）。这里不会真的去改、去建任何定时任务：和 Windows 打交道的那几步都换成了假的。"""

    def setUp(self):
        import schedule
        self.s = schedule
        self.keep = {k: getattr(schedule, k) for k in ("run", "schtasks", "me", "registered")}
        self.keep_auto = (auto.BASE, auto.STATE, auto.LAST_RUN)
        self.tmp = tempfile.TemporaryDirectory()
        auto.BASE = Path(self.tmp.name)
        auto.STATE, auto.LAST_RUN = auto.BASE / "auto.json", auto.BASE / "last-run.json"
        schedule.me = lambda: ("PC\\someone", "S-1-5-21-1-2-3-1001")
        self.asked = []
        schedule.schtasks = lambda args, ask: (self.asked.append((args[0], ask)), (True, ""))[1]

    def tearDown(self):
        for k, v in self.keep.items():
            setattr(self.s, k, v)
        auto.BASE, auto.STATE, auto.LAST_RUN = self.keep_auto
        self.tmp.cleanup()

    def answer(self, code, text):
        """Windows 对「查一下这个定时任务」的回答换成假的。"""
        import subprocess
        self.s.run = lambda *args: subprocess.CompletedProcess(args, code, text, "")

    def exported(self, command=None, arguments=None):
        from xml.sax.saxutils import escape
        return (EXPORTED.replace("COMMAND", escape(str(command or self.s.runner())))
                .replace("ARGUMENTS", escape(arguments or f'"{self.s.AUTO}"')))

    def say(self, fn, *args):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fn(*args)
        return code, out.getvalue()

    def test_task_definition(self):
        import xml.etree.ElementTree as ET
        first = dt.datetime(2026, 12, 28, 10, 2)
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        root = ET.fromstring(self.s.task_xml(first, "PC\\A&B <c>", "S-1-5-21-1-2-3-1001").split("?>", 1)[1])
        self.assertEqual(root.find("t:Triggers/t:TimeTrigger/t:StartBoundary", ns).text, "2026-12-28T10:02:00")  # 两分钟后先来一次
        hourly = root.find("t:Triggers/t:CalendarTrigger", ns)
        self.assertEqual(hourly.find("t:StartBoundary", ns).text, "2026-12-28T00:02:00")
        self.assertEqual((hourly.find("t:Repetition/t:Interval", ns).text, hourly.find("t:Repetition/t:Duration", ns).text), ("PT1H", "P1D"))
        logon = root.find("t:Triggers/t:LogonTrigger", ns)
        self.assertEqual((logon.find("t:UserId", ns).text, logon.find("t:Delay", ns).text), ("PC\\A&B <c>", "PT3M"))
        who = root.find("t:Principals/t:Principal", ns)
        self.assertEqual((who.find("t:UserId", ns).text, who.find("t:LogonType", ns).text, who.find("t:RunLevel", ns).text),
                         ("S-1-5-21-1-2-3-1001", "InteractiveToken", "LeastPrivilege"))  # 以普通权限、在登录着的桌面上运行
        self.assertEqual(root.find("t:Settings/t:MultipleInstancesPolicy", ns).text, "IgnoreNew")
        run = root.find("t:Actions/t:Exec", ns)
        self.assertEqual(Path(run.find("t:Command", ns).text).name.lower(), "pythonw.exe")  # 不带窗口的 Python
        self.assertEqual(run.find("t:Arguments", ns).text, f'"{self.s.AUTO}"')
        self.assertEqual(Path(run.find("t:WorkingDirectory", ns).text), self.s.ROOT)
        ET.fromstring(self.s.task_xml(first, "", "").split("?>", 1)[1])  # 查不到账号也是一份合格的定义

    def test_reads_back_what_is_registered(self):
        self.answer(0, self.exported())
        now = self.s.registered()
        self.assertEqual((now["hourly"], now["minute"], now["user"], now["missing"]), (True, 2, "S-1-5-21-1-2-3-1001", ""))
        self.assertEqual(Path(now["command"]), self.s.runner())
        self.answer(0, OLD_TASK)
        self.assertFalse(self.s.registered()["hourly"])  # 旧的三天一次、跑 .bat 的那种
        self.answer(0, self.exported(command=r"C:\没有这个文件夹\pythonw.exe"))
        self.assertEqual(self.s.registered()["missing"], r"C:\没有这个文件夹\pythonw.exe")
        self.answer(0, self.exported(arguments=r'"C:\挪走了\dramascout\tools\auto.py"'))
        self.assertEqual(self.s.registered()["missing"], r"C:\挪走了\dramascout\tools\auto.py")
        self.answer(1, "错误: 系统找不到指定的文件。")
        self.assertIsNone(self.s.registered())
        self.answer(1, "错误: 拒绝访问。")
        self.assertIn("没有权限", self.s.registered()["error"])

    def test_turn_on_checks_what_really_got_registered(self):
        self.answer(0, self.exported())
        code, out = self.say(self.s.turn_on, True)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.asked, [("/create", True)])
        self.assertIn("已开启定时更新（登记在 Windows 账号 PC\\someone 名下", out)
        self.assertIn("到时会马上开始第一次自动更新", out)  # 还没有成功更新的记录：如实说两分钟后就会开始
        auto.save(auto.LAST_RUN, {"lastFullSuccess": auto.stamp(auto.now() - H(5))})
        code, out = self.say(self.s.turn_on, True)
        self.assertNotIn("马上开始第一次自动更新", out)
        self.assertIn("下次自动更新：最早", out)

        self.answer(0, OLD_TASK)  # Windows 说成功了，可登记着的还是旧的那个
        code, out = self.say(self.s.turn_on, True)
        self.assertEqual(code, 1)
        self.assertIn("没有开启成功", out)
        self.assertIn("它还是旧的设置", out)
        self.answer(0, self.exported(arguments=r'"C:\别的文件夹\tools\auto.py"'))  # 登记上的不是这个文件夹里的
        self.assertEqual(self.say(self.s.turn_on, True)[0], 1)
        self.answer(1, "错误: 系统找不到指定的文件。")
        self.s.schtasks = lambda args, ask: (False, "你没有点「是」（或者那个窗口被关掉了），所以什么都没有改。")
        code, out = self.say(self.s.turn_on, True)
        self.assertEqual(code, 1)
        self.assertIn("你没有点「是」", out)

    def test_turn_off(self):
        self.answer(1, "错误: 系统找不到指定的文件。")
        code, out = self.say(self.s.turn_off, True)
        self.assertEqual((code, self.asked), (0, []))
        self.assertIn("本来就没有开", out)
        self.answer(0, OLD_TASK)  # 删了以后还查得到：没关掉
        code, out = self.say(self.s.turn_off, True)
        self.assertEqual((code, self.asked), (1, [("/delete", True)]))
        self.assertIn("没有关掉", out)

    def test_status_wording(self):
        for code, text, said in ((1, "错误: 系统找不到指定的文件。", "定时更新没有开启"),
                                 (0, OLD_TASK, "还是旧的设置"),
                                 (0, self.exported(), "定时更新已开启：每个小时的第 2 分"),
                                 (0, self.exported(command=r"C:\没有这个文件夹\pythonw.exe"), "它要用的文件不见了"),
                                 (1, "错误: 拒绝访问。", "没有权限")):
            with self.subTest(said):
                self.answer(code, text)
                rc, out = self.say(self.s.status)
                self.assertEqual(rc, 0)
                self.assertIn(said, out)
                self.assertIn("上次成功更新：", out)
        self.s.me = lambda: ("PC\\another", "S-1-5-21-9-9-9-1002")
        self.answer(0, self.exported())
        self.assertIn("登记在另一个 Windows 账号名下", self.say(self.s.status)[1])


if __name__ == "__main__":
    unittest.main(verbosity=1)
