"""OpenClaw：provider/model 形式的型号都走这里。

只按官方文档的 JSON 格式用替身测过，还没有在真机上跑过。OpenClaw 里现有的 Lite、Plus、Pro 不经过这个文件，
各自的派发方式没有变；确认可用后再让它们改用 discuss.py。
"""
import json
import os

from . import SeatError, tail


def call(model, prompt, run):
    # 先让 OpenClaw 自己按时限收尾，外层多留 5 分钟兜底。
    proc = run(["openclaw", "agent", "exec", "--model", model, "--json", "--timeout", str(run.timeout), "--cwd", run.cwd,
                "--message-file", "-"], stdin=prompt, grace=300, env=os.environ)  # 它的模型可能就靠环境里的密钥
    try:
        doc = json.loads(proc.stdout)
    except ValueError:
        raise SeatError(tail(proc)) from None
    if proc.returncode or doc.get("ok") is not True:
        raise SeatError((doc.get("error") or {}).get("message") or doc.get("status") or tail(proc))
    known = doc.get("provider") and doc.get("model")
    return doc.get("final"), f"{doc['provider']}/{doc['model']}" if known else None
