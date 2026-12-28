"""Gemini（及套餐内的其他型号）：Antigravity CLI，走 Google 登录。

命令行版只有搜索工具，不能打开网页（1.6.1 实测），所以这一席引用的网页通常会标「未核实」。
"""
import json
from pathlib import Path

from . import SeatError, events, quick, tail

# 自定义 agent 的 tools 是白名单，模型只看得到搜索；下面的 deny 是第二道。
AGENT = """---
name: roundtable-seat
description: Roundtable 席位
tools: [search_web]
excludeDefaultComponents: true
subagent: false
---

按用户给出的任务直接作答，需要时联网搜索。
"""
SETTINGS = {"useG1Credits": False, "enableTerminalSandbox": True, "permissions": {  # useG1Credits：不用套餐外的付费点数
    "deny": ["command(*)", "read_file(*)", "write_file(*)", "mcp(*)", "read_url(*)", "execute_url(*)", "download_url(*)"]}}


def call(model, prompt, run):
    agent = Path(run.cwd, ".agents/agents/roundtable-seat.md")
    agent.parent.mkdir(parents=True)
    agent.write_text(AGENT, encoding="utf-8")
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
    return result.get("response"), result.get("model") or actual


def models():
    proc = quick(["agy", "models"], timeout=60)
    rows = [line.split("\t") for line in proc.stdout.splitlines() if "\t" in line]
    if proc.returncode or not rows:
        raise SeatError("未登录或无法取得型号列表：运行 agy 登录")
    rows = [(r[0].strip(), r[1].strip()) for r in rows if "orchestrator" not in r[0]]
    return sorted(rows, key=lambda r: not r[0].endswith("-high"))  # 同系列先列 high
