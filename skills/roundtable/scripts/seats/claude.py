"""Claude：Claude Code CLI，走 claude.ai 登录。

它的 WebFetch 由一个小模型读网页，只返回转述，引文最多 125 个字符（2.1.358 的程序里写明）。所以这一席拿不到能逐字摘录的原文。
"""
import json
import re

from . import SeatError, events, quick, tail

OPENS_PAGES = False

WEB = "WebSearch,WebFetch"
# CLI 不提供型号列表；出了新型号在这里加一行，表单里也可以手动填写。
MODELS = (("claude-sonnet-5-6", "Claude Sonnet 5.6"), ("claude-opus-5-6", "Claude Opus 5.6（更费额度）"),
          ("claude-fable-5-2", "Claude Fable 5.2（更费额度）"), ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
          ("claude-opus-5-5", "Claude Opus 5.5"), ("claude-haiku-4-5", "Claude Haiku 4.5（最省额度）"))


def call(model, prompt, run):
    # --tools 决定模型看得到哪些工具，--allowedTools 让这两个不再询问；其余一律拒绝。
    tools = [WEB, "--allowedTools", WEB] if run.web else [""]
    proc = run(["claude", "-p", "--model", model, "--effort", "high", "--output-format", "stream-json", "--verbose",
                "--restricted", "--safe-mode", "--tools", *tools, "--strict-mcp-config",
                "--setting-sources", "", "--permission-mode", "dontAsk", "--permission-prompts", "none",
                "--disable-slash-commands", "--no-session-persistence", "--no-chrome"], stdin=prompt)
    actual, result = None, {}
    for event in events(proc):
        if event.get("type") == "assistant":
            actual = event["message"].get("model")  # 每条回答都带着作答的型号，最后一条就是答案
        elif event.get("type") == "result":
            result = event
    if proc.returncode or result.get("is_error") or result.get("subtype") != "success":
        raise SeatError(result.get("result") or result.get("error") or result.get("subtype") or tail(proc))
    if actual and re.fullmatch(re.escape(model) + r"-\d{8}", actual):
        actual = model  # 接口有时返回带日期的全名，是同一个型号
    return result.get("result"), actual


def models():
    status = json.loads(quick(["claude", "auth", "status", "--json"]).stdout or "{}")
    if not status.get("loggedIn") or status.get("authMethod") != "claude.ai":
        raise SeatError("未用 claude.ai 账号登录：运行 claude 后执行 /login")
    return list(MODELS)
