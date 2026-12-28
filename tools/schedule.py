"""定时更新的开关。

    python tools/schedule.py on       开启（已经开着的话，换成最新的设置）
    python tools/schedule.py off      关闭
    python tools/schedule.py status   看看现在开没开、上次什么时候更新的、下次什么时候

平时不用敲命令，双击根目录的「开启定时更新.bat」「关闭定时更新.bat」「定时更新状态.bat」就行。

开启后 Windows 的「任务计划程序」里会多一项 DramaScoutUpdate：
  - 每小时、以及每次开机登录后 3 分钟，悄悄运行一次 tools/auto.py（不弹窗口）。它自己看离上次成功更新
    满没满 72 小时，满了才真正运行更新助手，不满就立刻退出。所以电脑睡眠、关机、错过了时间都没关系，
    下次电脑开着的时候一小时内会补上；
  - 没有指望 Windows 的「错过了就补跑」：那个功能实测靠不住（2026-12-25 那次赶上电脑关着，
    之后开机十几个小时也没有补跑）。「每小时」和「登录后」这两种触发，同一台电脑上别的程序一直在用，是好使的；
  - 只在你登录着 Windows 时运行，因为要用你已登录抖音的 Ego 浏览器；
  - 抖音弹出验证时助手会停下并打开报告，等你手动通过后双击「更新助手.bat」接着跑。

Windows 规定改定时任务要管理员权限，所以开启和关闭时会弹出一个「是否允许」的窗口，点「是」就行。
"""
from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape, unescape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto  # noqa: E402
import runlock  # noqa: E402

TASK = "DramaScoutUpdate"
EVERY = "PT1H"  # 多久检查一次：每小时
AFTER_LOGON = "PT3M"  # 登录 Windows 之后等多久再检查：3 分钟，让桌面和网络先就绪
ROOT = Path(__file__).resolve().parent.parent
AUTO = ROOT / "tools" / "auto.py"
DESC = ("剧探 DramaScout：每小时、以及每次开机登录后 3 分钟悄悄检查一次，离上次成功更新满 72 小时就运行更新助手"
        "（读抖音上的新集和热度，更新网站并发布），不满就什么都不做。不想要了双击「关闭定时更新.bat」。")


def _text(raw: bytes) -> str:
    """schtasks 的输出跟着窗口的编码走：可能是 UTF-8，也可能是系统默认的中文编码。"""
    for enc in ("utf-8", "oem", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def run(*args: str) -> subprocess.CompletedProcess:
    r = subprocess.run([runlock.system("schtasks.exe"), *args], capture_output=True, stdin=subprocess.DEVNULL,
                       creationflags=runlock.NO_WINDOW)
    r.stdout, r.stderr = _text(r.stdout), _text(r.stderr)
    return r


def denied(r: subprocess.CompletedProcess) -> bool:
    text = (r.stdout + r.stderr).lower()
    return r.returncode != 0 and ("拒绝访问" in text or "access is denied" in text)


def me() -> tuple[str, str]:
    """现在登录的这个 Windows 账号：（名字，编号 SID）。定时任务要写明以谁的身份运行、谁登录时触发。查不到就是空的。"""
    r = subprocess.run([runlock.system("whoami.exe"), "/user", "/fo", "csv", "/nh"], capture_output=True,
                       stdin=subprocess.DEVNULL, creationflags=runlock.NO_WINDOW)
    m = re.search(r'"([^"]+)"\s*,\s*"(S-1-[\d-]+)"', _text(r.stdout))
    if r.returncode != 0 or not m:
        return "", ""
    name, sid = m.group(1), m.group(2)
    shown = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"  # whoami 给的是小写，这里的和 Windows 显示的一样
    return (shown if shown.lower() == name.lower() else name), sid


def runner() -> Path:
    """不带窗口的 Python（pythonw.exe）。用它每小时检查一次，屏幕上什么都不会闪。"""
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    return quiet if quiet.exists() else exe


def task_xml(first: dt.datetime, name: str, sid: str) -> str:
    """三种触发，哪一种管用都够：
    1. first 那一刻先检查一次（开启之后两分钟），马上就能看到它跑没跑；
    2. 之后每个小时的同一分钟各检查一次；
    3. 每次这个账号登录 Windows 之后 3 分钟再检查一次（开机会自动登录，所以每次开机都会来一次）。"""
    who = f"<UserId>{escape(sid)}</UserId>" if sid else ""
    logon = f"<UserId>{escape(name)}</UserId>" if name else ""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{escape(DESC)}</Description></RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <StartBoundary>{first:%Y-%m-%dT%H:%M:%S}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
    <CalendarTrigger>
      <StartBoundary>{first.replace(hour=0):%Y-%m-%dT%H:%M:%S}</StartBoundary>
      <Enabled>true</Enabled>
      <Repetition><Interval>{EVERY}</Interval><Duration>P1D</Duration><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
    <LogonTrigger>
      <Enabled>true</Enabled>{logon}
      <Delay>{AFTER_LOGON}</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">{who}<LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT4H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(str(runner()))}</Command>
      <Arguments>{escape(f'"{AUTO}"')}</Arguments>
      <WorkingDirectory>{escape(str(ROOT))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def as_admin(program: str, args: list[str], verb: str = "runas") -> int | None:
    """用管理员权限运行一个程序并等它结束，返回它的返回码。
    Windows 会弹出「是否允许」的窗口，必须由坐在电脑前的人点「是」；点了「否」就返回 None。"""
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    info = Info()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS：把进程句柄留给我们，好等它结束
    info.lpVerb = verb
    info.lpFile = program
    info.lpParameters = subprocess.list2cmdline(args)
    info.lpDirectory = str(ROOT)
    info.nShow = 0  # 不显示窗口
    shell32, kernel32 = ctypes.windll.shell32, ctypes.windll.kernel32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(Info)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    if not shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return None
    kernel32.WaitForSingleObject(info.hProcess, 120_000)
    code = wintypes.DWORD(1)
    kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    kernel32.CloseHandle(info.hProcess)
    return code.value


def schtasks(args: list[str], ask: bool) -> tuple[bool, str]:
    """运行 schtasks。没权限、又允许问的话，请 Windows 弹窗让人点「是」再来一次。返回（成没成，没成的原因）。"""
    r = run(*args)
    if r.returncode == 0:
        return True, ""
    why = (r.stdout + r.stderr).strip()
    if not denied(r):
        return False, why
    if not ask:
        return False, "Windows 说没有权限（改定时任务要管理员权限）。"
    print("Windows 规定改定时任务要管理员权限。如果弹出「是否允许此应用对你的设备进行更改」的窗口，请点「是」。")
    sys.stdout.flush()
    code = as_admin(runlock.system("schtasks.exe"), args)
    if code is None:
        return False, "你没有点「是」（或者那个窗口被关掉了），所以什么都没有改。"
    return code == 0, "" if code == 0 else f"用管理员权限试了，Windows 还是没接受（返回码 {code}）。"


def registered() -> dict | None:
    """现在登记着的定时任务：运行什么、多久一次、登记在谁名下。没有就返回 None；
    有但是 Windows 不让看，返回 {"error": 原因}。"""
    r = run("/query", "/tn", TASK, "/xml")
    if r.returncode != 0:
        return {"error": "Windows 不让查看这个定时任务（没有权限）。"} if denied(r) else None
    xml = r.stdout

    def tag(name: str, text: str = xml) -> str:
        m = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
        return m.group(1).strip() if m else ""

    command, arguments = unescape(tag("Command")), unescape(tag("Arguments"))
    minute = re.search(r"T\d\d:(\d\d)", tag("StartBoundary", tag("CalendarTrigger")))
    script = arguments.strip().strip('"')
    ours = script.lower().endswith("auto.py")  # 新的设置：直接运行 tools/auto.py。旧的是 cmd.exe /c 定时更新.bat
    gone = [x for x in ((command, script) if ours else ()) if not Path(x).exists()]
    return {"command": command, "arguments": arguments, "minute": int(minute.group(1)) if minute else 0,
            "user": tag("UserId", tag("Principals")),
            "hourly": ours and f"<Interval>{EVERY}</Interval>" in xml and "<LogonTrigger>" in xml,
            "missing": gone[0] if gone else "",
            # 任务被停用了（在「任务计划程序」里右键点过「禁用」）：登记还在，但不会运行
            "disabled": tag("Enabled", tag("Settings")).lower() == "false",
            # 登记的是另一个文件夹里的 auto.py（这个文件夹是后来拷出来或者挪过来的）：跑的是那边的，不是这里的
            "elsewhere": script if ours and not gone and Path(script) != AUTO else ""}


def turn_on(ask: bool) -> int:
    if not AUTO.exists():
        print(f"没有找到 {AUTO}，定时更新没有开启。")
        return 1
    name, sid = me()
    first = (dt.datetime.now() + dt.timedelta(minutes=2)).replace(second=0, microsecond=0)
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "task.xml"
        xml.write_text(task_xml(first, name, sid), encoding="utf-16")
        ok, why = schtasks(["/create", "/tn", TASK, "/xml", str(xml), "/f"], ask)
    now = registered() or {}
    # 不只看 Windows 说「成功」，再把登记上的内容读回来对一遍：运行的是不是这个文件夹里的 auto.py、用的是不是这个 Python
    good = (ok and now.get("hourly") and not now.get("missing") and not now.get("disabled") and Path(now["command"]) == runner()
            and Path(now["arguments"].strip().strip('"')) == AUTO)
    if not good:
        print("没有开启成功。" + (why or now.get("error") or "Windows 没有接受这个定时任务。"))
        print("可以这样再试一次：右键「开启定时更新.bat」→「以管理员身份运行」。")
        if now and not now.get("error"):
            print("原来的定时任务还在。" + ("它还是旧的设置。" if not now.get("hourly") else ""))
        return 1
    print("已开启定时更新" + (f"（登记在 Windows 账号 {name} 名下，只在这个账号登录着的时候运行）。" if name else "。"))
    print(f"以后每个小时的第 {first.minute} 分、以及每次开机登录后 3 分钟，会悄悄检查一次：")
    print("离上次成功更新满 72 小时就自动更新，不满就什么都不做。检查的时候屏幕上不会有任何窗口。")
    due = auto.decide(auto.load(auto.STATE), auto.last_success(), auto.now())[0]
    if due:
        print(f"\n第一次检查在 {first:%H:%M}（两分钟后）。离上次成功更新已经超过 72 小时（或者还没有记录），")
        print("所以到时会马上开始第一次自动更新，大约半个多小时。期间请让 Ego 浏览器开着（要登录着抖音），")
        print("跑完会自动打开一页报告。想看进度：双击「定时更新状态.bat」。")
    else:
        print(f"\n第一次检查在 {first:%H:%M}（两分钟后）。")
        print(auto.status_text())
    print("\n电脑睡眠或关机时不会运行，开机后一小时内补上。")
    return 0


def turn_off(ask: bool) -> int:
    if registered() is None:
        print("定时更新本来就没有开。")
        return 0
    ok, why = schtasks(["/delete", "/tn", TASK, "/f"], ask)
    if not ok or registered() is not None:
        print("没有关掉。" + (why or ""))
        print("可以这样再试一次：右键「关闭定时更新.bat」→「以管理员身份运行」。")
        return 1
    print("已关闭定时更新。之后要更新，双击「更新助手.bat」。")
    return 0


def status() -> int:
    now = registered()
    mode = "off" if not now else "hourly" if now.get("hourly") else "old"
    if not now:
        print("定时更新没有开启。想开的话双击「开启定时更新.bat」。")
    elif now.get("error"):
        print("定时更新好像开着，但是" + now["error"])
        print("右键「定时更新状态.bat」→「以管理员身份运行」可以看到；或者双击「开启定时更新.bat」重新开一次。")
    elif now["missing"]:
        mode = "off"
        print(f"定时更新开着，但它要用的文件不见了：{now['missing']}")
        print("（多半是 Python 重装过，或者这个文件夹挪了地方。）双击「开启定时更新.bat」重新开一次就好。")
    elif now["disabled"]:
        mode = "off"
        print("定时更新登记着，但被停用了（有人在 Windows 的「任务计划程序」里把它禁用了），现在不会运行。")
        print("双击「开启定时更新.bat」重新开一次就好。")
    elif now["elsewhere"]:
        mode = "off"
        print(f"定时更新开着，但它运行的是另一个文件夹里的程序：{now['elsewhere']}")
        print("这个文件夹里的不会自动更新。想让它更新这个文件夹，双击这里的「开启定时更新.bat」重新开一次。")
    elif now["hourly"]:
        print(f"定时更新已开启：每个小时的第 {now['minute']} 分、以及每次开机登录后 3 分钟悄悄检查一次，"
              "离上次成功更新满 72 小时就自动更新。")
        mine = me()[1]
        if mine and now["user"] and now["user"].upper().startswith("S-1-") and now["user"].upper() != mine.upper():
            print("注意：它登记在另一个 Windows 账号名下，只在那个账号登录着的时候运行。"
                  "想换成现在这个账号，双击「开启定时更新.bat」重新开一次。")
    else:
        print("定时更新开着，但还是旧的设置：每 3 天在固定的时间运行一次，那一刻电脑没开就错过了，不会补。")
        print("双击「开启定时更新.bat」换成新的设置（每小时检查一次，错过了会补上）。")
    print(auto.status_text(mode))
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    ask = "--ask" in sys.argv[2:]  # 双击 .bat 的时候才带这个：没权限就请 Windows 弹窗问人
    if sys.platform != "win32":
        print("定时更新只支持 Windows。")
        return 1
    if cmd == "on":
        return turn_on(ask)
    if cmd == "off":
        return turn_off(ask)
    return status()


if __name__ == "__main__":
    sys.exit(main())
