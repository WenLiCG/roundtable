"""OpenClaw：provider/model 形式的型号都走这里，OpenClaw 自己的 Lite 也用它。

命令和参数沿用 Lite 1.0.0 的写法；改成共用以后只用替身测过，还没有在真机上跑过。
"""
import json
import os
import shutil
from pathlib import Path

from . import SeatError, tail

NODE_BIN = Path.home() / ".openclaw/tools/node/bin"  # 后台服务的 PATH 里没有它


def openclaw_bin() -> str:
    return shutil.which("openclaw", path=child_env()["PATH"]) or "openclaw"


def child_env() -> dict:
    """它的模型可能就靠环境里的密钥，所以不去掉。"""
    return {**os.environ, "PATH": f"{NODE_BIN}{os.pathsep}{os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"}


def call(model, prompt, run):
    task = Path(run.cwd, "task.md")
    task.write_text(prompt, encoding="utf-8")
    proc = run([openclaw_bin(), "agent", "exec", "--model", model, "--json", "--timeout", str(run.timeout or 172_800), "--cwd", run.cwd,
                "--message-file", str(task)], env=child_env())
    try:
        doc = json.loads(proc.stdout)
    except ValueError:
        raise SeatError(tail(proc)) from None
    if proc.returncode or doc.get("ok") is not True:
        error = doc.get("error")
        raise SeatError((error.get("message") if isinstance(error, dict) else error) or doc.get("status") or tail(proc))
    known = doc.get("provider") and doc.get("model")
    return doc.get("final"), f"{doc['provider']}/{doc['model']}" if known else None
