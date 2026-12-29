"""Hermes 里已登录、又没有独立 CLI 的模型，例如 Grok。型号写成 hermes/<provider>/<model>。

能不能打开网页，要看本机 Hermes 有没有配置网页读取（web.extract_backend）。按不能处理，配没配置都能用。
"""
import json
from pathlib import Path

from . import SeatError, events, quick, tail

OPENS_PAGES = False

# 只列常用的；其他 provider 和型号可以在表单里手动填写。
MODELS = {"xai-oauth": (("grok-4.6", "Grok 4.6"), ("grok-4.5", "Grok 4.5"))}


def call(model, prompt, run):
    provider, _, name = model.partition("/")
    usage = Path(run.cwd, "usage.json")
    # 不检索时只给本轮待办工具；不传 -t 会加载默认工具。--ignore-rules 不带入本机的记忆、AGENTS.md 和人设。
    # 不要加 --source：回合在网关里执行，只有默认的一次性会话会在本进程被停掉时一起中断，其他来源会继续生成。
    proc = run(["hermes", "--usage-file", str(usage), "chat", "--query-file", "-", "--format", "stream-json", "--ignore-rules",
                "-t", "web" if run.web else "todo", "--reasoning", "high", "--provider", provider, "-m", name], stdin=prompt)
    result = next((e for e in events(proc) if e.get("type") == "result"), {})
    if proc.returncode or result.get("exit_code") != 0 or result.get("error"):
        raise SeatError(result.get("error") or tail(proc))
    # 事件里的型号只是请求的回显；换用备用模型时，只有用量文件写着真正作答的那个。
    served = json.loads(usage.read_text(encoding="utf-8")) if usage.is_file() else {}
    known = served.get("provider") and served.get("model")
    return result.get("text"), f"{served['provider']}/{served['model']}" if known else None


def models():
    logged_in = {line.split(" ", 1)[0] for line in quick(["hermes", "auth", "list"]).stdout.splitlines() if "credentials)" in line}
    rows = [(f"{p}/{m}", note) for p, items in MODELS.items() if p in logged_in for m, note in items]
    if not rows:
        raise SeatError("Hermes 里没有可用的其他登录")
    return rows
