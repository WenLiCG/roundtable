"""GPT：Codex CLI，走 ChatGPT 登录。"""
import json
import re

from . import SeatError, events, quick, tail

# 前三个关掉后，模型就没有读本机文件和运行命令的工具；其余是连接器、插件、钩子和画图。
OFF = ("shell_tool", "unified_exec", "view_image", "apps", "plugins", "hooks", "image_generation")


def call(model, prompt, run):
    argv = ["codex", "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
            "--no-subagents", "-s", "read-only", "-m", model, "-c", 'web_search="live"' if run.web else 'web_search="disabled"',
            "-c", 'model_reasoning_effort="high"', "-c", 'forced_login_method="chatgpt"']
    for feature in OFF:
        argv += ["--disable", feature]
    proc = run([*argv, "-"], stdin=prompt)
    text, error, actual, done = "", None, model, False
    for event in events(proc):
        kind, item = event.get("type"), event.get("item") or {}
        if kind == "item.completed" and item.get("type") == "agent_message":
            text = item.get("text") or text  # 前面的是过程说明，最后一条才是答案
        elif kind == "item.completed" and item.get("type") == "error":
            # 服务端改派型号时只有这一条提示；没有提示就是请求的型号。
            moved = re.match(r"model rerouted: \S+ -> (\S+)", item.get("message") or "")
            actual = moved[1] if moved else actual
        elif kind == "turn.completed":
            done = True
        elif kind == "turn.failed":
            error = (event.get("error") or {}).get("message")
        elif kind == "error":
            error = event.get("message") or error
    if proc.returncode or not done:
        raise SeatError(error or tail(proc))
    return text, actual


def models():
    if quick(["codex", "login", "status"]).returncode:
        raise SeatError("未登录：运行 codex login")
    proc = quick(["codex", "debug", "models"])  # 只取型号目录，不调用模型
    rows = json.loads(proc.stdout)["models"] if proc.returncode == 0 else []
    listed = [(r["slug"], r.get("display_name") or r["slug"]) for r in rows if r.get("visibility") == "list"]
    if not listed:
        raise SeatError("取不到型号列表" + (f"：{tail(proc)}" if proc.returncode else ""))
    return listed
