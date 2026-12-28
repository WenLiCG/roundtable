"""rt.py 的端到端测试：在临时工作区里跑真实命令行。

运行：cd skills/roundtable/engines/plus/scripts && python3 -I -m unittest discover -s . -p 'test_*.py'
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
R1 = ["结论", "完整回答", "关键依据", "不确定与前提"]
REVISE = ["对其他答案的意见", "修改记录", "结论", "完整回答", "关键依据", "不确定与前提", "仍存在的分歧"]
SETTINGS = {
    "seats": {"A": "anthropic/claude-sonnet-5-5", "B": "openai/gpt-6.1-sol", "C": "deepseek/deepseek-flash"},
    "rounds": 3,
    "hang_guard_seconds": 1800,
    "language": "中文",
    "timezone": "Asia/Shanghai",
}


class RoundtableTest(unittest.TestCase):
    def test_vendor_mentions_boundaries(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("plustest_rt", SKILL / "scripts" / "rt.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.vendor_mentions("用 Scopus 搜索，面向 anthropic 的问题", "Anthropic"), [])
        self.assertEqual(module.vendor_mentions("我是Codex，比较 Claude 和 Gemini。", "Claude"), ["Codex", "Gemini"])

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = self.tmp / "ws"
        dest = self.ws / "skills" / "roundtable" / "engines" / "plus"
        shutil.copytree(SKILL, dest, ignore=shutil.ignore_patterns("__pycache__", "test_*.py"))
        shutil.copytree(SKILL.parents[1] / "scripts", self.ws / "skills" / "roundtable" / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__", "tests"))
        (self.ws / "plus").mkdir()
        (self.ws / "plus" / "settings.json").write_text(json.dumps(SETTINGS), encoding="utf-8")
        self.script = dest / "scripts" / "rt.py"
        self.rel = "plus/runs/20261028-0900-test"
        self.run = self.ws / self.rel

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_cancelled_run_is_closed_for_good(self):
        self.rt("new", self.rel)
        self.fill(self.run / "question.md")
        self.rt("round", self.rel, "1")
        self.rt("cancel", self.rel, "--reason", "不需要了")
        self.assertEqual((self.state()["status"], self.state()["cancel_reason"]), ("cancelled", "不需要了"))
        self.assertIn("没有未完成的场次", self.rt("status"))
        self.assertIn("本场已取消", self.rt("status", self.rel))
        for args in (["check", self.rel, "1"], ["round", self.rel, "1", "--retry", "A"], ["digest", self.rel], ["finish", self.rel]):
            self.assertIn("本场已取消", self.rt(*args, code=2))
        self.assertIn("已经结束", self.rt("cancel", self.rel, code=2))

    def test_local_settings_replace_the_lineup(self):
        local = {"seats": {"A": "x/one", "B": "y/two"}, "rounds": 2}
        (self.ws / "plus" / "settings.local.json").write_text(json.dumps(local), encoding="utf-8")
        self.rt("new", self.rel)
        self.assertEqual((self.state()["seats"], self.state()["rounds"]), (local["seats"], 2))
        self.assertEqual(self.state()["hang_guard_seconds"], 1800)

    def rt(self, *args, code=0):
        p = subprocess.run([sys.executable, "-I", str(self.script), *args],
                           cwd=self.ws, capture_output=True, text=True)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def state(self):
        return json.loads((self.run / "run.json").read_text(encoding="utf-8"))

    def fill(self, path, text="填好了"):
        body = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"（待填[^）]*）", text, body), encoding="utf-8")

    def answer(self, seat, n, complete=True, extra="", sections=None):
        names = sections or (R1 if n == 1 else REVISE)
        content = {
            "结论": f"{seat}{n} 的结论：选单盘加外部备份。",
            "完整回答": f"{seat}{n} 的完整回答。{extra}",
            "关键依据": "3-2-1 备份原则｜常识｜已核实\nRAID 不能防误删｜推理｜未核实",
            "修改记录": f"{seat}{n} 改了预算 ← 采纳答案X的一点",
            "对其他答案的意见": f"答案X｜指出问题｜{seat}{n} 的意见",
        }
        body = "\n\n".join(f"## {h}\n{content.get(h, f'{seat}{n} 的{h}')}" for h in names)
        if complete:
            body += f"\n\n<<<END {self.run.name} {seat} R{n}>>>\n"
        path = self.run / f"r{n}" / f"{seat}.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(body, encoding="utf-8")

    def spawns(self, out):
        return [json.loads(ln) for ln in out.splitlines() if ln.startswith("{")]

    def start(self, *opts):
        self.rt("new", self.rel, *opts)
        self.fill(self.run / "question.md", "家庭 NAS 用 RAID1 还是单盘加外部备份？")

    def test_six_seats_with_new_roles(self):
        self.start("--seats", "A,B,C,D,E,F", "--model", "D=xai/grok-d", "--model", "E=google/gemini-e", "--model", "F=mistral/large-f")
        data = self.state()
        self.assertEqual(list(data["seats"]), list("ABCDEF"))
        self.assertEqual(data["seats"]["E"], "google/gemini-e")
        lines = self.spawns(self.rt("round", self.rel, "1"))
        self.assertEqual([x["seat"] for x in lines], list("ABCDEF"))
        task = lambda s: (self.run / "tasks" / f"r1-{s}.a1.md").read_text(encoding="utf-8")
        self.assertIn("你另外负责落地：", task("D"))
        self.assertIn("你另外负责风险审查：", task("E"))
        self.assertIn("你另外负责使用者视角：", task("F"))

    def load_rt(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(f"rt_{id(self)}", self.script)
        rt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rt)
        return rt

    def test_digest_skeleton_scales_past_three(self):
        rt = self.load_rt()
        self.assertIn("### 三方一致", rt.digest_skeleton(3))
        for n in (4, 5, 6):
            text = rt.digest_skeleton(n)
            self.assertIn(f"### 全体一致（{n} 方）", text)
            self.assertIn("### 多数一致", text)
            self.assertIn("### 仍有分歧", text)
            self.assertNotIn("三方一致", text)
        self.assertEqual(rt.role_name("D"), "落地")

    def test_full_three_rounds(self):
        self.rt("new", self.rel)
        self.assertIn("还有待填项", self.rt("round", self.rel, "1", code=2))
        self.fill(self.run / "question.md", "家庭 NAS 用 RAID1 还是单盘加外部备份？")

        lines = self.spawns(self.rt("round", self.rel, "1"))
        self.assertEqual([x["seat"] for x in lines], ["A", "B", "C"])
        spawn = lines[1]["spawn"]
        self.assertEqual(spawn["model"], "openai/gpt-6.1-sol")
        self.assertEqual(spawn["runTimeoutSeconds"], 1800)
        self.assertEqual((spawn["context"], spawn["completionTarget"]), ("isolated", "parent"))
        task = (self.run / "tasks" / "r1-B.a1.md").read_text(encoding="utf-8")
        self.assertIn("家庭 NAS", task)
        self.assertIn(f"<<<END {self.run.name} B R1>>>", task)
        self.assertIn("只写你自己的输出文件", task)
        self.assertIn("你另外负责找错：", task)
        self.assertIn("查证最多 10 次", task)
        self.assertNotIn("【重试】", task)
        self.assertIsNone(re.search(r"\{[A-Z_]+\}", task))

        self.rt("check", self.rel, "1", code=3)
        self.rt("dispatched", self.rel, "1", "A,anthropic/claude-sonnet-5-5,ra",
                "B,openai/gpt-6.1-sol,rb", "C,deepseek/deepseek-flash,rc")
        for s in "ABC":
            self.answer(s, 1)
        self.assertIn("下一步：round", self.rt("check", self.rel, "1"))

        self.spawns(self.rt("round", self.rel, "2"))
        task = (self.run / "tasks" / "r2-A.a1.md").read_text(encoding="utf-8")
        for s in "ABC":
            self.assertIn(f"<<<答案 {s} 开始", task)
            self.assertIn(f"{s}1 的完整回答", task)
        self.assertNotIn("<<<END", task.split("文件最后一行")[0])
        self.assertIsNone(re.search(r"anthropic|openai|deepseek|claude|gpt", task, re.I))
        self.assertIsNone(re.search(r"\{[A-Z_]+\}", task))
        for needle in ("已核实过的依据直接沿用", "你另外负责建构：", "查证最多 5 次", "你核实过", "上一版的 1.2 倍"):
            self.assertIn(needle, task)
        self.assertNotIn("这是最后一轮", task)

        self.answer("A", 2)
        self.answer("B", 2, complete=False)
        self.answer("C", 2)
        self.assertIn("缺结束标记", self.rt("check", self.rel, "2", code=3))
        order = self.state()["state"]["2"]["B"]["order"]
        self.assertEqual(len(self.spawns(self.rt("round", self.rel, "2", "--retry", "B"))), 1)
        self.assertTrue((self.run / "r2" / "B.attempt1.md").exists())
        retry_task = (self.run / "tasks" / "r2-B.a2.md").read_text(encoding="utf-8")
        self.assertIn("【重试】上次没有完成：缺结束标记", retry_task)
        self.assertIn(str(self.run / "r2" / "B.attempt1.md"), retry_task)
        self.assertEqual(self.state()["state"]["2"]["B"]["order"], order)
        self.rt("round", self.rel, "2", "--retry", "B", code=2)
        self.answer("B", 2)
        self.rt("check", self.rel, "2")

        self.rt("round", self.rel, "3")
        self.assertIn("这是最后一轮", (self.run / "tasks" / "r3-C.a1.md").read_text(encoding="utf-8"))
        self.answer("A", 3)
        self.rt("failed", self.rel, "3", "B", "--reason", "quota")
        self.answer("C", 3, extra="作为 Claude，我认为……")
        self.assertIn("可能暴露身份", self.rt("check", self.rel, "3"))

        self.rt("digest", self.rel)
        digest_input = (self.run / "digest-input.md").read_text(encoding="utf-8")
        for needle in ("第1轮结论", "第3轮修改记录", "对方没有机会再回应", "RAID 不能防误删", "第3轮 B 未完成",
                       "第2轮 B 重试过一次"):
            self.assertIn(needle, digest_input)
        self.assertNotIn("<<<END", digest_input)
        self.assertIn("A claude-sonnet-5-5（建构），B gpt-6.1-sol（找错）", digest_input)
        skeleton = (self.run / "digest.md").read_text(encoding="utf-8")
        for needle in ("### 三方一致", "「同源」", "「未给出可核验的改口依据」"):
            self.assertIn(needle, skeleton)

        self.rt("finish", self.rel, code=2)
        self.fill(self.run / "digest.md")
        self.rt("finish", self.rel)
        final = (self.run / "final.md").read_text(encoding="utf-8")
        self.assertIn("### 答案 B · gpt-6.1-sol · 找错（第2轮终稿）", final)
        self.assertIn("阵容：A claude-sonnet-5-5（建构） · B gpt-6.1-sol（找错） · C deepseek-flash（替代与量化）", final)
        self.assertIn("#### 完整回答\n\nA3 的完整回答。", final)
        for process_text in ("A3 改了预算", "A3 的意见", "A3 的仍存在的分歧"):
            self.assertNotIn(process_text, final)
        self.assertIn("A3 的不确定与前提", final)
        self.assertIn("实际 anthropic/claude-sonnet-5-5", final)
        reply = (self.run / "reply.md").read_text(encoding="utf-8")
        self.assertEqual(reply.count("<details>"), 3)
        self.assertEqual(reply.count("</details>"), 3)
        self.assertIn("<summary>答案 C · deepseek-flash · 替代与量化（第3轮终稿）</summary>", reply)
        self.assertIn("运行情况：第2轮 B 重试过一次；第3轮 B 未完成：quota", reply)
        self.assertIn("本场已完成", self.rt("status", self.rel))
        self.assertIn("没有未完成的场次", self.rt("status"))

    def test_forward_fenced_example(self):
        rt = self.load_rt()
        body = "````text\n```\n## 修改记录\n不要丢失本行\n```\n````"
        text = f"## 结论\n示例\n## 完整回答\n{body}\n## 修改记录\n编辑"
        forwarded = rt.answer_body(text)
        self.assertEqual(forwarded, f"## 结论\n\n示例\n\n## 完整回答\n\n{body}")
        self.assertEqual(rt.split_sections(text)["修改记录"], "编辑")
        self.assertEqual(rt.demote(forwarded), f"### 结论\n\n示例\n\n### 完整回答\n\n{body}")

    def test_invalid_fence_openers_leave_process_headings_visible(self):
        rt = self.load_rt()
        for line in ("    ```md", "\t~~~", "```a`b", "~~"):
            with self.subTest(line=line):
                text = f"## 完整回答\r\n\r\n{line}\r\n## 修改记录：\r\n编辑\r\n## 关键依据\r\n甲"
                self.assertEqual(rt.split_sections(text).get("修改记录"), "编辑")
                body = rt.answer_body(text)
                self.assertEqual(body, f"## 完整回答\n\n{line}\n\n## 关键依据\n\n甲")
                self.assertEqual(rt.demote(body), f"### 完整回答\n\n{line}\n\n### 关键依据\n\n甲")

    def test_fenced_headings_cannot_supply_required_sections(self):
        rt = self.load_rt()
        path = self.tmp / "answer.md"
        end = "<<<END example A R1>>>"
        example = "~~~~\n```\n## 关键依据\n示例\n## 不确定与前提\n未知\n## 修改记录\n代码\n```"
        for suffix in (f"\n~~~~\n{end}", ""):
            with self.subTest(suffix=suffix):
                text = f"## 结论\n甲\n## 完整回答\n{example}{suffix}"
                path.write_text(text, encoding="utf-8")
                issues = rt.validate_answer(path, end, R1)
                self.assertIn("缺少「关键依据」一节", issues)
                self.assertIn("缺少「不确定与前提」一节", issues)
                self.assertEqual("缺结束标记（没写完）" in issues, not suffix)
                self.assertIn(example, rt.answer_body(text))

    def test_code_blocks_and_heading_variants(self):
        self.start("--rounds", "1")
        self.rt("round", self.rel, "1")
        code = "```bash\n## 这不是标题\n# 注释\n```"
        for s in "ABC":
            self.answer(s, 1, extra=f"\n\n{code}")
        path = self.run / "r1" / "A.md"
        path.write_text(path.read_text(encoding="utf-8").replace("## 结论", "## 结论："), encoding="utf-8")
        self.assertIn("下一步：digest", self.rt("check", self.rel, "1"))
        self.rt("digest", self.rel)
        self.fill(self.run / "digest.md")
        self.rt("finish", self.rel)
        final = (self.run / "final.md").read_text(encoding="utf-8")
        self.assertIn(code, final)
        self.assertIn("A1 的结论", final)
        reply = (self.run / "reply.md").read_text(encoding="utf-8")
        self.assertIn("运行情况：各席均完成，没有重试、缺席或模型回退", reply)

    def test_two_seats_down_to_one(self):
        self.start("--seats", "A,B", "--rounds", "2")
        self.assertEqual(len(self.spawns(self.rt("round", self.rel, "1"))), 2)
        self.answer("A", 1)
        self.rt("failed", self.rel, "1", "B", "--reason", "auth")
        self.assertIn("下一步：digest", self.rt("check", self.rel, "1"))
        self.assertIn("只剩 1 席", self.rt("round", self.rel, "2", code=2))
        self.assertIn(f"digest {self.rel}", self.rt("status", self.rel))
        self.rt("digest", self.rel)
        self.assertIn("只有一份有效答案", (self.run / "digest.md").read_text(encoding="utf-8"))

    def test_model_override_and_fallback(self):
        self.start("--model", "C=deepseek/deepseek-v4-pro")
        self.assertEqual(self.state()["seats"]["C"], "deepseek/deepseek-v4-pro")
        self.rt("round", self.rel, "1")
        self.assertIn("模型回退", self.rt("dispatched", self.rel, "1", "C,deepseek/deepseek-flash,rc"))
        self.assertNotIn("模型回退", self.rt("dispatched", self.rel, "1", "A,claude-sonnet-5-5,ra"))

    def test_new_rejects_bad_input(self):
        self.rt("new", self.rel, "--seats", "A,D", code=2)
        self.rt("new", self.rel, "--seats", "A", code=2)
        self.rt("new", self.rel, "--model", "C=flash", code=2)
        self.rt("new", self.rel)
        self.rt("new", self.rel, code=2)

    def constraint(self, scope="answer", when="final", kind="hard", limit=3):
        file = self.run / "constraints.json"
        file.write_text(json.dumps([{"kind":kind,"scope":scope,"when":when,"metric":"mixed","limit":limit}]))
        self.rt("constraints",self.rel,"--file",str(file))

    def body_answer(self, seat, n, body, declaration=None):
        self.answer(seat,n)
        path = self.run/f"r{n}"/f"{seat}.md"
        text = re.sub(r"(## 完整回答\n).*?(?=\n\n## )",lambda m:m[1]+body,path.read_text(),flags=re.S)
        if declaration:
            text = text.replace("<<<END",f"## 压缩声明\n{declaration}\n\n<<<END")
        path.write_text(text)

    def test_hard_exact_boundary_shared_compression_budget(self):
        self.start("--rounds","1")
        self.constraint()
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"甲乙丙丁" if seat=="A" else "甲乙丙")
        self.assertIn("唯一重试压缩",self.rt("check",self.rel,"1",code=3))
        self.assertEqual(self.state()["state"]["1"]["B"]["length"][0]["count"],3)
        self.assertEqual(len(self.spawns(self.rt("round",self.rel,"1","--retry","A"))),1)
        self.body_answer("A",1,"甲乙丙","实质内容未变化")
        self.assertIn("待检查压缩实质变化",self.rt("check",self.rel,"1",code=3))
        self.rt("review-compression",self.rel,"1","A","--changed","no","--note","已对照主结论、关键条件和来源：未变")
        self.rt("check",self.rel,"1")
        self.assertEqual(self.state()["state"]["1"]["A"]["attempt"],2)
        self.rt("round",self.rel,"1","--retry","A",code=2)

    def test_compression_exhaustion_preserves_substantive_original(self):
        self.start("--rounds","1"); self.constraint()
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"原有实质答案" if seat=="A" else "甲")
        self.rt("check",self.rel,"1",code=3)
        original=(self.run/"r1/A.md").read_text()
        self.rt("round",self.rel,"1","--retry","A")
        self.body_answer("A",1,"还是过长的答案","未变")
        self.assertIn("保留原有实质答案",self.rt("check",self.rel,"1"))
        self.assertEqual((self.run/"r1/A.md").read_text(),original)
        self.assertTrue(self.state()["state"]["1"]["A"]["length_unmet"])
        self.rt("failed",self.rel,"1","A","--reason","quota",code=2)
        self.rt("digest",self.rel)
        self.assertIn("原有实质答案已保留",(self.run/"digest-input.md").read_text())

    def test_compression_call_failure_preserves_original(self):
        self.start("--rounds","1"); self.constraint()
        self.rt("round",self.rel,"1")
        self.rt("dispatched",self.rel,"1","A,original/model,first")
        for seat in "ABC": self.body_answer(seat,1,"甲乙丙丁" if seat=="A" else "甲")
        self.rt("check",self.rel,"1",code=3)
        original=(self.run/"r1/A.md").read_text()
        self.rt("round",self.rel,"1","--retry","A")
        self.rt("dispatched",self.rel,"1","A,retry/model,second")
        self.rt("failed",self.rel,"1","A","--reason","quota")
        self.assertEqual((self.run/"r1/A.md").read_text(),original)
        self.assertEqual(self.state()["state"]["1"]["A"]["status"],"accepted")
        self.assertEqual(self.state()["state"]["1"]["A"]["resolved"],"original/model")
        self.assertEqual(self.state()["state"]["1"]["A"]["compression_retry_receipt"]["resolved"],"retry/model")

    def test_final_compression_semantic_change_and_hash_bound_review(self):
        self.start("--rounds","1"); self.constraint()
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"甲乙丙丁" if seat=="A" else "甲")
        self.rt("check",self.rel,"1",code=3); self.rt("round",self.rel,"1","--retry","A")
        self.body_answer("A",1,"甲","实质内容变化：主结论变更")
        path=self.run/"r1/A.md";path.write_text(path.read_text().replace("选单盘加外部备份","选RAID1"))
        self.rt("review-compression",self.rel,"1","A","--changed","yes","--note","主结论及条件改变，来源保留")
        path.write_text(path.read_text().replace("选RAID1","选RAID2"))
        self.rt("check",self.rel,"1",code=3) # stale review not accepted
        self.rt("review-compression",self.rel,"1","A","--changed","no","--note","主持声明未改，脚本仍保守比较受保护小节")
        self.rt("check",self.rel,"1")
        self.assertTrue(self.state()["state"]["1"]["A"]["unreviewed_final_edit"])
        self.rt("digest",self.rel)
        self.assertIn("作者末轮新修订，未经其他席复核",(self.run/"digest-input.md").read_text())

    def test_soft_and_final_intermediate_are_feedback_only(self):
        self.start("--rounds","2"); self.constraint()
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"甲乙丙丁")
        self.rt("check",self.rel,"1")
        self.rt("round",self.rel,"2")
        self.assertIn("上一版完整回答计数",(self.run/"tasks/r2-A.a1.md").read_text())
        # Change only fixture configuration to test soft policy, never a runtime route.
        data=self.state();data["constraints"][0]["kind"]="soft";(self.run/"run.json").write_text(json.dumps(data))
        for seat in "ABC": self.body_answer(seat,2,"甲乙丙丁")
        self.rt("check",self.rel,"2")
        self.assertFalse(self.state()["state"]["2"]["A"].get("needs_compression",False))

    def test_each_round_enforced_no_ten_percent_slack(self):
        self.start("--rounds","2"); self.constraint(when="each_round",limit=10)
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"甲"*11 if seat=="A" else "甲"*10)
        self.rt("check",self.rel,"1",code=3)
        self.assertEqual(self.state()["state"]["1"]["B"]["status"],"accepted")
        self.assertTrue(self.state()["state"]["1"]["A"]["needs_compression"])

    def test_format_retry_budget_not_duplicated_for_compression(self):
        self.start("--rounds","1"); self.constraint()
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.answer(seat,1,complete=seat!="A")
        self.rt("check",self.rel,"1",code=3)
        self.rt("round",self.rel,"1","--retry","A")
        self.body_answer("A",1,"甲乙丙丁")
        self.rt("check",self.rel,"1",code=3) # B/C still await compression
        self.assertEqual(self.state()["state"]["1"]["A"]["status"],"accepted")
        self.assertTrue(self.state()["state"]["1"]["A"]["length_unmet"])

    def test_total_reply_scope_not_per_seat(self):
        self.start("--rounds","1"); self.constraint(scope="final_reply",limit=250)
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"甲"*260)
        self.rt("check",self.rel,"1")
        self.rt("digest",self.rel);self.fill(self.run/"digest.md","无")
        self.assertIn("最终整条回复未满足硬上限",self.rt("finish",self.rel,code=2))
        self.rt("finish",self.rel,"--summary-only")
        self.assertIn("三份全文见附件",(self.run/"reply.md").read_text())
        self.assertIn("甲"*260,(self.run/"final.md").read_text())

    def test_digest_rejects_stale_consensus_after_final_change(self):
        self.start("--rounds","1");self.rt("round",self.rel,"1")
        for seat in "ABC":self.answer(seat,1)
        self.rt("check",self.rel,"1");self.rt("digest",self.rel);self.fill(self.run/"digest.md","旧共识")
        path=self.run/"r1/A.md";path.write_text(path.read_text().replace("选单盘加外部备份","改为RAID1"))
        self.assertIn("旧摘要共识不可复用",self.rt("finish",self.rel,code=2))
        self.rt("digest",self.rel,code=2)
        self.rt("check",self.rel,"1")
        self.rt("digest",self.rel)
        self.assertTrue((self.run/"digest.previous.md").exists())
        self.assertIn("（待填",(self.run/"digest.md").read_text())

    def test_accepted_edit_requires_bounded_revalidation_before_redigest(self):
        self.start("--rounds","1"); self.constraint(limit=30)
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"甲")
        self.rt("check",self.rel,"1"); self.rt("digest",self.rel)
        self.fill(self.run/"digest.md","旧共识")
        self.body_answer("A",1,"甲"*100)
        for command in ("digest","finish"):
            self.assertIn("先 check",self.rt(command,self.rel,code=2))
        self.rt("check",self.rel,"1",code=3)
        st=self.state()["state"]["1"]["A"]
        self.assertEqual(st["length"][0]["count"],100)
        self.assertFalse(st["length"][0]["met"])
        self.assertEqual(st["attempt"],1)
        self.rt("digest",self.rel,code=2)
        original=(self.run/"r1/A.md").read_bytes()
        self.rt("round",self.rel,"1","--retry","A")
        self.body_answer("A",1,"甲"*101,"未变")
        self.rt("check",self.rel,"1")
        self.assertEqual((self.run/"r1/A.md").read_bytes(),original)
        self.assertEqual(self.state()["state"]["1"]["A"]["attempt"],2)
        self.rt("digest",self.rel); self.fill(self.run/"digest.md","篇幅未满足")
        self.rt("finish",self.rel)
        self.assertIn("篇幅",(self.run/"reply.md").read_text())

    def test_accepted_compression_edit_cannot_reuse_semantic_review(self):
        self.start("--rounds","1"); self.constraint()
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"甲乙丙丁" if seat=="A" else "甲")
        self.rt("check",self.rel,"1",code=3)
        self.rt("round",self.rel,"1","--retry","A")
        self.body_answer("A",1,"甲","实质内容未变化")
        self.rt("review-compression",self.rel,"1","A","--changed","no","--note","对照结论条件来源未变")
        self.rt("check",self.rel,"1"); self.rt("digest",self.rel)
        self.fill(self.run/"digest.md","旧共识")
        path=self.run/"r1/A.md"
        path.write_text(path.read_text().replace("选单盘加外部备份","选RAID1"))
        self.rt("digest",self.rel,code=2); self.rt("finish",self.rel,code=2)
        self.rt("check",self.rel,"1",code=3)
        self.assertEqual(self.state()["state"]["1"]["A"]["attempt"],2)
        self.rt("digest",self.rel,code=2)
        self.rt("review-compression",self.rel,"1","A","--changed","no","--note","重新对照当前稿")
        self.rt("check",self.rel,"1")
        self.assertTrue(self.state()["state"]["1"]["A"]["unreviewed_final_edit"])
        self.rt("digest",self.rel); self.fill(self.run/"digest.md","已按当前稿重新整理")
        self.rt("finish",self.rel)
        self.assertIn("未经其他席复核",(self.run/"reply.md").read_text())

    def test_accepted_constraints_change_requires_fresh_count_check(self):
        self.start("--rounds","1"); self.constraint(limit=30)
        self.rt("round",self.rel,"1")
        for seat in "ABC": self.body_answer(seat,1,"甲乙丙")
        self.rt("check",self.rel,"1"); self.rt("digest",self.rel)
        self.fill(self.run/"digest.md","旧共识")
        # Offline corruption probe; runtime constraints command forbids changes.
        data=self.state(); data["constraints"][0]["limit"]=2
        (self.run/"run.json").write_text(json.dumps(data))
        self.rt("digest",self.rel,code=2); self.rt("finish",self.rel,code=2)
        self.rt("check",self.rel,"1",code=3)
        for st in self.state()["state"]["1"].values():
            self.assertEqual(st["attempt"],1)
            self.assertEqual(st["length"][0]["count"],3)
            self.assertFalse(st["length"][0]["met"])

    def test_legacy_run_without_constraint_fields_explicitly_unconfigured(self):
        self.start("--rounds","1")
        data=self.state();data.pop("constraints");data.pop("constraints_status")
        (self.run/"run.json").write_text(json.dumps(data))
        self.rt("round",self.rel,"1")
        for seat in "ABC":self.answer(seat,1)
        self.rt("check",self.rel,"1");self.rt("digest",self.rel)
        self.assertIn("历史未配置",(self.run/"digest-input.md").read_text())
        self.fill(self.run/"digest.md");self.rt("finish",self.rel)


if __name__ == "__main__":
    unittest.main()
