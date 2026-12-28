"""discuss.py 与 seats/ 的端到端测试：用假的 CLI 按各家的真实输出格式应答，不联网、不调用模型。"""
import fcntl
import importlib.util
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
NOISE = shutil.ignore_patterns("__pycache__", "runs", "work", "debates", ".git", "*.local.json")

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
prompt = sys.stdin.read()
if name == "agy": prompt = json.loads(prompt)["message"]["content"]
model = flag("--model") if "--model" in argv else flag("-m")
seat = re.search(r"讨论者 ([A-F])", prompt); turn = re.search(r"第 (\d) 轮", prompt)
kind = "stance" if "严格 JSON 数组" in prompt else f"r{turn[1] if turn else 1}"
who = seat[1] if seat else model
with log.open("a+") as f:  # 几席会同时写这份日志，不加锁就会读到别人写了一半的行
    fcntl.flock(f, fcntl.LOCK_EX)
    f.write(json.dumps({"cli": name, "model": model, "kind": kind, "who": who, "argv": argv, "prompt": prompt, "cwd": os.getcwd(), "cwd_files": os.listdir("."), "pid": os.getpid(), "env": sorted(os.environ)}, ensure_ascii=False) + "\n")
    f.seek(0)
    mine = [json.loads(l) for l in f.read().splitlines()]
nth = sum(c["who"] == who and c["kind"] == kind for c in mine)
fault = json.loads(os.environ.get("FAULTS", "{}")).get(f"{kind}-{who}", [])
fault = fault[nth - 1] if nth <= len(fault) else (fault[-1] if fault and fault[-1].endswith("!") else "")
fault = fault.rstrip("!")
if fault == "hang": time.sleep(60)
time.sleep(float(os.environ.get("DELAY", "0")))
if kind == "stance":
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
    if fault == "template": text = text.replace("## 关键依据", "### 修改记录\n这是正文里的模板小节\n\n## 关键依据")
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


class DiscussTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="discuss-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        for part in ("skills", "lite", "plus", "pro"):
            shutil.copytree(ROOT / part, self.ws / part, ignore=NOISE)
        shutil.copy(ROOT / "settings.json", self.ws)
        self.script = self.ws / "skills/roundtable/scripts/discuss.py"
        self.script.write_text(self.script.read_text().replace("RETRY_PAUSE = 20", "RETRY_PAUSE = 0"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name in ("codex", "claude", "agy", "hermes", "openclaw"):
            path = self.bin / name
            path.write_text(FAKE)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.calls = self.tmp / "calls.jsonl"
        self.env = {**os.environ, "PATH": f"{self.bin}:/usr/bin:/bin", "CALLS": str(self.calls), "OPENAI_API_KEY": "x",
                    "ANTHROPIC_API_KEY": "x", "CLAUDE_CODE_USE_BEDROCK": "1"}
        self.addCleanup(self.kill_leftovers)
        self.question = self.tmp / "q.md"
        self.question.write_text("家里存照片，选甲还是乙？")

    def kill_leftovers(self):
        for call in self.log():
            try:  # 先核对命令行，进程号可能已被别的程序复用
                if str(self.bin).encode() in Path(f"/proc/{call['pid']}/cmdline").read_bytes():
                    os.kill(call["pid"], signal.SIGKILL)
            except OSError:
                pass

    def cmd(self, *args, code=0, **env):
        proc = subprocess.run([sys.executable, "-I", str(self.script), *map(str, args)], capture_output=True, text=True,
                              env={**self.env, **env}, cwd=self.tmp, timeout=120)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def new(self, *models, mode="plus", rounds=2):
        models = models or ("codex/gpt-test", "claude/claude-test", "agy/gemini-test-high")
        seats = [x for s, m in zip("ABCDEF", models) for x in ("--seat", f"{s}={m}")]
        out = self.cmd("new", "--mode", mode, "--rounds", rounds, *seats, "--question-file", self.question)
        self.new_output = out
        return Path(re.search(r"场次目录：(.+)", out)[1])

    def start(self, run, **env):
        return subprocess.Popen([sys.executable, "-I", str(self.script), "run", str(run)], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, env={**self.env, **env})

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
        rt = self.ws / "skills/roundtable/engines/plus/scripts/rt.py"
        subprocess.run([sys.executable, "-I", str(rt), "finish", str(run), "--summary-only"], check=True, capture_output=True, cwd=self.ws)
        return (run / "final.md").read_text()

    # ---------- Plus ----------

    def test_plus_runs_to_the_end_and_reports_models(self):
        run = self.new()
        self.assertIn("预计调用 6 次", self.new_output)
        out = self.cmd("run", run)
        self.assertIn("digest.md", out)
        calls = self.log()
        self.assertEqual(sorted((c["kind"], c["who"]) for c in calls), [(k, s) for k in ("r1", "r2") for s in "ABC"])
        final = self.finish(run)
        for model in ("codex/gpt-test", "claude/claude-test", "agy/gemini-test-high"):
            self.assertIn(f"请求 {model}；实际 {model}", final)
        self.assertIn("- 无异常", final)
        self.assertIn("没有未完成的场次", self.cmd("status"))

    def test_peers_are_anonymous_and_seats_return_text_only(self):
        run = self.new()
        self.cmd("run", run)
        r1 = next(c for c in self.log() if c["kind"] == "r1")
        r2 = next(c for c in self.log() if c["kind"] == "r2" and c["who"] == "A")
        self.assertNotIn("写入", r1["prompt"])
        self.assertNotIn("<<<END", r1["prompt"])
        self.assertNotIn("选甲还是乙", r1["prompt"].split("【问题】")[0])
        self.assertIn("直接作为回复输出", r1["prompt"])
        self.assertIsNone(re.search(r"gpt|claude|gemini|codex|agy", r2["prompt"], re.I))
        self.assertIn("B r1 的完整回答", r2["prompt"])
        self.assertNotIn(str(self.ws), r2["prompt"])

    def test_each_call_gets_an_empty_directory_and_no_api_keys(self):
        self.cmd("run", self.new(rounds=1))
        calls = self.log()
        self.assertEqual(len({c["cwd"] for c in calls}), 3)
        for c in calls:
            self.assertEqual(c["cwd_files"], [".agents"] if c["cli"] == "agy" else [])
            self.assertFalse(Path(c["cwd"]).exists())
            self.assertFalse({"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_BEDROCK"} & set(c["env"]))

    def test_local_access_is_switched_off_for_every_cli(self):
        self.cmd("run", self.new("codex/m", "claude/m", "agy/m", "hermes/xai-oauth/m", rounds=1))
        argv = {c["cli"]: c["argv"] for c in self.log()}
        off = [argv["codex"][i + 1] for i, x in enumerate(argv["codex"]) if x == "--disable"]
        self.assertTrue({"shell_tool", "unified_exec", "view_image", "apps", "plugins", "hooks"} <= set(off))
        self.assertIn("--ignore-user-config", argv["codex"])
        self.assertEqual(argv["codex"][argv["codex"].index("-s") + 1], "read-only")
        self.assertEqual(argv["claude"][argv["claude"].index("--tools") + 1], "WebSearch,WebFetch")
        self.assertEqual(argv["claude"][argv["claude"].index("--permission-mode") + 1], "dontAsk")
        rules = json.loads(argv["agy"][argv["agy"].index("--settings") + 1])
        self.assertTrue({"command(*)", "read_file(*)", "write_file(*)", "mcp(*)"} <= set(rules["permissions"]["deny"]))
        self.assertEqual(argv["agy"][argv["agy"].index("--agent") + 1], "roundtable-seat")
        self.assertIs(rules["useG1Credits"], False)
        self.assertEqual(argv["hermes"][argv["hermes"].index("-t") + 1], "web")
        self.assertIn("--ignore-rules", argv["hermes"])

    def test_format_slips_are_forgiven_without_another_call(self):
        for fault in ("fence", "h3", "bold", "preamble"):
            with self.subTest(fault=fault):
                self.calls.unlink(missing_ok=True)
                run = self.new(rounds=1)
                self.cmd("run", run, FAULTS=json.dumps({"r1-A": [fault], "r1-B": [fault]}))
                self.assertEqual(len(self.log()), 3)
                self.assertTrue(all(st["status"] == "accepted" for st in self.data(run)["state"]["1"].values()))

    def test_one_failure_is_retried_and_the_draft_is_handed_back(self):
        run = self.new(rounds=1)
        self.cmd("run", run, FAULTS=json.dumps({"r1-A": ["quota"], "r1-B": ["missing"], "r1-C": ["empty"]}))
        self.assertEqual(len(self.log()), 6)
        again = [c for c in self.log() if c["who"] == "B"][1]["prompt"]
        self.assertIn("缺少「关键依据」一节", again)
        self.assertIn("B r1 的完整回答", again)
        self.assertNotIn(str(self.ws), again)
        self.assertTrue(all(st["status"] == "accepted" for st in self.data(run)["state"]["1"].values()))

    def test_a_seat_that_keeps_failing_leaves_and_the_rest_finish(self):
        for fault, why in (("quota!", "usage limit reached"), ("garbage!", "panic"), ("empty!", "回复为空"), ("missing!", "关键依据")):
            with self.subTest(fault=fault):
                self.calls.unlink(missing_ok=True)
                run = self.new()
                out = self.cmd("run", run, FAULTS=json.dumps({"r1-C": [fault]}))
                self.assertIn("重试一次", out)
                self.assertEqual(sorted(self.data(run)["state"]["2"]), ["A", "B"])
                self.assertEqual(sum(c["who"] == "C" for c in self.log()), 2)
                self.assertRegex(self.finish(run), rf"第1轮 C 未完成：.*{why}")

    def test_a_single_survivor_is_delivered_without_claiming_consensus(self):
        run = self.new("codex/gpt-test", "claude/claude-test")
        out = self.cmd("run", run, FAULTS=json.dumps({"r1-B": ["quota!"]}))
        self.assertIn("只剩一席，不再互看", out)
        self.assertEqual(len(self.log()), 3)
        final = self.finish(run)
        self.assertRegex(final, r"第1轮 B 未完成：.*usage limit reached")
        self.assertIn("A r1 的完整回答", final)

    def test_a_silently_switched_model_is_reported(self):
        run = self.new("codex/gpt-test", "claude/claude-test", "hermes/xai-oauth/grok-test", rounds=1)
        self.cmd("run", run, FAULTS=json.dumps({f"r1-{s}": ["switched"] for s in "ABC"}))
        final = self.finish(run)
        for asked, served in (("codex/gpt-test", "codex/older-model"), ("claude/claude-test", "claude/older-model"),
                              ("hermes/xai-oauth/grok-test", "hermes/xai-oauth/older-model")):
            self.assertIn(f"请求 {asked}；实际 {served}", final)
        self.assertNotIn("- 无异常", final)

    def test_unusual_line_separators_do_not_break_the_answer(self):
        run = self.new("codex/gpt-test", "claude/claude-test", "agy/m", "hermes/x/m", rounds=1)
        self.cmd("run", run, FAULTS=json.dumps({f"r1-{s}": ["linesep"] for s in "ABCD"}))
        self.assertEqual(len(self.log()), 4)
        for seat in "ABCD":
            self.assertRegex((run / f"r1/{seat}.md").read_text(), r"甲\s乙\s丙")

    def test_a_first_round_subheading_named_like_a_later_section_is_kept(self):
        run = self.new(rounds=1)
        self.cmd("run", run, FAULTS=json.dumps({"r1-A": ["template"]}))
        self.assertIn("这是正文里的模板小节", self.finish(run))

    def test_openclaw_keeps_its_own_keys(self):
        self.cmd("run", self.new("openai/x", "codex/gpt-test", rounds=1))
        has_key = {c["cli"]: "OPENAI_API_KEY" in c["env"] for c in self.log()}
        self.assertEqual(has_key, {"openclaw": True, "codex": False})

    def test_last_round_failure_keeps_the_previous_answer(self):
        run = self.new()
        self.cmd("run", run, FAULTS=json.dumps({"r2-C": ["quota!"]}))
        self.assertIn("答案 C · gemini-test-high · 替代与量化（第1轮终稿）", self.finish(run))

    def test_everyone_failing_is_reported_plainly(self):
        run = self.new(rounds=1)
        out = self.cmd("run", run, code=2, FAULTS=json.dumps({f"r1-{s}": ["quota!"] for s in "ABC"}))
        self.assertIn("还没有任何通过验收的答案", out)
        self.assertEqual(re.findall(r"discuss\.py (\w+) ", out), ["cancel"])

    def test_timeout_counts_as_a_failure(self):
        (self.ws / "plus/settings.local.json").write_text('{"hang_guard_seconds": 1}')
        run = self.new(rounds=1)
        self.cmd("run", run, FAULTS=json.dumps({"r1-B": ["hang!"]}))
        self.assertIn("1 秒内没有结束", self.data(run)["state"]["1"]["B"]["reason"])

    def test_stop_then_resume_keeps_finished_answers(self):
        run = self.new()
        proc = self.start(run, FAULTS=json.dumps({"r1-C": ["hang"]}))
        self.addCleanup(proc.kill)
        self.wait(lambda: sum(st["status"] == "dispatched" for st in self.data(run)["state"].get("1", {}).values()) == 2)
        self.assertIn("正在跑", self.cmd("status"))
        self.assertIn("这一场正在跑", self.cmd("run", run, code=2))
        self.assertIn("这一场正在跑", self.cmd("close", run, code=2))
        began = time.monotonic()
        stopped = self.cmd("stop")
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(proc.wait(10), 130)
        for out in (stopped, proc.stdout.read(), self.cmd("status")):
            self.assertEqual(re.findall(r"discuss\.py (\w+) (.+)", out), [(c, str(run)) for c in ("run", "close", "cancel")])
        proc.stdout.close()
        self.assertIn("没有在跑", self.cmd("status"))
        self.cmd("run", run)
        self.assertEqual({w: sum(c["who"] == w and c["kind"] == "r1" for c in self.log()) for w in "ABC"}, {"A": 1, "B": 1, "C": 2})
        self.assertEqual(self.data(run)["state"]["1"]["C"]["attempt"], 1)

    def test_killed_runner_can_be_resumed(self):
        run = self.new(rounds=1)
        proc = self.start(run, FAULTS=json.dumps({"r1-C": ["hang"]}))
        self.wait(lambda: sum(st["status"] == "dispatched" for st in self.data(run)["state"].get("1", {}).values()) == 2)
        proc.send_signal(signal.SIGKILL)
        proc.wait(10)
        proc.stdout.close()
        self.assertIn("没有在跑", self.cmd("status", run))
        self.cmd("run", run)
        self.assertEqual(len(self.log()), 4)

    def test_close_uses_what_is_there(self):
        run = self.new()
        proc = self.start(run, FAULTS=json.dumps({"r1-C": ["hang"]}))
        self.wait(lambda: sum(st["status"] == "dispatched" for st in self.data(run)["state"].get("1", {}).values()) == 2)
        self.cmd("stop", run)
        proc.wait(10)
        proc.stdout.close()
        self.assertIn("digest.md", self.cmd("close", run))
        final = self.finish(run)
        self.assertIn("2 份最终答案", final)
        self.assertIn("第1轮 C 未完成：提前结束", final)
        self.assertEqual(len(self.log()), 3)

    def test_close_without_a_usable_answer_leaves_the_run_resumable(self):
        for fault, offered in (("quota", ["run", "cancel"]), ("missing", ["run", "close", "cancel"])):
            with self.subTest(fault=fault):
                self.calls.unlink(missing_ok=True)
                run = self.new("codex/gpt-test", "claude/claude-test", rounds=1)
                proc = self.start(run, FAULTS=json.dumps({"r1-A": [fault], "r1-B": ["hang"]}))
                self.wait(lambda: self.data(run)["state"].get("1", {}).get("A", {}).get("status") == "dispatched")
                out = self.cmd("stop", run)
                proc.wait(10)
                proc.stdout.close()
                self.assertEqual(re.findall(r"discuss\.py (\w+) ", out), offered)
                self.assertIn("没法整理", self.cmd("close", run, code=2))
                self.cmd("run", run)
                self.assertTrue(all(st["status"] == "accepted" for st in self.data(run)["state"]["1"].values()))

    def test_cancel_stops_everything_and_frees_the_topic(self):
        for mode in ("plus", "lite"):
            with self.subTest(mode=mode):
                run = self.new("codex/gpt-test", "claude/claude-test", mode=mode)
                proc = self.start(run, FAULTS=json.dumps({"r1-A": ["hang!"], "r1-gpt-test": ["hang!"]}))
                self.wait(lambda: self.data(run)["state"].get("1"))
                self.assertIn("已取消", self.cmd("cancel", run))
                self.assertEqual(proc.wait(10), 130)
                proc.stdout.close()
                self.assertEqual(self.data(run)["status"], "cancelled")
                self.assertIn("没有未完成的场次", self.cmd("status"))
                calls = len(self.log())
                self.cmd("run", run)
                self.assertEqual(len(self.log()), calls)
                self.cmd("cancel", run)

    def wait(self, ready, limit=20):
        until = time.monotonic() + limit
        while not ready():
            self.assertLess(time.monotonic(), until, "等不到预期状态")
            time.sleep(0.05)

    # ---------- Lite ----------

    def test_lite_counts_agreement_between_cli_models(self):
        run = self.new("codex/gpt-test", "claude/claude-test", mode="lite", rounds=1)
        self.assertIn("预计调用 4 次", self.new_output)
        out = self.cmd("run", run)
        self.assertIn("summary.md", out)
        summary = (run / "summary.md").read_text()
        self.assertIn("**双方一致**（A 与 B）", summary)
        self.assertIn("各方都完成，没有重试、缺席或模型回退", summary)
        self.assertNotIn("份最终答案", summary)
        self.assertIn("全文", (run / "final.md").read_text())
        self.assertEqual(len(self.log()), 4)

    def test_lite_fenced_stance_is_understood(self):
        run = self.new("codex/gpt-test", "claude/claude-test", mode="lite", rounds=1)
        self.cmd("run", run, FAULTS=json.dumps({"stance-gpt-test": ["fenced"], "stance-claude-test": ["fenced"]}))
        self.assertIn("**双方一致**", (run / "summary.md").read_text())

    def test_lite_stop_is_final(self):
        run = self.new("codex/gpt-test", "claude/claude-test", mode="lite", rounds=1)
        proc = self.start(run, FAULTS=json.dumps({"r1-gpt-test": ["hang"]}))
        self.wait(lambda: self.data(run)["state"].get("1", {}).get("B", {}).get("ok"))
        self.cmd("stop", run)
        proc.wait(10)
        self.assertEqual(re.findall(r"discuss\.py (\w+) (.+)", proc.stdout.read()), [("close", str(run))])
        proc.stdout.close()
        self.assertEqual(self.data(run)["status"], "cancelled")
        self.assertIn("不能续跑", self.cmd("run", run))
        self.assertIn("summary.md", self.cmd("close", run))
        self.assertIn("claude-test r1 选甲", (run / "final.md").read_text())
        summary = (run / "summary.md").read_text()
        self.assertIn("只有一份最终答案，没有可比的共识", summary)
        self.assertIn("运行情况：本场中途停止，没有等到：第1轮 A", summary)

    def test_lite_report_after_a_crash_names_who_is_missing(self):
        run = self.new("codex/gpt-test", "claude/claude-test", mode="lite", rounds=1)
        proc = self.start(run, FAULTS=json.dumps({"r1-gpt-test": ["hang"]}))
        self.wait(lambda: self.data(run)["state"].get("1", {}).get("B", {}).get("ok"))
        proc.send_signal(signal.SIGKILL)
        proc.wait(10)
        proc.stdout.close()
        self.assertIn("discuss.py run", self.cmd("status"))
        self.cmd("close", run)
        summary = (run / "summary.md").read_text()
        self.assertIn("没有等到：第1轮 A", summary)
        self.assertNotIn("各方都完成", summary)
        self.assertIn("没有未完成的场次", self.cmd("status"))

    def test_lite_can_run_again_after_everyone_failed(self):
        run = self.new("codex/gpt-test", "claude/claude-test", mode="lite", rounds=1)
        out = self.cmd("run", run, code=2, FAULTS=json.dumps({"r1-gpt-test": ["quota!"], "r1-claude-test": ["quota!"]}))
        self.assertEqual(re.findall(r"discuss\.py (\w+) ", out), ["run"])
        self.assertIn("没法整理", self.cmd("close", run, code=2))
        self.assertFalse((run / "summary.md").exists())
        self.assertIn("summary.md", self.cmd("run", run))
        self.assertIn("**双方一致**", (run / "summary.md").read_text())

    # ---------- 参数与入口 ----------

    def test_only_stop_may_guess_the_run(self):
        self.new()
        for name in ("run", "close", "cancel"):
            self.assertIn("required: run", self.cmd(name, code=2))
            self.assertIn("不是 Lite 或 Plus 的场次目录", self.cmd(name, "", code=2))
        self.assertIn("没有正在跑的场次", self.cmd("stop", code=2))

    # ---------- 保存的设置 ----------

    def saved(self):
        return json.loads(self.cmd("config", "--json"))["saved"]

    def test_saved_config_is_used_for_whatever_is_not_specified(self):
        q = ("--question-file", self.question)
        self.assertIn("还没有保存阵容", self.cmd("new", *q, code=2))
        self.assertIn("还没有保存阵容", self.cmd("config"))
        self.cmd("config", "--mode", "lite", "--rounds", 1, "--seat", "D=claude/c", "--seat", "A=codex/g")
        def made(*args):
            run = Path(re.search(r"场次目录：(.+)", self.cmd("new", *args, *q))[1])
            return run.parent.parent.name, self.data(run)["rounds"], self.data(run)["seats"]
        self.assertEqual(made(), ("lite", 1, {"A": "codex/g", "D": "claude/c"}))
        self.assertEqual(made("--mode", "plus", "--rounds", 3), ("plus", 3, {"A": "codex/g", "D": "claude/c"}))
        # 写了 --seat 就是完整阵容，不和保存的混在一起；表单提交的就是这种
        self.assertEqual(made("--seat", "B=codex/g", "--seat", "C=agy/x"), ("lite", 1, {"B": "codex/g", "C": "agy/x"}))

    def test_config_changes_only_what_is_given(self):
        local = self.ws / "settings.local.json"
        local.write_text('{"default_mode": "pro"}')
        self.assertIn("还没有保存阵容", self.cmd("config", "--rounds", 3, code=2))
        self.cmd("config", "--mode", "plus", "--rounds", 2, "--seat", "A=codex/g", "--seat", "B=claude/c")
        out = self.cmd("config", "--rounds", 3)
        self.assertIn("Plus，3 轮", out)
        self.assertIn("A 建构：codex/g", out)
        self.assertEqual(self.saved(), {"mode": "plus", "rounds": 3, "seats": {"A": "codex/g", "B": "claude/c"}})
        for bad in (["--rounds", 6], ["--seat", "A=codex/g"], ["--seat", "A=codex/g", "--seat", "B=codex/g"], ["--seat", "A=x;id", "--seat", "B=codex/g"]):
            self.assertIn("错误", self.cmd("config", *bad, code=2))
        self.assertEqual(self.saved()["rounds"], 3)
        self.assertEqual(json.loads(local.read_text())["default_mode"], "pro")
        self.assertEqual([p.name for p in self.ws.glob("*.local.json")], ["settings.local.json"])

    def test_damaged_saved_config_is_reported_and_can_be_replaced(self):
        local = self.ws / "settings.local.json"
        local.write_text('{"discuss": {"mode": "plus", "rounds": 9, "seats": {"A": "codex/g"}}}')
        self.assertIn("请重新保存", self.cmd("new", "--question-file", self.question, code=2))
        shown = json.loads(self.cmd("config", "--json"))
        self.assertIsNone(shown["saved"])
        self.assertIn("请重新保存", shown["problem"])
        self.cmd("config", "--mode", "plus", "--rounds", 2, "--seat", "A=codex/g", "--seat", "B=claude/c")
        self.assertEqual(self.saved()["rounds"], 2)
        for broken, why in (("{,}", "不是有效的 JSON"), ("[]", "应该是一个 JSON 对象")):
            local.write_text(broken)
            self.assertIn(why, json.loads(self.cmd("config", "--json"))["problem"])
            self.assertIn(why, self.cmd("config", "--rounds", 3, code=2))
            self.assertEqual(local.read_text(), broken)

    def test_config_describes_the_roles_for_a_settings_page(self):
        shown = json.loads(self.cmd("config", "--json"))
        self.assertEqual([r["seat"] for r in shown["roles"]], list("ABCDEF"))
        self.assertEqual(shown["roles"][1]["name"], "找错")
        self.assertTrue(all(r["brief"] and "：" not in r["name"] for r in shown["roles"]))
        self.assertEqual((shown["min_seats"], shown["max_rounds"]), (2, 5))

    def test_broken_local_settings_are_named(self):
        (self.ws / "plus/settings.local.json").write_text('{"rounds": 2,}')
        out = self.cmd("new", "--mode", "plus", "--rounds", 2, "--seat", "A=codex/m", "--seat", "B=claude/m", "--question-file", self.question, code=2)
        self.assertIn("settings.local.json 不是有效的 JSON", out)
        self.assertNotIn("Traceback", out)

    def test_new_rejects_bad_input_before_creating_anything(self):
        q = ("--question-file", self.question)
        for args in (["--seat", "A=codex/m"], ["--seat", "A=codex/m", "--seat", "B=codex/m"], ["--seat", "A=codex/m", "--seat", "B=x;id"],
                     ["--seat", "A=codex/m", "--seat", "G=claude/m"]):
            self.assertIn("错误", self.cmd("new", "--mode", "plus", "--rounds", 2, *args, *q, code=2))
        two = ("--seat", "A=codex/m", "--seat", "B=claude/m")
        self.assertIn("1–5", self.cmd("new", "--mode", "plus", "--rounds", 6, *two, *q, code=2))
        self.question.write_text("  \n")
        self.assertIn("问题是空的", self.cmd("new", "--mode", "plus", "--rounds", 2, *two, *q, code=2))
        (self.bin / "agy").unlink()
        self.question.write_text("问")
        self.assertIn("本机没有 agy 命令", self.cmd("new", "--mode", "lite", "--rounds", 1, "--seat", "A=codex/m", "--seat", "B=agy/m", *q, code=2))
        self.assertFalse((self.ws / "plus/runs").exists() or (self.ws / "lite/runs").exists())

    def test_six_seats_five_rounds(self):
        run = self.new("codex/a", "claude/b", "agy/c", "hermes/xai-oauth/d", "openai/e", "codex/f", rounds=5)
        self.cmd("run", run)
        self.assertEqual(len(self.log()), 30)
        final = self.finish(run)
        self.assertIn("请求 openai/e；实际 openai/e", final)
        self.assertIn("请求 hermes/xai-oauth/d；实际 hermes/xai-oauth/d", final)

    def test_runs_hosted_by_openclaw_are_left_alone(self):
        rt = self.ws / "skills/roundtable/engines/plus/scripts/rt.py"
        subprocess.run([sys.executable, "-I", str(rt), "new", "plus/runs/native"], check=True, capture_output=True, cwd=self.ws)
        lite = self.new("codex/m", "claude/m", mode="lite", rounds=1)
        (lite / "run.json").write_text(json.dumps({**self.data(lite), "session_key": "agent:roundtable:main"}))
        self.assertIn("没有未完成的场次", self.cmd("status"))
        for run in ("plus/runs/native", lite):
            for name in ("run", "close", "cancel"):
                self.assertIn("由 OpenClaw 会话主持", self.cmd(name, run, code=2))

    def test_catalog_lists_models_and_explains_gaps(self):
        (self.bin / "claude").unlink()
        groups = {g["route"]: g for g in json.loads(self.cmd("models", "--json"))}
        self.assertEqual([m["id"] for m in groups["codex"]["models"]], ["codex/gpt-test"])
        self.assertEqual([m["id"] for m in groups["agy"]["models"]], ["agy/gemini-test-high", "agy/gemini-test-low"])
        self.assertEqual(groups["claude"]["unavailable"], "未安装")
        self.assertTrue(groups["hermes"]["models"][0]["id"].startswith("hermes/xai-oauth/"))

    def test_a_cli_that_hangs_is_named_and_the_others_are_still_listed(self):
        core = self.ws / "skills/roundtable/scripts/seats/__init__.py"
        core.write_text(core.read_text().replace("LIST_SECONDS = 20", "LIST_SECONDS = 3"))
        # 和 codex 一样，外层只是包装：agy 的外层一直不退；hermes 的外层已退出，子进程还占着输出。
        # 两家各有一个后代脱离了进程组，结束不了它，但也不能跟着它等。
        for name, ending in (("agy", "time.sleep(60)"), ("hermes", "")):
            (self.bin / name).write_text(f"#!{sys.executable}\nimport subprocess, time\nsubprocess.Popen(['sh', '-c', 'sleep 8; touch {self.tmp}/{name}.late'])\n"
                                         f"subprocess.Popen(['sleep', '12'], start_new_session=True)\n{ending}\n")
        started = time.monotonic()
        groups = {g["route"]: g for g in json.loads(self.cmd("models", "--json"))}
        self.assertLess(time.monotonic() - started, 8)
        for name in ("agy", "hermes"):
            self.assertEqual((groups[name]["models"], groups[name]["unavailable"]), ([], "3 秒内没有结束"))
        self.assertTrue(groups["codex"]["models"] and groups["claude"]["models"])
        time.sleep(max(0, started + 9.5 - time.monotonic()))
        self.assertEqual(list(self.tmp.glob("*.late")), [])  # 子进程也一起结束了，没有留在后台

    def test_interrupting_the_model_list_does_not_wait_for_a_stuck_cli(self):
        (self.bin / "agy").write_text(f"#!/bin/sh\ntouch {self.tmp}/started\nsleep 60\n")
        proc = subprocess.Popen([sys.executable, "-I", str(self.script), "models"], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))  # 后台任务里 SIGINT 可能是被忽略的
        self.addCleanup(proc.kill)
        self.wait(lambda: (self.tmp / "started").exists())
        proc.send_signal(signal.SIGINT)
        self.assertNotEqual(proc.wait(timeout=10), 0)


class TidyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / "skills/roundtable/scripts/discuss.py"
        spec = importlib.util.spec_from_file_location("discuss", path)
        cls.d = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.d)

    def test_body_subheadings_and_code_are_not_touched(self):
        text = textwrap.dedent("""\
            ## 结论
            选甲
            ## 完整回答
            ### 结论
            小标题保持原样
            ```md
            ### 关键依据
            ```
            ### 关键依据
            - 一条""")
        got = self.d.tidy(text, "<<<END x>>>", 1)
        self.assertIn("### 结论\n小标题保持原样", got)
        self.assertIn("```md\n### 关键依据\n```\n## 关键依据\n- 一条", got)
        self.assertTrue(got.endswith("- 一条\n\n<<<END x>>>\n"))

    def test_an_answer_that_is_only_code_stays_code(self):
        text = "```python\nprint(1)\n```"
        self.assertIn(text, self.d.tidy(text, "<<<END x>>>", 1))

    def test_later_rounds_also_recognise_the_review_sections(self):
        text = "### 对其他答案的意见\n甲\n### 修改记录\n乙\n## 结论\n丙"
        self.assertIn("## 对其他答案的意见\n甲\n## 修改记录\n乙", self.d.tidy(text, "<<<END x>>>", 2))
        self.assertIn("### 修改记录\n乙", self.d.tidy(text, "<<<END x>>>", 1))


if __name__ == "__main__":
    unittest.main()
