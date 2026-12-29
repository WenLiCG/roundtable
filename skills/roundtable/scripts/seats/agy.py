"""Gemini（及套餐内的其他型号）：Antigravity CLI，走 Google 登录。

命令行版只有搜索工具，不能打开网页（1.6.1 实测）。Lite 和 Plus 里，这一席引用的网页通常会标「未核实」；Pro 由脚本取回原文附给它。
"""
import http.client
import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import SeatError, events, quick, tail

OPENS_PAGES = False

# 自定义 agent 的工具白名单只在需要检索时开放搜索。
AGENT = """---
name: roundtable-seat
description: Roundtable 席位
tools: [{tools}]
excludeDefaultComponents: true
subagent: false
---

按用户给出的任务直接作答。
"""
SETTINGS = {"useG1Credits": False, "enableTerminalSandbox": True, "permissions": {  # useG1Credits：不用套餐外的付费点数
    "deny": ["command(*)", "read_file(*)", "write_file(*)", "mcp(*)", "read_url(*)", "execute_url(*)", "download_url(*)"]}}

# 搜索工具给的是 Google 的跳转链接：过一阵就失效，还会让其他席位认出这是 Gemini。
JUMP = re.compile(r"https://vertexaisearch\.cloud\.google\.com/grounding-api-redirect/[\w=-]+", re.ASCII)  # 后面紧跟的汉字不算


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # 只要目标地址，不去打开它


def _target(link):
    try:
        urllib.request.build_opener(_Stay).open(link, timeout=15).close()
    except urllib.error.HTTPError as reply:
        reply.close()
        where = reply.headers.get("Location") or ""
        return where if re.fullmatch(r"https?://\S+", where) else link
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return link


def real_links(text):
    """把跳转链接换成真实网址；换不了的保留原样。"""
    links = list(dict.fromkeys(JUMP.findall(text)))
    with ThreadPoolExecutor(8) as pool:
        real = dict(zip(links, pool.map(_target, links)))
    return JUMP.sub(lambda m: real[m[0]], text)


def call(model, prompt, run):
    agent = Path(run.cwd, ".agents/agents/roundtable-seat.md")
    agent.parent.mkdir(parents=True)
    agent.write_text(AGENT.format(tools="search_web" if run.web else ""), encoding="utf-8")
    # 提示词走标准输入：互审轮的材料可能超过命令行参数的长度上限。
    proc = run(["agy", "--no-server", "--agent", "roundtable-seat", "--settings", json.dumps(SETTINGS), "--disable-slash-commands",
                "--model", model, "--input-format", "stream-json", "--output-format", "stream-json"],
               stdin=json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n")
    actual, result = None, {}
    for event in events(proc):
        if event.get("event") == "init":
            actual = event["init"].get("model")  # 只是启动参数的回显，agy 不报告作答型号；型号不可用时它会报错
        elif event.get("event") == "result":
            result = event["result"]
    if proc.returncode or result.get("status") != "SUCCESS":
        raise SeatError(result.get("error") or tail(proc))
    text = result.get("response") or ""
    return (real_links(text) if run.web else text), result.get("model") or actual


def models():
    proc = quick(["agy", "models"])
    rows = [line.split("\t") for line in proc.stdout.splitlines() if "\t" in line]
    if proc.returncode or not rows:
        raise SeatError("未登录或无法取得型号列表：运行 agy 登录")
    rows = [(r[0].strip(), r[1].strip()) for r in rows if "orchestrator" not in r[0]]
    return sorted(rows, key=lambda r: not r[0].endswith("-high"))  # 同系列先列 high
