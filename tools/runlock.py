"""几个工具共用的小东西：同一时间只让一个更新在跑的锁、Windows 自带程序的完整路径、
启动别的程序时不弹黑窗口、等它的时候不会被它拖住。

更新助手和定时更新都会改 data/dramas.json，用的还是同一个浏览器任务，两个同时跑会互相打架。
这里拿一个上了锁的文件当「正在运行」的牌子：进程一结束（哪怕是被强行结束、电脑突然关机），
系统会自动把锁放开，不会留下一块摘不掉的牌子。
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

# 启动别的程序（git、taskkill、ego-browser）时带上它，就不会在屏幕上闪出一个黑窗口。
# 定时更新是用没有窗口的 pythonw 跑的，不带的话每启动一个程序都会弹一下。
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def system(name: str) -> str:
    """Windows 自带的程序（schtasks、taskkill、whoami）用完整路径去运行，
    不靠「在当前文件夹和 PATH 里找」：项目文件夹里万一有个同名文件，不该被当成系统程序运行。"""
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / name)


def kill_tree(pid: int) -> None:
    """结束一个自己启动的程序，连同它启动的子进程。别的不碰。"""
    if os.name == "nt":
        subprocess.run([system("taskkill.exe"), "/PID", str(pid), "/T", "/F"], check=False, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def stop(proc: subprocess.Popen, tree: bool = True) -> None:
    """停掉自己启动的程序，等它退出。tree=False 时只停它本身，不动它启动的子进程。"""
    if tree:
        kill_tree(proc.pid)
    else:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass


def call(cmd: list[str], timeout: float, tree: bool = True, **kw) -> tuple[int | None, str]:
    """运行一个程序，最多等 timeout 秒，返回（返回码，它说的话）。到时间还没完就停掉它，返回码是 None；启动不了也是 None。
    它说的话接到一个临时文件里，不用管道：用管道的话，它要是留下一个还开着的子进程
    （比如 git 叫起来的联网程序、ego-browser 叫起来的浏览器），这边会一直傻等到那个子进程也退出。"""
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                    creationflags=NO_WINDOW, **kw)
        except OSError as e:
            return None, str(e)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            stop(proc, tree)
            code = None
        out.seek(0)
        return code, out.read().decode("utf-8", "replace")


def write_json(path: Path, data, indent: int | None = 1) -> None:
    """把一份记录写进文件：先写到旁边的临时文件，再整个换上去。这样中途断电、进程被结束，
    原来的文件要么还是旧的、要么已经是新的，不会剩下半截。
    换的那一下，别的程序（杀毒软件、正在看状态的窗口）要是刚好开着这个文件，Windows 会说「拒绝访问」，等一下再试几次。"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.1)


def hold(path: Path):
    """拿到锁就返回打开着的文件（留着别关，关了就等于放开）；别人正拿着就返回 None。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")  # noqa: SIM115  要一直开着
    try:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f
