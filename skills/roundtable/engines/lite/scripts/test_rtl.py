"""rtl.py 的测试：在临时工作区里加载脚本，用假的模型和假的 chat.inject 跑完整流程。

运行：cd skills/roundtable/engines/lite/scripts && python3 -I -m unittest discover -s . -p 'test_*.py'
"""
import importlib.util
import io
import json
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
NOTE = "以下是我找到的一些参考，不一定正确，请基于你的思考给出你认为最佳的答案。"
SETTINGS = {
    "seats": {"A": "anthropic/claude-sonnet-5-5", "B": "openai/gpt-6.1-sol", "C": "deepseek/deepseek-flash"},
    "rounds": 3, "hang_guard_seconds": 1800, "language": "中文", "timezone": "Asia/Shanghai",
    "reference_note": NOTE, "stance_check": True,
}
KEY = "agent:roundtable:main"


class LiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ws = self.tmp / "ws"
        shutil.copytree(SKILL, ws / "skills/roundtable/engines/lite",
                        ignore=shutil.ignore_patterns("__pycache__", "test_*.py"))
        shutil.copytree(SKILL.parents[1] / "scripts", ws / "skills/roundtable/scripts",
                        ignore=shutil.ignore_patterns("__pycache__", "tests"))
        (ws / "lite").mkdir()
        (ws / "lite" / "settings.json").write_text(json.dumps(SETTINGS, ensure_ascii=False), encoding="utf-8")
        spec = importlib.util.spec_from_file_location(f"rtl_{id(self)}", ws / "skills/roundtable/engines/lite/scripts/rtl.py")
        self.rtl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.rtl)
        self.calls, self.injected, self.launched, self.failures = [], [], [], {}
        self.stance_reply = json.dumps([
            {"reference":1,"status":"同意","reason":"结论一样","differences":[],"style":[]},
            {"reference":2,"status":"部分同意","reason":"预算不同","differences":[{"category":"关键条件/依据","detail":"预算不同"}],"style":[]}], ensure_ascii=False)
        self.rtl.INBOUND = self.tmp / "inbound"
        self.real_call_model = self.rtl.call_model
        self.rtl.call_model = self.fake_model
        self.rtl.inject_message = lambda key, text, attempts=5: self.injected.append((key, text)) or True
        self.rtl.send_part = lambda key, text: ("confirmed", {"messageId":str(self.injected.append((key,text)) or len(self.injected))})
        self.real_launch = self.rtl.launch
        self.rtl.launch = self.launched.append
        quiet_log = self.rtl.log

        def log(run, msg):
            with redirect_stdout(io.StringIO()):
                quiet_log(run, msg)

        self.rtl.log = log

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def fake_model(self, model, prompt, timeout):
        name = Path(prompt).stem
        self.calls.append(name)
        if self.failures.get(name, 0) > 0:
            self.failures[name] -= 1
            return {"ok": False, "text": "", "model": None, "seconds": 1, "error": "quota"}
        if name.startswith("stance-"):
            return {"ok": True, "text": json.dumps(json.loads(self.stance_reply)[:Path(prompt).read_text().count("【参考")], ensure_ascii=False), "model": model, "seconds": 1, "error": None}
        n, seat = name[1:].split("-")
        text = f"## 结论\n{seat}{n} 推荐方案X。\n\n## 完整回答\n{seat}{n} 的完整回答。\n\n## 小节标题\n{seat}{n} 小节内容"
        if n != "1":
            text += f"\n\n## 本轮修改\n{seat}{n} 改了预算 ← 参考"
        return {"ok": True, "text": text, "model": model, "seconds": 2, "error": None}

    def new(self, rounds=None):
        return self.rtl.new_run("家用 NAS 选 RAID1 还是单盘？", self.rtl.load_settings(), rounds, KEY)

    def test_full_three_rounds(self):
        run = self.new()
        data = self.rtl.run_all(run)
        self.assertEqual(data["status"], "done")
        self.assertEqual(sorted(c for c in self.calls if c.startswith("r")),
                         sorted(f"r{n}-{s}" for n in (1, 2, 3) for s in "ABC"))
        self.assertEqual(sorted(c for c in self.calls if c.startswith("stance")), ["stance-A", "stance-B", "stance-C"])

        r1 = (run / "tasks/r1-A.md").read_text()
        self.assertIn("家用 NAS", r1)
        self.assertNotIn("参考", r1)
        r2 = (run / "tasks/r2-A.md").read_text()
        own, refs = r2.split(NOTE)
        self.assertIn("A1 推荐方案X", own)
        self.assertIn("A1 小节内容", own)  # 结论和完整回答之外的二级标题也一起转发
        for s in "BC":
            self.assertIn(f"{s}1 的完整回答", refs)
        self.assertEqual(refs.count("【参考"), 2)
        self.assertIsNone(re.search(r"claude|gpt|deepseek|anthropic|openai", r2, re.I))
        self.assertIsNone(re.search(r"\{[A-Z_]+\}", r2))
        self.assertNotIn("这是最后一轮", r2)
        r3 = (run / "tasks/r3-B.md").read_text()
        self.assertIn("这是最后一轮", r3)
        self.assertNotIn("改了预算", r3)  # 「本轮修改」不转发

        reply = (run / "reply.md").read_text()
        for needle in ("各方结论", "A3 推荐方案X", "共识与分歧", "| A 认为 |", "讨论中的变化",
                       "- **A**\n  - 第 2 轮：A2 改了预算", "三份最终答案", "各方都完成"):
            self.assertIn(needle, reply)
        self.assertNotIn("本轮修改", reply)
        self.assertEqual(reply.count("<details>"), 5)
        self.assertIn("判断标准", (run / "tasks/stance-A.md").read_text())
        self.assertEqual({k for k, _ in self.injected}, {KEY})
        progress = [t for _, t in self.injected[:-1]]
        self.assertEqual(len(progress), 3)
        self.assertIn("第 1/3 轮完成（A ✓ B ✓ C ✓", progress[0])
        self.assertIn("开始第 2 轮", progress[0])
        self.assertIn("正在请各方互相表态", progress[2])
        self.assertIn("各方结论", self.injected[-1][1])
        self.assertTrue((run / "final.md").exists())

        before = len(self.calls)
        with redirect_stdout(io.StringIO()):
            self.rtl.run_all(run)  # 已完成的场次不会重跑
        self.assertEqual(len(self.calls), before)

    def test_failed_or_empty_call_is_retried_once(self):
        rtl = self.rtl
        rtl.call_model = self.real_call_model
        rtl.openclaw_bin = lambda: "openclaw"
        prompt = self.new() / "tasks/r1-A.md"
        for outcome in (rtl.subprocess.TimeoutExpired("openclaw", 1),
                        SimpleNamespace(returncode=0, stdout="", stderr=""),
                        SimpleNamespace(returncode=0, stdout="null", stderr=""),
                        SimpleNamespace(returncode=0, stdout="{broken", stderr=""),
                        SimpleNamespace(returncode=1, stdout="", stderr="lost receipt")):
            with self.subTest(outcome=outcome), patch.object(rtl.subprocess, "run", side_effect=[outcome, outcome]) as call:
                result = rtl.ask_seat("p/m", prompt, 1)
                self.assertEqual(call.call_count, 2)
                self.assertFalse(result["ok"])
                self.assertEqual(result["attempts"], 2)

    def test_each_agent_call_gets_a_private_workdir(self):
        rtl = self.rtl
        rtl.openclaw_bin = lambda: "openclaw"
        cwd = []
        def invoke(cmd, **kw):
            folder = Path(kw["cwd"])
            self.assertTrue(folder.is_dir())
            self.assertEqual(cmd[cmd.index("--cwd") + 1], str(folder))
            cwd.append(folder)
            return SimpleNamespace(returncode=0, stdout='{"ok":true,"final":"ok"}', stderr="")
        with patch.object(rtl.subprocess, "run", side_effect=invoke):
            for run in (self.new(), self.new()):
                for seat in "AB":
                    self.real_call_model("p/m", run / f"tasks/r1-{seat}.md", 1)
        self.assertEqual(len(set(cwd)), 4)

    def test_seat_dropped_after_failed_retry(self):
        self.failures = {"r1-C": 2, "r2-B": 1}
        run = self.new()
        data = self.rtl.run_all(run)
        self.assertEqual(self.calls.count("r1-C"), 2)
        self.assertNotIn("C", data["state"]["2"])
        self.assertEqual((run / "tasks/r2-A.md").read_text().count("【参考"), 1)
        reply = (run / "reply.md").read_text()
        self.assertIn("2 份最终答案", reply)
        self.assertIn("第1轮 C 未完成（quota），之后不再参加", reply)
        self.assertIn("第2轮 B 重试一次后完成", reply)
        self.assertIn("**双方一致**（A 与 B）", reply)

    def test_single_survivor_skips_exchange(self):
        self.failures = {"r1-B": 2, "r1-C": 2}
        run = self.new()
        self.rtl.run_all(run)
        self.assertFalse(any(c.startswith(("r2", "stance")) for c in self.calls))
        reply = (run / "reply.md").read_text()
        self.assertIn("只有一份最终答案", reply)
        self.assertIn("1 份最终答案", reply)

    def test_all_fail_reports_failure(self):
        self.failures = {f"r1-{s}": 2 for s in "ABC"}
        run = self.new()
        with self.assertRaises(RuntimeError):
            self.rtl.run_all(run)
        self.assertEqual(self.rtl.load_run(run)["status"], "failed")
        self.assertIn("没能完成", self.injected[-1][1])

    def test_resume_skips_finished_answers(self):
        run = self.new(rounds=2)
        data = self.rtl.load_run(run)
        self.rtl.run_round(run, data, 1)
        self.rtl.run_all(run)
        self.assertEqual(len([c for c in self.calls if c.startswith("r1")]), 3)
        self.assertEqual(len([c for c in self.calls if c.startswith("r2")]), 3)

    def test_forward_fenced_example(self):
        body = "````text\n```\n## 本轮修改\n不要丢失本行\n```\n````"
        text = f"## 结论\n示例\n## 完整回答\n{body}\n## 本轮修改\n编辑"
        forwarded = self.rtl.forward_text(text)
        self.assertEqual(forwarded, f"## 结论\n\n示例\n\n## 完整回答\n\n{body}")
        self.assertEqual(self.rtl.parse_answer(text)["本轮修改"], "编辑")
        self.assertEqual(self.rtl.demote(forwarded), f"### 结论\n\n示例\n\n### 完整回答\n\n{body}")

    def test_indented_fence_boundaries(self):
        for inner in ("~~~", "````", "~~~~ text", "    ~~~~", "\t~~~~", "~~~~\u00a0"):
            with self.subTest(inner=inner):
                code = f"   ~~~~md `text`\n{inner}\n## 本轮修改\n代码\n  ~~~~~ \t"
                text = f"## 完整回答\n\n{code}\n# 正文\n## 本轮修改：\n编辑".replace("\n", "\r\n")
                forwarded = self.rtl.forward_text(text)
                self.assertEqual(forwarded, f"## 完整回答\n\n{code}\n# 正文")
                self.assertEqual(self.rtl.demote(forwarded), f"### 完整回答\n\n{code}\n## 正文")
                self.assertEqual(self.rtl.parse_answer(text)["本轮修改"], "编辑")

    def test_unclosed_fence_cannot_supply_missing_answer(self):
        body = "示例\n````\n```\n## 完整回答\n代码\n## 本轮修改\n仍是代码"
        text = f"## 结论\n{body}"
        self.assertEqual(self.rtl.parse_answer(text), {"结论": body, "完整回答": "", "本轮修改": ""})
        self.assertEqual(self.rtl.demote(text), f"### 结论\n{body}")

    def test_unstructured_answer_keeps_fence_indentation(self):
        text = "    ```md\n# 正文标题"
        forwarded = self.rtl.forward_text(text)
        self.assertEqual(forwarded, f"## 完整回答\n\n{text}")
        self.assertEqual(self.rtl.demote(forwarded), "### 完整回答\n\n    ```md\n## 正文标题")

    def test_parse_answer_and_stance(self):
        rtl = self.rtl
        text = "## 结论：\n选 A。\n\n## 完整回答\n正文\n```\n## 结论\n代码里的标题\n```\n## 其他\n补充\n\n## 本轮修改\n改了 X"
        p = rtl.parse_answer(text)
        self.assertEqual(p["结论"], "选 A。")
        self.assertIn("代码里的标题", p["完整回答"])
        self.assertIn("补充", p["完整回答"])
        self.assertEqual(p["本轮修改"], "改了 X")
        self.assertEqual(rtl.parse_answer("没有按格式写")["完整回答"], "没有按格式写")
        views = rtl.parse_stance(self.stance_reply, ["B", "C"])
        self.assertEqual(views["B"]["stance"], "agree")
        self.assertEqual(views["C"]["stance"], "partial")
        for negative in ("不太同意", "并非同意", "不能同意", "不同意，结论相反"):
            self.assertEqual(rtl.stance_of(negative), "unknown")
        self.assertEqual(rtl.parse_stance("参考1｜同意｜旧格式", ["B"])["B"]["stance"], "unknown")

    def test_consensus_layers(self):
        rtl = self.rtl
        finals = {"A": 3, "B": 3, "C": 3}
        agree, partial, disagree = ({"stance": s, "reason": ""} for s in ("agree", "partial", "disagree"))

        def data_with(views):
            return {"seats": {s:"p/m" for s in "ABC"}, "rounds":3,
                    "state":{"3":{s:{"ok":True,"model":"p/m"} for s in "ABC"}},
                    "stance": {s: {"ok":True,"model":"p/m","views": v} for s, v in views.items()}}

        everyone = data_with({"A": {"B": agree, "C": agree}, "B": {"A": agree, "C": agree}, "C": {"A": agree, "B": agree}})
        self.assertIn("三方一致", rtl.consensus_lines(everyone, finals)[0])
        mixed = data_with({"A": {"B": agree, "C": disagree}, "B": {"A": agree, "C": partial},
                           "C": {"A": partial, "B": agree}})
        lines = "\n".join(rtl.consensus_lines(mixed, finals))
        self.assertIn("**两方一致**：A 与 B", lines)
        self.assertIn("**部分一致**：B 与 C", lines)
        self.assertIn("**有分歧**：A 与 C", lines)
        self.assertNotIn("三方一致", "".join(rtl.consensus_lines({"stance": {}}, finals)))

    def test_consensus_with_four_to_six_seats(self):
        rtl = self.rtl
        agree, disagree = {"stance": "agree", "reason": ""}, {"stance": "disagree", "reason": ""}

        def data_for(seats, view):
            return {"seats": {s: "p/m" for s in seats}, "rounds": 1,
                    "state": {"1": {s: {"ok": True, "model": "p/m"} for s in seats}},
                    "stance": {x: {"ok": True, "model": "p/m", "views": {y: view(x, y) for y in seats if y != x}} for x in seats}}

        for seats, word, count in (("ABCD", "四", "十二"), ("ABCDE", "五", "二十"), ("ABCDEF", "六", "三十")):
            finals = {s: 1 for s in seats}
            line = rtl.consensus_lines(data_for(seats, lambda x, y: agree), finals)[0]
            self.assertEqual(line, f"**{word}方一致**：{count}条有向表态均明确认可所评结论和关键条件。")
        seats = "ABCDE"
        split = data_for(seats, lambda x, y: agree if (x in "ABC") == (y in "ABC") else disagree)
        lines = "\n".join(rtl.consensus_lines(split, {s: 1 for s in seats}))
        self.assertIn("**三方一致**：A、B、C", lines)
        self.assertIn("**两方一致**：D 与 E", lines)
        self.assertNotIn("A 与 B", lines)
        self.assertIn("**有分歧**：A 与 D", lines)
        self.assertEqual(rtl.cn(2) + rtl.cn(6) + rtl.cn(12) + rtl.cn(30), "两六十二三十")

    def test_six_seat_stance_prompt_lists_five_references(self):
        rtl = self.rtl
        seats = "ABCDEF"
        run = rtl.new_run("六位讨论者的问题", {**rtl.load_settings(), "seats": {s: f"p/m{s}" for s in seats}, "rounds": 1})
        data = rtl.load_run(run)
        for s in seats:
            (run / "r1").mkdir(exist_ok=True)
            (run / "r1" / f"{s}.md").write_text(f"## 结论\n{s} 的结论\n\n## 完整回答\n{s}\n", encoding="utf-8")
        data["state"]["1"] = {s: {"ok": True, "model": f"p/m{s}"} for s in seats}
        rtl.run_jobs = lambda run, data, jobs, record: None
        rtl.run_stance(run, data)
        prompt = (run / "tasks" / "stance-A.md").read_text(encoding="utf-8")
        self.assertIn("另外五份参考", prompt)
        self.assertEqual(prompt.count("【参考 "), 5)
        self.assertEqual(len(data["stance"]["A"]["refs"]), 5)

    def test_start_reads_latest_user_message_and_attachment(self):
        rtl = self.rtl
        rtl.INBOUND.mkdir()
        (rtl.INBOUND / "note---abc.txt").write_text("附件里的数据", encoding="utf-8")
        history = {"messages": [
            {"role": "user", "content": "旧问题"},
            {"role": "assistant", "content": [{"type": "text", "text": "回答"}]},
            {"role": "user", "content": [{"type": "text", "text":
                "[media attached: media://inbound/note---abc.txt (text/plain)]\n新问题？ media://inbound/../../etc/passwd"}]},
            {"role": "assistant", "content": [{"type": "toolcall"}]},
        ]}
        rtl.gateway_call = lambda method, params, timeout_ms=30_000: (True, history)
        out = io.StringIO()
        with redirect_stdout(out):
            rtl.main(["start", "--session-key", KEY])
        self.assertIn("已开始 Roundtable Lite", out.getvalue())
        run = self.launched[0]
        question = (run / "question.md").read_text()
        self.assertIn("新问题？", question)
        self.assertIn("附件里的数据", question)
        self.assertNotIn("旧问题", question)
        self.assertNotIn("root:", question)
        self.assertEqual(rtl.load_run(run)["session_key"], KEY)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            rtl.main(["start", "--session-key", "bad key; rm -rf /"])

        history["messages"].append({"role": "assistant", "content": "别的会话转来的问题",
                                    "provenance": {"kind": "inter_session"}})
        history["messages"].append({"role": "assistant", "content": [{"type": "text", "text": "Roundtable Lite 进度"}]})
        with redirect_stdout(io.StringIO()):
            rtl.main(["start", "--session-key", KEY])
        self.assertEqual((self.launched[-1] / "question.md").read_text().strip(), "别的会话转来的问题")

    def test_long_result_is_split(self):
        rtl = self.rtl
        rtl.MAX_INJECT_BYTES = 400
        report = {"summary": "摘要", "title": "三份最终答案", "footer": "运行情况：无",
                  "answers": ["<details>\n" + "长" * 300 + "\n</details>", "<details>\n短\n</details>"]}
        self.assertTrue(rtl.deliver(KEY, report))
        texts = [t for _, t in self.injected]
        self.assertEqual(len(texts), 5)
        self.assertIn("运行情况", texts[0])
        self.assertEqual("".join(texts[1:-1]), report["answers"][0])
        self.assertTrue(texts[-1].endswith("</details>"))

    def test_uncertain_launcher_must_not_clobber_running_worker(self):
        rtl = self.rtl
        run = self.new()
        def started(*args, **kw):
            data = rtl.load_run(run)
            data["status"] = "running"
            data["state"]["1"] = {"A": {"ok": False, "refs": []}}
            rtl.save_run(run, data)
            return SimpleNamespace(returncode=1)
        with patch.object(rtl.shutil, "which", return_value="systemd-run"), \
                patch.object(rtl.subprocess, "run", side_effect=started), \
                patch.object(rtl.subprocess, "Popen") as start:
            self.real_launch(run)
        start.assert_not_called()
        self.assertEqual(rtl.load_run(run)["status"], "running")
        self.assertIn("1", rtl.load_run(run)["state"])

    def test_cancel_wins_race_with_worker_error_and_resume(self):
        rtl = self.rtl
        run = self.new()
        def interrupted(*args):
            rtl.main(["cancel", "--session-key", KEY])
            raise RuntimeError("child exited after stop")
        with redirect_stdout(io.StringIO()), patch.object(rtl, "run_round", interrupted):
            try:
                rtl.run_all(run)
            except RuntimeError:
                pass
        self.assertEqual(rtl.load_run(run)["status"], "cancelled")
        with redirect_stdout(io.StringIO()):
            rtl.run_all(run)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.injected, [])

    def test_cancel_between_rounds_suppresses_progress_and_final(self):
        rtl = self.rtl
        run = self.new()
        original = rtl.run_round
        def stopped(*args):
            original(*args)
            rtl.main(["cancel", "--session-key", KEY])
        with redirect_stdout(io.StringIO()), patch.object(rtl, "run_round", stopped):
            rtl.run_all(run)
        self.assertEqual(rtl.load_run(run)["status"], "cancelled")
        self.assertCountEqual(self.calls, ["r1-A", "r1-B", "r1-C"])
        self.assertEqual(self.injected, [])

    def test_lite_unit_probe_handles_service_and_bus_states(self):
        rtl = self.rtl
        run = self.new()
        data = {"status": "running", "unit": f"rtl-{run.name}"}
        for rc, alive in ((0, True), (3, False), (4, False), (1, True)):
            with patch.object(rtl.subprocess, "run", return_value=SimpleNamespace(returncode=rc)):
                self.assertEqual(rtl.is_alive(run, data), alive)
        with patch.object(rtl.subprocess, "run", side_effect=OSError("bus missing")):
            self.assertTrue(rtl.is_alive(run, data))

    def test_foreground_resume_outlives_original_unit(self):
        rtl, run = self.rtl, self.new(rounds=1)
        data = rtl.load_run(run)
        data.update(status="running", unit=f"rtl-{run.name}")
        rtl.save_run(run, data)
        run_round = rtl.run_round

        def during_resume(*args):
            self.assertFalse(rtl.run_state.finished("lite", run, rtl.load_run(run)))
            err = io.StringIO()
            with self.assertRaises(SystemExit), redirect_stderr(err):
                rtl.main(["start", "--session-key", KEY])
            self.assertIn("已有一场讨论在进行", err.getvalue())
            run_round(*args)

        with patch.object(rtl.subprocess, "run", return_value=SimpleNamespace(returncode=3)), \
                patch.object(rtl, "run_round", during_resume):
            rtl.main(["run", str(run)])
        self.assertEqual(self.launched, [])

    def test_cancel_persisted_before_unit_stop(self):
        rtl = self.rtl
        run = self.new()
        data = rtl.load_run(run)
        data["unit"] = "rtl-" + run.name
        rtl.save_run(run, data)
        seen = []
        def stop(*args, **kw):
            seen.append(rtl.load_run(run)["status"])
            return SimpleNamespace(returncode=0)
        with redirect_stdout(io.StringIO()), patch.object(rtl.subprocess, "run", side_effect=stop):
            rtl.main(["cancel", "--session-key", KEY])
        self.assertEqual(seen, ["cancelled"])

    def test_cancel_never_signals_unverified_process_group(self):
        rtl = self.rtl
        run = self.new()
        (run / "pid").write_text("0")
        with redirect_stdout(io.StringIO()), patch.object(rtl.os, "killpg") as kill:
            rtl.main(["cancel", "--session-key", KEY])
        kill.assert_not_called()
        self.assertEqual(rtl.load_run(run)["status"], "cancelled")

    def test_sigterm_does_not_notify_failure(self):
        rtl = self.rtl
        run = self.new()
        previous = rtl.signal.getsignal(rtl.signal.SIGTERM)
        def terminate(*args):
            handler = rtl.signal.getsignal(rtl.signal.SIGTERM)
            if handler != previous and callable(handler):
                handler(rtl.signal.SIGTERM, None)
            raise RuntimeError("terminated")
        with patch.object(rtl, "run_round", terminate):
            try:
                rtl.main(["run", str(run)])
            except RuntimeError:
                pass
        self.assertEqual(rtl.signal.getsignal(rtl.signal.SIGTERM), previous)
        self.assertEqual(rtl.load_run(run)["status"], "cancelled")
        self.assertEqual(self.injected, [])

    def test_resume_completes_interrupted_calls_only(self):
        rtl = self.rtl
        for phase in ("round", "stance"):
            with self.subTest(phase=phase):
                run = self.new(rounds=1)
                data = rtl.load_run(run)
                rtl.run_round(run, data, 1)
                if phase == "round":  # A 的调用在写回结果前中断
                    data["state"]["1"]["A"] = {"ok": False, "refs": []}
                else:
                    data["stance"]["A"] = {"done": False, "refs": ["B", "C"]}
                data["status"] = "running"
                rtl.save_run(run, data)
                self.calls.clear()
                rtl.run_all(run)
                self.assertEqual([c for c in self.calls if c.startswith("r1")], ["r1-A"] if phase == "round" else [])
                self.assertIn("stance-A", self.calls)
                self.assertEqual(rtl.load_run(run)["status"], "done")

    def test_failed_run_can_be_resumed(self):
        rtl = self.rtl
        self.failures = {f"r1-{s}": 2 for s in "ABC"}
        run = self.new(rounds=1)
        with self.assertRaises(RuntimeError):
            rtl.run_all(run)
        self.assertEqual(rtl.load_run(run)["status"], "failed")
        data = rtl.run_all(run)
        self.assertEqual((data["status"], data["error"]), ("done", None))

    def test_concurrent_resume_does_not_dispatch(self):
        rtl = self.rtl
        run = self.new()
        with (run / "worker.lock").open("a") as lock:
            rtl.fcntl.flock(lock, rtl.fcntl.LOCK_EX)
            with redirect_stdout(io.StringIO()):
                rtl.run_all(run)
        self.assertEqual(self.calls, [])

    def test_status_and_cancel(self):
        rtl = self.rtl
        run = self.new()
        rtl.is_alive = lambda run, data: True
        err = io.StringIO()
        with self.assertRaises(SystemExit), redirect_stderr(err):
            rtl.main(["start", "--session-key", KEY])
        self.assertIn("已有一场讨论在进行", err.getvalue())
        self.assertEqual(self.launched, [])
        out = io.StringIO()
        with redirect_stdout(out):
            rtl.main(["status", "--session-key", KEY])
            rtl.main(["cancel", "--session-key", KEY])
        self.assertIn("正在进行：第 1/3 轮", out.getvalue())
        self.assertIn("已停止", out.getvalue())
        self.assertEqual(rtl.load_run(run)["status"], "cancelled")

    def test_duplicate_json_keys_fail_closed(self):
        for fields in ('"status":"不同意","status":"同意","reference":1',
                       '"status":"同意","reference":2,"reference":1',
                       '"status":"同意","reference":1,"reason":"旧","reason":"新"'):
            raw = '[{' + fields + ',"differences":[],"style":[],"reason":"相同"}]'
            views = self.rtl.parse_stance(raw, ["B", "C"])
            self.assertTrue(all(v["stance"] == "unknown" for v in views.values()))

    def test_strict_stance_schema_contradictions_and_duplicates(self):
        row = {"reference":1,"status":"同意","reason":"结论条件相同","differences":[],"style":["排版不同"]}
        parse = lambda rows: self.rtl.parse_stance(json.dumps(rows, ensure_ascii=False), ["B"])["B"]["stance"]
        self.assertEqual(parse([row]), "agree")
        self.assertEqual(parse([row, row]), "unknown")
        for status in ("不太同意", "并非同意", "不能同意", ""):
            self.assertEqual(parse([{**row,"status":status}]), "unknown")
        self.assertEqual(parse([{**row,"differences":[{"category":"关键条件/依据","detail":"预算"}]}]), "unknown")
        self.assertEqual(parse([{**row,"differences":[{"category":"非关键细节","detail":"例子"}]*4}]), "unknown")
        self.assertEqual(parse([{**row,"reference":99}]), "unknown")
        self.assertEqual(parse([{**row,"reason":""}]), "unknown")

    def test_reasons_are_readable_and_name_the_seat(self):
        view = {"stance": "partial", "reason": "参考 1 没写预算，参考2 与它相反，参考 9 原样保留，双方都参考 2 篇、参考 12 份资料", "style": ["参考 1 篇幅更长。", "语气更肯定"],
                "differences": [{"category": "关键条件/依据", "detail": "我的终稿写了预算，参考 1 没有"}]}
        data = {"seats": {s: "p/m" for s in "ABC"}, "rounds": 1, "state": {"1": {s: {"ok": True, "model": "p/m"} for s in "ABC"}},
                "stance": {"A": {"ok": True, "model": "p/m", "refs": ["C", "B"], "views": {"C": view}}}}
        self.assertEqual(self.rtl.stance_reasons(data, {"A": 1, "B": 1, "C": 1})[:3], [
            "- **A 看 C**：部分同意。答案 C 没写预算，答案 B 与它相反，参考 9 原样保留，双方都参考 2 篇、参考 12 份资料",
            "  - 关键条件/依据：我的终稿写了预算，答案 C 没有",
            "  - 表达：答案 C 篇幅更长；语气更肯定"])

    def test_identity_and_missing_directed_view_cannot_confirm(self):
        self.stance_reply = json.dumps([{ "reference":i, "status":"同意","reason":"条件相同","differences":[],"style":[]} for i in (1,2)])
        run = self.new()
        data = self.rtl.run_all(run)
        finals = self.rtl.final_rounds(data)
        self.assertIn("三方一致", "".join(self.rtl.consensus_lines(data, finals)))
        for actual in (None, "different/model", "else/claude-sonnet-5-5"):
            data["stance"]["A"]["model"] = actual
            self.assertNotIn("三方一致", "".join(self.rtl.consensus_lines(data, finals)))
        data["stance"]["A"]["model"] = data["seats"]["A"]
        data["stance"]["B"]["views"].pop("C")
        self.assertNotIn("三方一致", "".join(self.rtl.consensus_lines(data, finals)))

    def prepared_delivery(self):
        run = self.new(rounds=1)
        data = self.rtl.run_all(run)
        data["delivery"] = {"status":"pending","parts":[{"index":i,"text":str(i),"status":"pending"} for i in range(3)]}
        self.rtl.save_run(run, data)
        return run, data

    def test_partial_delivery_resend_zero_calls_skips_confirmed(self):
        run, data = self.prepared_delivery()
        before = len(self.calls)
        sent = []
        def send(key, text):
            sent.append(text)
            return ("failed", {"definitely_not_sent":True}) if text == "1" else ("confirmed", {"messageId":text})
        self.rtl.send_part = send
        self.assertFalse(self.rtl.deliver_saved(run, data))
        self.assertEqual(data["delivery"]["status"], "failed")
        self.rtl.send_part = lambda key, text: (sent.append(text) or "confirmed", {"messageId":text})
        with redirect_stdout(io.StringIO()):
            self.rtl.main(["resend","--run",str(run)])
            self.rtl.main(["resend","--run",str(run)])
        self.assertEqual(sent, ["0","1","2","1"])
        self.assertEqual(len(self.calls), before)
        self.assertIn("已确认发回", self.rtl.describe(run, self.rtl.load_run(run)))

    def test_timeout_and_crash_unknown_not_blindly_resent(self):
        run, data = self.prepared_delivery()
        sent = []
        def timeout(key, text):
            sent.append(text)
            raise TimeoutError("lost receipt")
        self.rtl.send_part = timeout
        self.rtl.deliver_saved(run, data)
        self.assertEqual(data["delivery"]["status"], "unknown")
        self.rtl.deliver_saved(run, data)
        self.assertEqual(sent, ["0","1","2"])
        self.assertIn("尚未确认送达", self.rtl.describe(run,data))
        self.rtl.gateway_call = lambda *args: (True, {})
        self.assertEqual(self.rtl.send_part.__name__, "timeout")
        # Real send_part classifies malformed successful envelopes conservatively.
        spec = importlib.util.spec_from_file_location("receipt_probe", SKILL / "scripts/rtl.py")
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        module.gateway_call = lambda *args: (True, {})
        self.assertEqual(module.send_part(KEY,"text")[0], "unknown")
        module.gateway_call = lambda *args: (True, {"status":"failed"})
        self.assertEqual(module.send_part(KEY,"text")[0], "unknown")
        module.gateway_call = lambda *args: (True, {"messageId":"abc"})
        self.assertEqual(module.send_part(KEY,"text")[0], "confirmed")

    def test_gateway_rejections_require_proven_preflight_failure(self):
        spec = importlib.util.spec_from_file_location("gateway_probe", SKILL / "scripts/rtl.py")
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        module.openclaw_bin = lambda: "openclaw"  # The subprocess itself is mocked below.
        for error, expected in (
            ({"type":"gateway_request_error","code":"INVALID_REQUEST","message":"append threw after write"}, "unknown"),
            ({"type":"gateway_request_error","code":"INVALID_REQUEST","message":"session not found"}, "failed"),
            ({"type":"gateway_credentials_required","message":"auth unavailable before transport"}, "failed"),
            ({"type":"gateway_request_error","code":"UNAVAILABLE","message":"timeout"}, "unknown")):
            proc=SimpleNamespace(returncode=1, stdout=json.dumps({"ok":False,"error":error}),stderr="")
            with patch.object(module.subprocess,"run",return_value=proc):
                self.assertEqual(module.send_part(KEY,"text")[0],expected)

    def test_legacy_delivery_and_terminal_ask_truthful(self):
        run, data = self.prepared_delivery()
        data.pop("delivery")
        self.rtl.save_run(run,data)
        before = len(self.injected)
        self.assertFalse(self.rtl.deliver_saved(run,data))
        self.assertEqual(len(self.injected),before)
        self.assertIn("历史未记录",self.rtl.describe(run,data))
        data["session_key"] = None
        data["delivery"] = {"status":"not_required","parts":[]}
        self.rtl.save_run(run,data)
        self.assertTrue(self.rtl.deliver_saved(run,data))
        self.assertIn("不要求发回",self.rtl.describe(run,data))

    def test_lite_count_feedback_and_final_unmet_no_extra_calls(self):
        run = self.rtl.new_run("选择什么？\n不超过3字",self.rtl.load_settings(),2,KEY)
        self.rtl.run_all(run)
        self.assertEqual(len(self.calls), 9)
        self.assertIn("上一版完整回答计数",(run/"tasks/r2-A.md").read_text())
        self.assertIn("未满足",(run/"reply.md").read_text())
        self.assertIn("首轮结论",(run/"reply.md").read_text())
        self.assertNotIn("首轮一致**",(run/"reply.md").read_text())


if __name__ == "__main__":
    unittest.main()
