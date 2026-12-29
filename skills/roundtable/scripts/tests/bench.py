"""测试台：在同一个进程里运行 discuss.py，席位是假的 CLI，按各家的真实输出格式应答。不联网、不调用模型。"""
import atexit
import contextlib
import fcntl
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[4]
TMP = Path(tempfile.mkdtemp(prefix="roundtable-test-"))
WS, BIN = TMP / "ws", TMP / "bin"  # 工作区的副本；假 CLI 所在的目录
CLIS = ("codex", "claude", "agy", "hermes", "openclaw")

# 一个文件扮演所有 CLI：按程序名决定输出格式，按 FAULTS 决定哪一次调用出什么问题。
FAKE = r'''#!%(python)s
import fcntl, json, os, re, sys, time
from pathlib import Path
name, argv = Path(sys.argv[0]).name, sys.argv[1:]
log = Path(os.environ["CALLS"])
def flag(key): return argv[argv.index(key) + 1]
if argv[:2] == ["login", "status"]: sys.exit(0)
if argv[:2] == ["auth", "status"]: print('{"loggedIn": true, "authMethod": "claude.ai"}'); sys.exit(0)
if argv[:2] == ["auth", "list"]: print("xai-oauth (1 credentials):"); sys.exit(0)
if argv == ["debug", "models"]:
    print(json.dumps({"models": [{"slug": "gpt-test", "display_name": "GPT Test", "visibility": "list"}, {"slug": "gpt-old", "visibility": "hide"}]})); sys.exit(0)
if argv == ["models"]: print("Fetching...\ngemini-test-low\tLow\ngemini-test-high\tHigh\ngemini-orchestrator\tO"); sys.exit(0)
prompt = Path(flag("--message-file")).read_text() if name == "openclaw" else sys.stdin.read()
if name == "agy": prompt = json.loads(prompt)["message"]["content"]
model = flag("--model") if "--model" in argv else flag("-m")
seat = re.search(r"讨论者 ([A-F])", prompt); turn = re.search(r"第 (\d) 轮", prompt)
kind = "stance" if "严格 JSON 数组" in prompt else f"r{turn[1] if turn else 1}"
who = seat[1] if seat else model
pro = re.search(r"任务：(\S+)（第 \d+ 次）", prompt)  # Pro 的任务包；kind 就是任务编号，例如 R0-A、JUDGE
if pro: kind, who = pro[1], ""
with log.open("a+") as f:  # 几席会同时写这份日志，不加锁就会读到别人写了一半的行
    fcntl.flock(f, fcntl.LOCK_EX)
    f.write(json.dumps({"cli": name, "model": model, "kind": kind, "who": who, "argv": argv, "prompt": prompt, "cwd": os.getcwd(), "cwd_files": os.listdir("."), "pid": os.getpid(), "env": sorted(os.environ)}, ensure_ascii=False) + "\n")
    f.seek(0)
    mine = [json.loads(l) for l in f.read().splitlines()]
nth = sum(c["who"] == who and c["kind"] == kind for c in mine)
fault = json.loads(os.environ.get("FAULTS", "{}")).get(f"{kind}-{who}".rstrip("-"), [])
fault = fault[nth - 1] if nth <= len(fault) else (fault[-1] if fault and fault[-1].endswith("!") else "")
fault = fault.rstrip("!")
if fault == "hang": time.sleep(60)
time.sleep(float(os.environ.get("DELAY", "0")))
def pro_reply():
    """只凭提示词作答：该附的材料没附上，这里就找不到，整次调用失败。"""
    me = kind[-1]; files = re.findall(r"(?m)^<<<附件：(\S+)>>>\n(.*?)\n<<<附件完>>>$", prompt, re.S); given = {Path(p).name: t for p, t in files}
    if kind.startswith("HELPER-"): return ["1｜文档｜https://docs.example.com/limits｜官方文档｜写了上限\n2｜论坛｜https://gone.example.com/x｜从业者经验｜一个帖子\n"]
    if kind.startswith("R0-"):
        page = re.search(r"<<<网页：(\S+)>>>\n(.*?)\n<<<网页完>>>", prompt, re.S)
        url, quote = (page[1], page[2]) if page and "取不到" not in page[2] else next((p, t) for p, t in files if "/materials/" in p)
        ev = {"id": me + "-E1", "claims": [me + "-P1"], "title": "说明", "url": url, "origin": "官方", "type": "官方文档", "quote": quote.splitlines()[0]}
        if fault == "url": ev["url"] = "https://external.example.com/limits"
        rows = [ev, {"id": me + "-E2", "claims": [me + "-P1"], "title": "常识", "type": "无来源推理"}]
        out = "\n".join(json.dumps(x, ensure_ascii=False, indent=1 if fault == "pretty" else None) for x in rows)
        if fault == "array": out = "```json\n" + json.dumps(rows, ensure_ascii=False) + "\n```"
        if fault == "badjson": out = '{"id": "' + me + '-E1", "type": 官方}'
        return ["".join(f"## {h}\n{t}\n" for h, t in (("当前完整立场", f"选甲。依赖 {me}-P1，证据 {me}-E1。"), ("主张", f"{me}-P1｜上限是 0｜事实｜高｜{me}-E1"), ("证据清单", "2 条"),
                ("假设与未知", "无"), ("风险与备选", "无"), ("什么发现会改变我的结论", "文档改了"))), out, *(["# 草稿\n正文甲\n"] if "FILE 3" in prompt else [])]
    if re.match(r"R\d", kind):
        assert "席位 A" in given["positions.md"] and "K1" in given["disputes.md"], list(given)
        k, e = re.search(r"(?m)^- (K\d+) .*支持 (E\d+)", given["ledger.md"]).groups()
        return ["".join(f"## {h}\n{t}\n" for h, t in (("逐条回应", f"{k}｜接受｜{e}"), ("新贡献", "无新贡献"), ("立场变更记录", "维持"), ("当前完整立场", f"维持，依赖 {k}。"),
                ("修订清单", "第 2 节补上出处"), ("未决问题", "无"), ("输入覆盖", "完整"))), None, *(["# 草稿\n正文乙\n"] if "FILE 3" in prompt else [])]
    if kind.startswith("FINAL-"): return ["# 草稿\n整理后的正文\n"]
    if kind.startswith("VERIFY-"):
        path, text = next((p, t) for p, t in files if "/materials/" in p)
        return ["## 结论\n属实\n## 依据\n略\n## 仍未解决\n无\n", json.dumps({"id": f"V{me}-E1", "claims": ["K1"], "title": "手册", "url": path, "origin": "官方", "type": "官方文档", "quote": text.splitlines()[0]}, ensure_ascii=False)]
    if kind == "JUDGE":
        assert "src-01.txt" in given and "判定表" in prompt, list(given)
        ids = [n.removeprefix("方案") for n in re.search(r"逐一列出材料里的全部方案（([^）]+)）", prompt)[1].split("、")]
        data = {"claims": [{"id": "K1", "support": "强", "counter": "无", "premises": [], "label": "稳固", "condition": "", "evidence": ["E1"]}],
                "options": [{"id": n, "hard_constraints_ok": True, "failed_constraints": [], "necessary": ["K1"]} for n in ids], "chosen": ids[0], "status": "可推荐",
                "must_fix": [{"id": "M1", "kind": "设计", "text": "补一句"}] if "draft-" in " ".join(given) else [],
                "objections": [{"target": "K1", "issue": "只核对了一处", "affects": ["K1"], "impact": "改变判定"}] if fault == "object" else []}
        return ["".join(f"## {h}\n内容\n" for h in ("主张判定", "方案检查", "选择与理由", "设计选择默认值", "少数意见与改判条件", "自测方案", "台账异议", "底稿与修正清单")) +
                "## 结论数据\n```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n"]
    if kind == "REVIEW": return [f"## 问题清单\n{given['plan.md'].strip()}：通过\n## 结论\n可交付\n"]
    sys.exit(f"不认识的任务 {kind}")

if pro:
    text = "".join(f"<<<FILE {i}>>>\n{body}\n" for i, body in enumerate(pro_reply(), 1) if body is not None)
    if fault == "unmarked": text = re.sub(r"<<<FILE \d>>>\n", "", text)
    if fault == "missing": text = re.sub(r"## 主张\n.*\n", "", text)
    if fault == "bold": text = re.sub(r"(?m)^## (.+)", r"**\1**：", text)
    if fault == "nested": text = re.sub(r"(?m)^(## (?:当前完整立场|主张判定))\n(.*)", r"\1\n## 结论\n\2\n## 核心理由\n这一段也要给裁判看。", text)
    if fault == "fence": text = re.sub(r"(<<<FILE 1>>>\n)(.*?)(?=<<<FILE 2>>>)", r"\1```markdown\n\2```\n", text, flags=re.S)
    if fault == "closed": text = re.sub(r"(?s)<<<(FILE \d)>>>(.*?)(?=<<<FILE|\Z)", r"<<<\1：说明>>>\2<<<\1完>>>\n以上内容仅供参考。\n", text)
    if fault == "outline": text = "先列清单：\n<<<FILE 1>>> 正文\n<<<FILE 2>>> 证据\n正文如下：\n\n" + text
    if fault == "tight": text = text.replace("## ", "##")
    if fault == "sources": text = text.rstrip() + ("" if "<<<FILE 2>>>" in text else "\n<<<FILE 2>>>") + "\n\nSources:\n- [文档](https://docs.example.com/limits)\n"
    if fault == "echo": text = re.sub(r"(<<<FILE (\d)>>>)\n", r"**\1**　第 \2 个文件\n", text)
elif kind == "stance":
    text = json.dumps([{"reference": i + 1, "status": "同意", "reason": "结论一致", "differences": [], "style": []} for i in range(prompt.count("【参考 "))], ensure_ascii=False)
    if fault == "fenced": text = "```json\n" + text + "\n```"
elif seat:
    heads = ([] if kind == "r1" else ["对其他答案的意见", "修改记录"]) + ["结论", "完整回答", "关键依据", "不确定与前提"] + ([] if kind == "r1" else ["仍存在的分歧"])
    if fault == "missing": heads.remove("关键依据")
    text = "\n".join(f"## {h}\n{who} {kind} 的{h}\n" for h in heads)
    if fault == "fence": text = "```markdown\n" + text + "\n```"
    if fault == "h3": text = text.replace("## ", "### ")
    if fault == "bold": text = re.sub(r"## (.+)", r"**\1**：", text)
    if fault == "preamble": text = "好的，下面是答案。\n\n" + text
    if fault == "linesep": text = text.replace("完整回答\n", "完整回答\n甲\u2028乙\x85丙，")
else:
    text = f"## 结论\n{who} {kind} 选甲。\n\n## 完整回答\n{who} {kind} 全文。" + ("\n\n## 本轮修改\n没有变" if kind != "r1" else "")
error = {"quota": "usage limit reached"}.get(fault)
served = "older-model" if fault == "switched" else model
if fault == "empty": text = ""
out = lambda *rows: print("\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
if fault == "garbage": print("panic: not json"); sys.exit(1)
if name == "codex":
    if error: out({"type": "turn.failed", "error": {"message": error}}); sys.exit(1)
    if fault == "switched": out({"type": "item.completed", "item": {"type": "error", "message": f"model rerouted: {model} -> {served} (Reason)"}})
    out({"type": "item.completed", "item": {"type": "error", "message": "Falling back from WebSockets to HTTPS transport."}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "我先查一下。"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": text}}, {"type": "turn.completed"})
elif name == "claude":
    if error: out({"type": "result", "subtype": "success", "is_error": True, "result": error}); sys.exit(1)
    out({"type": "system", "subtype": "init", "model": model}, {"type": "assistant", "message": {"model": model, "content": [{"type": "tool_use"}]}},
        {"type": "assistant", "message": {"model": served + ("" if fault == "switched" else "-20261201"), "content": [{"type": "text", "text": text}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": text, "modelUsage": {"claude-small": {}, model: {}, served: {}}})
elif name == "agy":
    out({"event": "init", "init": {"model": model}}, {"event": "result", "result":
        {"status": "ERROR", "error": error} if error else {"status": "SUCCESS", "response": text}})
elif name == "hermes":
    Path(flag("--usage-file")).write_text(json.dumps({"provider": flag("--provider"), "model": served}))
    out({"type": "system", "subtype": "init", "model": model}, {"type": "result", "exit_code": 1 if error else 0, "text": text, **({"error": error} if error else {})})
elif name == "openclaw":
    provider, _, short = model.partition("/")
    out({"ok": not error, "status": "error" if error else "ok", "final": text, "provider": provider, "model": short, **({"error": {"message": error}} if error else {})})
''' % {"python": sys.executable}

atexit.register(shutil.rmtree, TMP, ignore_errors=True)
for part in ("skills", "lite", "plus", "pro"):
    shutil.copytree(ROOT / part, WS / part, ignore=shutil.ignore_patterns("__pycache__", "runs", "debates", ".host", "*.local.json"))
shutil.copy(ROOT / "settings.json", WS)
sys.path.insert(0, str(WS / "skills/roundtable/scripts"))
import discuss  # noqa: E402
from discuss import pro, rt, seats  # noqa: E402


class Bench(unittest.TestCase):
    def setUp(self):
        for folder in ("lite/runs", "plus/runs", "pro/debates", "pro/.host"):
            shutil.rmtree(WS / folder, ignore_errors=True)
        for file in WS.rglob("*.local.json"):
            file.unlink()
        shutil.rmtree(BIN, ignore_errors=True)
        BIN.mkdir()
        for name in CLIS:
            (BIN / name).write_text(FAKE)
            (BIN / name).chmod(0o755)
        self.tmp = Path(tempfile.mkdtemp(dir=TMP))
        self.calls = self.tmp / "calls.jsonl"
        self.question = self.tmp / "q.md"
        self.question.write_text("家里存照片，选甲还是乙？")
        env = mock.patch.dict(os.environ, {"TMPDIR": str(self.tmp), "PATH": f"{BIN}:/usr/bin:/bin", "CALLS": str(self.calls), "OPENAI_API_KEY": "x",
                                           "ANTHROPIC_API_KEY": "x", "CLAUDE_CODE_USE_BEDROCK": "1"})
        for patch in (env, mock.patch.object(seats, "exit_on_signal")):
            patch.start()
            self.addCleanup(patch.stop)

    def cmd(self, *args, code=0, faults=None):
        """在本进程里运行一条 discuss.py 命令，返回它打印的全部文字。"""
        return self.main(discuss.main, args, code, faults)

    def main(self, func, args, code=0, faults=None):
        out = io.StringIO()
        with mock.patch.dict(os.environ, FAULTS=json.dumps(faults or {})), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                got = func([str(a) for a in args])
            except SystemExit as exc:
                got = exc.code
        self.assertEqual(got or 0, code, out.getvalue())
        return out.getvalue()

    def new(self, *models, mode="plus", rounds=2):
        models = models or ("codex/gpt-test", "claude/claude-test", "agy/gemini-test-high")
        chosen = [x for s, m in zip("ABCDEF", models) for x in ("--seat", f"{s}={m}")]
        self.new_output = self.cmd("new", "--mode", mode, "--rounds", rounds, *chosen, "--question-file", self.question)
        return self.made(self.new_output)

    def made(self, out):
        return Path(re.search(r"场次目录：(.+)", out)[1])

    def stopped(self, args, ready, faults):
        """另起进程运行 args，等到 ready() 成立时用 stop 停掉它；返回 stop 打印的文字。"""
        proc = subprocess.Popen([sys.executable, "-I", discuss.SCRIPT, *map(str, args)], env={**os.environ, "FAULTS": json.dumps(faults)},
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)
        until = time.monotonic() + 20
        while not ready():
            self.assertLess(time.monotonic(), until, "等不到预期状态")
            time.sleep(0.05)
        self.assertIn("正在跑", self.cmd("status"))
        self.assertIn("这一场正在跑", self.cmd(*args, code=2))
        out = self.cmd("stop")
        self.assertEqual(proc.wait(5), 130)
        self.assertIn("没有在跑", self.cmd("status", args[1]))
        return out

    def log(self):
        if not self.calls.exists():
            return []
        with self.calls.open() as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            return [json.loads(x) for x in f.read().splitlines()]

    def data(self, run):
        return json.loads((run / "run.json").read_text())

    def finish(self, run):
        digest = run / "digest.md"
        digest.write_text(re.sub(r"（待填[^\n]*", "已填", digest.read_text()))
        self.main(rt.main, ("finish", run, "--summary-only"))
        return (run / "final.md").read_text()
