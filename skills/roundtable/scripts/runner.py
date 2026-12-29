"""一场讨论同一时间只由一个进程跑。它在不在，看它占着的锁：进程一结束，锁就自动释放。三种模式共用。"""
from __future__ import annotations

import contextlib
import fcntl
import os
from pathlib import Path

import seats


@contextlib.contextmanager
def running(run: Path):
    """占住这一场。收到停止信号就立即退出，连同进行中的调用。"""
    with (run / "runner.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("这一场正在跑") from None
        lock.truncate(0)
        lock.write(str(os.getpid()))
        lock.flush()
        seats.exit_on_signal()
        yield


def pid(run: Path) -> int | None:
    """正在跑这一场的进程号；没有在跑时是 None。"""
    if not (run / "runner.lock").is_file():
        return None
    with (run / "runner.lock").open(encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return None
        except BlockingIOError:
            return int(lock.read())
