"""定时更新的开关：让 Windows 每 72 小时自动运行一次更新助手。

    python tools/schedule.py on       开启（已开启的话会按现在的时间重新排）
    python tools/schedule.py off      关闭
    python tools/schedule.py status   看看现在开没开、下次什么时候跑

平时不用敲命令，双击根目录的「开启定时更新.bat」或「关闭定时更新.bat」就行。

开启后 Windows 的「任务计划程序」里会多一项 DramaScoutUpdate：
  - 每 3 天（72 小时）运行一次根目录的「定时更新.bat」，做的事和双击「更新助手.bat」一样；
  - 到点时电脑没开，下次开机登录后会补跑；
  - 只在你登录着 Windows 时运行，因为要用你已登录抖音的 Ego 浏览器；
  - 抖音弹出验证时助手会停下，等你手动通过后再双击一次「更新助手.bat」。
"""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

TASK = "DramaScoutUpdate"
ROOT = Path(__file__).resolve().parent.parent
BAT = ROOT / "定时更新.bat"
EVERY_DAYS = 3  # 72 小时


def task_xml(first_run: dt.datetime) -> str:
    desc = "剧探 DramaScout：每 72 小时运行一次更新助手，读抖音上的新集和热度，更新网站并发布。不想要了双击「关闭定时更新.bat」。"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{escape(desc)}</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{first_run:%Y-%m-%dT%H:%M:%S}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>{EVERY_DAYS}</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT3H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>cmd.exe</Command>
      <Arguments>{escape(f'/c "{BAT}"')}</Arguments>
      <WorkingDirectory>{escape(str(ROOT))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _text(raw: bytes) -> str:
    """schtasks 的输出跟着窗口的编码走：可能是 UTF-8，也可能是系统默认的中文编码。"""
    for enc in ("utf-8", "oem", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def run(*args: str) -> subprocess.CompletedProcess:
    r = subprocess.run(["schtasks", *args], capture_output=True)
    r.stdout, r.stderr = _text(r.stdout), _text(r.stderr)
    return r


def turn_on() -> int:
    if not BAT.exists():
        print(f"没有找到 {BAT.name}，定时更新没有开启。")
        return 1
    first = (dt.datetime.now() + dt.timedelta(hours=72)).replace(second=0, microsecond=0)
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "task.xml"
        xml.write_text(task_xml(first), encoding="utf-16")
        r = run("/create", "/tn", TASK, "/xml", str(xml), "/f")
    if r.returncode != 0:
        print("没有开启成功。Windows 的回答是：")
        print((r.stdout + r.stderr).strip())
        print("可以试试：右键「开启定时更新.bat」→ 以管理员身份运行。")
        return 1
    print(f"已开启：每 72 小时自动更新一次。第一次在 {first:%m 月 %d 日 %H:%M}。")
    print("到点时电脑没开，会在下次开机登录后补跑；需要 Ego 浏览器保持登录抖音。")
    return 0


def turn_off() -> int:
    r = run("/delete", "/tn", TASK, "/f")
    if r.returncode != 0:
        print("没有找到定时更新这一项，可能本来就没开。")
        return 0
    print("已关闭定时更新。之后要更新，双击「更新助手.bat」。")
    return 0


def status() -> int:
    r = run("/query", "/tn", TASK, "/fo", "list")
    if r.returncode != 0:
        print("定时更新没有开启。")
        return 0
    print("定时更新已开启：")
    print(r.stdout.strip())
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if sys.platform != "win32":
        print("定时更新只支持 Windows。")
        return 1
    return {"on": turn_on, "off": turn_off, "status": status}.get(cmd, status)()


if __name__ == "__main__":
    sys.exit(main())
