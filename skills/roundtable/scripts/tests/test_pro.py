"""Pro 的端到端测试：测试自己当主持，席位是只能读提示词、只能回文字的假 CLI。不联网、不调用模型。"""
import json
import re
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from bench import BIN, TMP, WS, Bench, pro

import debate  # pro.py 已经把引擎目录加进 sys.path

PAGE = "https://docs.example.com/limits"  # 假的检索员会列出它；原文预先放进缓存
LINEUP = ("codex/gpt-test", "claude/claude-test", "agy/gemini-test-high")  # 只有第一席拿得到网页原文
NATIVE = ("codex/gpt-test", "codex/gpt-other")


class ProTest(Bench):
    def setUp(self):
        super().setUp()
        self.manual = self.tmp / "用户 手册.md"
        self.manual.write_text("上限设为 0 表示不限。\n第二行。\n", encoding="utf-8")
        offline = mock.patch.object(pro.quotes, "_check_host", side_effect=pro.quotes.FetchError("测试不联网"))
        offline.start()
        self.addCleanup(offline.stop)

    def debate(self, *args, code=0):
        return self.main(debate.main, args, code)

    def open(self, *extra, models=LINEUP, rounds=2):
        """建场，并填好主持在派首答之前要填的问题包。"""
        chosen = [x for s, m in zip("ABCDEF", models) for x in ("--seat", f"{s}={m}")]
        self.new_output = self.cmd("new", "--mode", "pro", "--rounds", rounds, *chosen, "--question-file", self.question, "--material", self.manual, *extra)
        run = self.made(self.new_output)
        page = "官方文档：不设上限时填 0。\n其他取值按秒计。\n"
        pro.quotes.cache_put(pro.quotes.cache_dir_for(run.name), PAGE, PAGE, "text/plain", page.encode(), page, False)
        problem = run / "problem.md"
        problem.write_text(problem.read_text().replace("## 什么算证据\n", "## 什么算证据\n官方文档\n").replace("## 预先登记\n", "## 预先登记\n文档写了别的上限\n"))
        return run

    def ledger(self, run, extra="", seats=None):
        """主持核对完证据写的台账。"""
        seats = seats or list(self.data(run)["settings"]["seats"])
        rows = "".join(f"- E{i} ({s}-E1) | 支持 K1 | 家族 F{i} | 等级 A | 直接一手 是 | 核验 存在✓\n" for i, s in enumerate(seats, 1))
        rows += "".join(f"- E{i + 3} ({s}-E2) | 支持 K1 | 家族 F9 | 等级 D\n" for i, s in enumerate(seats, 1))
        claims, support = ", ".join(f"{s}-P1" for s in seats), ",".join(f"E{i}" for i in range(1, len(seats) + 1))
        (run / "ledger.md").write_text(f"# 台账\n\n## 证据台账\n{rows}{extra}\n## 主张台账\n- K1 ({claims}) | 上限是 0 | 事实 | 关键度 高 | 支持 {support} | "
                                       "反对 无 | 前提 无 | 状态 稳固\n\n## 一致类型与分诊\n独立一致\n")

    def first_round(self, *extra, **kw):
        """建场，跑完首答，主持核对证据、写好台账。"""
        run = self.open(*extra, **kw)
        self.cmd("batch", run, "R0")
        self.ledger(run)
        self.debate("stage", run, "V 核验", "完成")
        self.debate("stage", run, "分诊", "完成")
        return run

    def second_round(self, run, faults=None):
        (run / "disputes-r1.md").write_text("K1｜上限是 0｜E1｜无｜范围？\n")
        self.debate("freeze", run, 1)
        out = self.cmd("batch", run, "R1", faults=faults)
        self.debate("stage", run, "R1 核验", "完成", "--novelty", 0, "--contrib", 0)
        return out

    def deliver(self, run, whole="完整"):
        status = json.loads((run / "verify/verdict.json").read_text())["status_max"]
        self.debate("stage", run, "裁决", "完成")
        self.debate("reveal", run)
        heads = {"直接回答": "填 0。", "状态": status, "流程完整度": whole, "结论与理由": "略", "关键依据": "略", "重要分歧与少数意见": "无",
                 "改判条件": "略", "设计选择清单": "无", "自测方案": "略", "审计附录": "待生成"}
        (run / "final.md").write_text("".join(f"## {k}\n{v}\n" for k, v in heads.items()))
        self.debate("stage", run, "交付", "完成")
        self.debate("audit", run, "--write")
        return self.debate("check", run)

    def asked(self, task):
        """这个任务每次收到的提示词。"""
        return [c["prompt"] for c in self.log() if c["kind"] == task]

    def statuses(self, run):
        return {tid: t["attempts"][-1]["status"] for tid, t in self.data(run)["tasks"].items()}

    # ---------- 一整场 ----------

    def test_a_whole_debate_passes_the_engines_own_check(self):
        run = self.open()
        self.assertIn("最多 2 轮，预计调用 6–9 次", self.new_output)
        self.assertIn("裁判 hermes/xai-oauth/", self.new_output)  # 三家都在讨论，自动选了第四家
        out = self.cmd("batch", run, "R0")
        self.assertEqual(sorted((c["kind"], c["cli"]) for c in self.log()),  # 各席用自己的型号找来源
                         [("HELPER-B", "claude"), ("HELPER-C", "agy"), ("R0-A", "codex"), ("R0-B", "claude"), ("R0-C", "agy")])
        self.assertRegex(out, r"引用核对：共 6 条候选证据：解析 6，格式错误 0；✓ 3  ≈ 0  ✗ 0  ! 0  — 3")
        self.assertIn("MODE.md 3.3", out)
        self.assertRegex(out, r"R0-B 第 1 次：通过（.+）；取不到原文的网页：https://gone\.example\.com/x\n")
        self.ledger(run)
        for stage in ("V 核验", "分诊"):
            self.debate("stage", run, stage, "完成")
        self.assertIn("MODE.md 3.4", self.second_round(run))
        self.debate("judge-input", run, "--sources", "E1")
        self.assertIn("可推荐；交付上限 可推荐", self.cmd("batch", run, "JUDGE"))
        self.assertEqual(len(self.log()), 9)
        self.assertIn("FAIL 0 项，WARN 0 项", self.deliver(run))
        for seat, model in zip("BC", LINEUP[1:]):
            self.assertIn(f"席位 {seat}（{model}）：检索员资料包（{model}）", (run / "final.md").read_text())
        self.assertIn(f"已结束，报告：{run}/final.md", self.cmd("status"))

    def test_seats_see_only_what_they_are_meant_to(self):
        run = self.first_round()
        a, b, c, helper = (self.asked(t)[0] for t in ("R0-A", "R0-B", "R0-C", "HELPER-C"))
        for text in (a, b, c):
            self.assertIn("选甲还是乙", text)
            self.assertIn("上限设为 0 表示不限。", text)
            self.assertIn("以这里为准", text)
        self.assertNotIn("上限设为 0 表示不限。", helper)  # 找来源的只看问题包
        for text in (b, c):
            self.assertIn(f"<<<网页：{PAGE}>>>\n官方文档：不设上限时填 0。", text)
            self.assertIn("只有这些能逐字摘录", text)
            self.assertRegex(text, r"<<<网页：https://gone\.example\.com/x>>>\n（取不到原文：.+不能引用它。）")
        self.assertNotIn(PAGE, a)
        self.assertIn("可以联网搜索和打开网页", a)
        self.assertEqual({tuple(x["cwd_files"]) for x in self.log() if x["cli"] != "agy"}, {()})
        self.debate("judge-input", run, "--sources", "E1")
        self.cmd("batch", run, "JUDGE")
        judge, = self.asked("JUDGE")
        self.assertIsNone(re.search(r"gpt-test|claude-test|gemini|席位 [A-C]|[A-C]-E1", judge))
        self.assertIn("这个任务不做检索", judge)

    def test_later_rounds_do_not_see_each_others_raw_answers(self):
        run = self.first_round()
        self.second_round(run)
        given = re.findall(r"(?m)^<<<附件：(\S+)>>>$", self.asked("R1-A")[0])
        self.assertEqual(sorted(str(Path(p).relative_to(run)) for p in given), ["materials/M1.txt", "r0/A.md", "r1-input/disputes.md", "r1-input/ledger.md",
                                                                              "r1-input/positions.md", "r1-input/problem.md"])

    def test_web_page_material_is_read_and_quoted_as_code(self):
        self.manual = self.tmp / "页面.html"
        self.manual.write_text("<script>let limit = 0</script>\n<p>你好</p>\n")
        run = self.first_round(models=NATIVE, rounds=1)
        self.assertIn("✓ 2", (run / "verify/r0.md").read_text())  # 假席位摘录材料的第一行
        self.assertIn("<script>let limit = 0</script>", self.asked("R0-A")[0])
        self.debate("judge-input", run, "--sources", "E1")
        self.assertIn("<script>let limit = 0</script>", (run / "judge-input/sources/src-01.txt").read_text())

    def test_offline_debate_skips_the_search(self):
        self.first_round("--offline")
        self.assertIn("预计调用 4–7 次", self.new_output)
        self.assertEqual(sorted(c["kind"] for c in self.log()), ["R0-A", "R0-B", "R0-C"])
        args = {c["cli"]: c["argv"] for c in self.log()}
        self.assertIn('web_search="disabled"', args["codex"])
        self.assertEqual(args["claude"][args["claude"].index("--tools") + 1], "")
        for seat in "AC":
            self.assertIn("这个任务不做检索，只看附件", self.asked(f"R0-{seat}")[0])

    def test_offline_sources_stay_local_even_with_urls(self):
        run = self.open("--offline", models=LINEUP[1:])
        self.cmd("batch", run, "R0", faults={"R0-A": ["url"]})
        report = (run / "verify/r0.md").read_text()
        self.assertRegex(report, r"(?m)^.*B-E1.*✓|^.*✓.*B-E1")
        self.assertIn("不做外部检索", report)
        self.ledger(run)
        for stage in ("V 核验", "分诊"):
            self.debate("stage", run, stage, "完成")
        self.cmd("batch", run, "VERIFY-1", "--set", f"QUESTION=核对 {PAGE} 的上限")
        self.assertNotIn("<<<网页：", self.asked("VERIFY-1")[0])
        self.assertIn("不做外部检索", self.debate("judge-input", run, "--sources", "E1", code=2))
        pro.quotes._check_host.assert_not_called()

    def test_last_round_rewrites_only_its_own_draft(self):
        run = self.first_round("--offline", "--deliverable", "--fixed", rounds=2)
        self.second_round(run)
        prompt, = self.asked("R1-A")
        self.assertIn("正文甲", prompt)
        self.assertNotIn("r0/B-draft.md", prompt)

    def test_question_is_not_a_seat_statement(self):
        raw = "合同约定 A方交货，B方付款。货号 A-E1 的交期如何？"
        self.question.write_text(raw)
        run = self.first_round("--offline", rounds=1)
        self.debate("judge-input", run, "--sources", "E1")
        self.cmd("batch", run, "JUDGE")
        self.assertIn(raw, self.asked("JUDGE")[0])

    def test_review_requires_a_complete_label(self):
        for label in ("可交付", "修改后可交付", "不可交付"):
            self.assertEqual(pro.tasks.review_conclusion(f"## 结论\n**{label}**。\n"), label)
        self.assertIsNone(pro.tasks.review_conclusion("## 结论\n目前不满足可交付条件。"))

    def test_deliverable_goes_through_merge_and_review(self):
        run = self.first_round("--deliverable", "--type", "技术设计", "--review", "codex/gpt-review", rounds=3)
        self.assertIn("终稿复查 codex/gpt-review；最多 3 轮，预计调用 6–12 次", self.new_output)
        self.assertIn("正文甲", (run / "r0/A-draft.md").read_text())
        self.second_round(run)  # 提前裁决，各席只交了修订清单，要先整理终稿
        self.assertIn("先派 FINAL-A", self.debate("judge-input", run, "--sources", "E1", code=2))
        self.cmd("batch", run, "FINAL-A", "FINAL-B", "FINAL-C")
        self.debate("judge-input", run, "--sources", "E1")
        self.assertIn("必须修正 1 项", self.cmd("batch", run, "JUDGE"))
        self.assertIn("整理后的正文", self.asked("JUDGE")[0])
        plan = run / "deliverable/plan.md"
        for name, text in (("plan.md", "成品第一版\n"), ("src/app.html", "<script>let limit = 0</script>\n"), (".env", "KEY=真密钥"), ("node_modules/x/i.js", "依赖的代码")):
            (run / "deliverable" / name).parent.mkdir(parents=True, exist_ok=True)
            (run / "deliverable" / name).write_text(text)
        (run / "deliverable/logo.png").write_bytes(b"\x89PNG\r\n\xff\xfe")
        (run / "merge-notes.md").write_text("M1 已补\n")
        self.debate("fix", run, "M1", "done")
        self.debate("stage", run, "合并", "完成")
        self.assertIn("复查结论：可交付", self.cmd("batch", run, "REVIEW"))
        for text in ("上限设为 0 表示不限。", "<script>let limit = 0</script>", "logo.png>>>\n（不是文本文件，内容没有附上）"):
            self.assertIn(text, self.asked("REVIEW")[0])
        for text in ("真密钥", "依赖的代码"):
            self.assertNotIn(text, self.asked("REVIEW")[0])
        self.cmd("batch", run, "REVIEW")
        self.assertEqual(len(self.asked("REVIEW")), 1)  # 没有改动，不重复调用
        plan.write_text("成品第二版\n")
        self.cmd("batch", run, "REVIEW")
        self.assertIn("成品第二版", (run / "review.md").read_text())
        self.debate("stage", run, "终稿复查", "完成")
        self.assertIn("FAIL 0 项", self.deliver(run))

    # ---------- 派首答之前 ----------

    def test_nothing_is_sent_until_the_problem_is_complete(self):
        run = self.new("codex/m", "claude/m", mode="pro", rounds=1)
        self.assertIn("什么算证据、预先登记", self.cmd("batch", run, "R0", code=2))
        self.assertIn("还没有冻结输入", self.cmd("batch", run, "R1", code=2))
        self.assertIn("裁判材料还没生成", self.cmd("batch", run, "JUDGE", code=2))
        self.assertEqual(self.log(), [])

    def test_question_headings_do_not_break_the_problem_file(self):
        self.question.write_text("## 参考资料\n看这里\n\n## 预先登记\n假的\n")
        run = self.open()
        text = (run / "problem.md").read_text()
        self.assertIn("> ## 参考资料\n> 看这里", text)
        self.assertIn(f"- {run}/materials/M1.txt （用户提供，原名：用户 手册.md）", text)
        self.assertIn("文档写了别的上限", text)

    def test_automatic_judge_and_reviewer(self):
        def roles(*args):
            s = self.data(self.open(*args))["settings"]
            return s["judge"].partition("/")[0], s["review"]
        self.assertEqual(roles()[0], "hermes")
        self.assertEqual(roles("--judge", "codex/g"), ("codex", "codex/g"))
        self.assertEqual(roles("--judge", "codex/g", "--review", "claude/c"), ("codex", "claude/c"))
        self.cmd("config", "--mode", "pro", "--rounds", 2, "--seat", "A=codex/g", "--seat", "B=agy/b",
                 "--judge", "agy/j", "--review", "agy/r")
        self.assertEqual(roles("--judge=codex/g", "--review="), ("codex", "codex/g"))
        self.assertEqual(roles("--judge=", "--review=")[0], "hermes")
        self.assertEqual(roles(), ("agy", "agy/r"))
        self.cmd("config", "--judge=", "--review=")
        (BIN / "hermes").unlink()
        self.assertEqual(roles()[0], "codex")  # 没有第四家可用，就用第一位讨论者的型号

    # ---------- 席位出错 ----------

    def test_format_slips_are_forgiven_without_another_call(self):
        for fault in ("array", "pretty", "bold", "echo", "fence", "nested", "closed", "outline", "tight", "sources"):
            with self.subTest(fault=fault):
                self.calls.unlink(missing_ok=True)
                run = self.open(models=NATIVE)
                self.cmd("batch", run, "R0", faults={"R0-A": [fault], "R0-B": [fault]})
                self.assertEqual(len(self.log()), 2)
                self.assertEqual(len((run / "r0/A.evidence.jsonl").read_text().splitlines()), 2)
        run = self.first_round(models=NATIVE)
        self.second_round(run, {"R1-A": ["sources"]})  # 没有新证据，标记下面只有搜索工具要求附的清单
        self.assertEqual((len(self.asked("R1-A")), (run / "r1/A.evidence.jsonl").read_text()), (1, ""))

    def test_subheadings_at_the_wrong_level_do_not_cut_a_position_short(self):
        run = self.open(models=NATIVE)
        self.cmd("batch", run, "R0", faults={"R0-A": ["nested"]})
        self.ledger(run)
        self.debate("judge-input", run, "--sources", "E1")
        self.assertIn("### 核心理由\n这一段也要给裁判看。", (run / "judge-input/positions.md").read_text())
        self.cmd("batch", run, "JUDGE", faults={"JUDGE": ["nested"]})
        self.assertEqual(len(self.asked("JUDGE")), 1)

    def test_a_bad_reply_is_retried_once_with_the_reason(self):
        run = self.open()
        faults = {"R0-A": ["missing"], "R0-B": ["quota"], "R0-C": ["unmarked"], "HELPER-C": ["empty"]}
        self.cmd("batch", run, "R0", faults=faults)
        self.assertEqual({k: len(self.asked(k)) for k in faults}, dict.fromkeys(faults, 2))
        self.assertEqual(set(self.statuses(run).values()), {"accepted"})
        self.assertIn("缺少或空着：## 主张", self.asked("R0-A")[1])
        for seat in "AC":
            self.assertIn(f"选甲。依赖 {seat}-P1", self.asked(f"R0-{seat}")[1])  # 上次的稿也附上了

    def test_a_seat_that_keeps_failing_is_absent_until_asked_again(self):
        run = self.open()
        self.cmd("batch", run, "R0", faults={"R0-B": ["quota!"], "HELPER-C": ["quota!"]})
        self.assertEqual([len(self.asked(t)) for t in ("R0-B", "HELPER-C", "R0-C")], [2, 2, 1])
        stage = self.data(run)["stages"][-1]
        self.assertEqual((stage["name"], stage["status"], stage["note"]), ("R0 验收", "降级", "B 缺席：usage limit reached"))
        self.assertIn("MODEL", self.cmd("batch", run, "R0-B", "--set", "MODEL=codex/gpt-new", code=2))  # 讨论者的型号开场时就定了
        calls = len(self.log())
        self.cmd("batch", run, "R0-B")
        self.assertEqual(len(self.log()), calls + 1)
        self.assertEqual(self.data(run)["stages"][-1]["status"], "完成")

    def test_a_seat_the_user_will_not_wait_for_is_marked_absent(self):
        run = self.open(models=(*NATIVE, "agy/gemini-slow"), rounds=1)
        pro.engine(pro.tasks.cmd_task, run, "HELPER-C", {})  # 停在半路：C 还在找来源
        self.assertIn("C 缺席：没有等它\n引用核对", self.cmd("batch", run, "R0-A", "R0-B"))
        stage = self.data(run)["stages"][-1]
        self.assertEqual((len(self.log()), stage["name"], stage["note"]), (2, "R0 验收", "C 缺席：没有等它"))
        self.assertIn("R0-B：通过\n  R0-C：没有完成", self.cmd("status"))
        self.ledger(run, seats="AB")
        for name in ("V 核验", "分诊"):
            self.debate("stage", run, name, "完成")
        self.debate("judge-input", run, "--sources", "E1")
        self.cmd("batch", run, "JUDGE")
        self.assertIn("FAIL 0 项", self.deliver(run, "降级：C 缺席"))

    def test_nobody_answering_ends_the_batch_with_an_error(self):
        run = self.open(models=NATIVE)
        out = self.cmd("batch", run, "R0", code=1, faults={"R0-A": ["quota!"], "R0-B": ["badjson!"]})
        self.assertIn("没有一席完成", out)
        self.assertNotIn("R0 验收", [st["name"] for st in self.data(run)["stages"]])

    def test_failed_judge_can_be_replaced(self):
        run = self.first_round()
        self.debate("judge-input", run, "--sources", "E1")
        self.assertIn("换一个型号", self.cmd("batch", run, "JUDGE", code=1, faults={"JUDGE": ["quota!"]}))
        self.cmd("batch", run, "JUDGE", "--set", "MODEL=codex/gpt-other")
        self.assertEqual(([c["model"] for c in self.log() if c["kind"] == "JUDGE"][-1], len(self.asked("JUDGE"))), ("gpt-other", 3))
        self.assertEqual(json.loads((run / "verify/verdict.json").read_text())["judge_vendor"], "openai")
        self.deliver(run, "降级：裁判和被选方案同厂商")
        self.assertIn("裁决者：codex/gpt-other（厂商 openai）", (run / "final.md").read_text())

    # ---------- 核验与退回 ----------

    def test_judge_objection_is_verified_and_sent_back_once(self):
        run = self.first_round()
        self.debate("judge-input", run, "--sources", "E1")
        self.assertIn("需要退回一次", self.cmd("batch", run, "JUDGE", faults={"JUDGE": ["object"]}))
        out = self.cmd("batch", run, "VERIFY-1", "--set", "QUESTION=上限是多少？", "--set", f"MATERIALS={run}/materials/M1.txt")
        self.assertIn("✓ 1", out)
        self.assertEqual(self.log()[-1]["cli"], "codex")  # 要打开原文，优先用能打开网页的
        self.ledger(run, extra="- E9 (V1-E1) | 支持 K1 | 家族 F1 | 等级 A\n- E10 (主持补充) | 支持 K1 | 家族 F8 | 等级 A | 摘录 \"输出：0\"\n")
        own = run / "materials/复算.md"
        own.write_text("命令：python3 x.py\n输出：0\n")
        self.debate("judge-input", run, "--allow-root", run / "materials", "--sources", f"E1,E10={own}")  # scripted.md 第 3 节的写法
        self.assertIn("输出：0", (run / "judge-input/sources/src-02.txt").read_text())
        self.cmd("batch", run, "JUDGE")
        self.assertEqual(self.data(run)["returns_used"], 1)
        self.assertIn("FAIL 0 项", self.deliver(run))

    def test_a_failed_return_can_go_on_after_the_ledger_changes_again(self):
        run = self.first_round(models=NATIVE)
        faults, extra = {"JUDGE": ["object", "empty", "empty"]}, "- E9 (主持补充) | 支持 K1 | 家族 F1 | 等级 A\n"
        for more, code in (("", 0), (extra, 1), (extra + extra.replace("E9", "E10"), 0)):
            self.ledger(run, more)
            self.debate("judge-input", run, "--sources", "E1")
            self.cmd("batch", run, "JUDGE", code=code, faults=faults)
        self.assertEqual((self.statuses(run)["JUDGE"], self.data(run)["returns_used"]), ("accepted", 1))

    def test_the_ledger_can_change_again_after_the_only_return(self):
        run, extra = self.first_round("--deliverable", models=NATIVE, rounds=1), "- E9 (主持补充) | 支持 K1 | 家族 F1 | 等级 A\n"
        for more in ("", extra, extra + extra.replace("E9", "E10")):
            self.ledger(run, more)
            self.debate("judge-input", run, "--sources", "E1")
            self.cmd("batch", run, "JUDGE")
            self.debate("fix", run, "M1", "rejected", "--reason", "不需要")  # 不采纳必须修正项：可以退回一次
        self.assertEqual((len(self.asked("JUDGE")), self.data(run)["returns_used"]), (3, 1))
        self.debate("reveal", run)

    def test_a_second_verdict_or_review_can_be_stopped_and_resumed(self):
        run = self.first_round("--deliverable", models=NATIVE, rounds=1)
        (run / "deliverable").mkdir(exist_ok=True)

        def ledger(n):
            self.ledger(run, f"- E9 (主持补充) | 支持 K1 | 家族 F{n} | 等级 A\n")
            self.debate("judge-input", run, "--sources", "E1")

        def plan(n):
            (run / "deliverable/plan.md").write_text(f"成品第 {n} 版\n")
            (run / "merge-notes.md").write_text("M1 已补\n")
        for task, change in (("JUDGE", ledger), ("REVIEW", plan)):
            change(1)
            self.cmd("batch", run, task)
            change(2)
            pro.engine(pro.tasks.cmd_task, run, task, {}, redo=True, reason="改过")  # 停在半路：第二次还没有回答
            change(1)  # 又改了回去：第一次的结果仍然算数，不用再问
            self.cmd("batch", run, task)
            self.assertEqual(len(self.asked(task)), 1)
            change(2)
            pro.engine(pro.tasks.cmd_task, run, task, {}, redo=True, reason="改过")
            self.cmd("batch", run, task)
            self.assertEqual((len(self.asked(task)), self.statuses(run)[task]), (2, "accepted"))
        self.assertIn("成品第 2 版", (run / "review.md").read_text())

    def test_a_finished_verdict_is_not_passed_off_as_another_models(self):
        run = self.first_round(models=NATIVE, rounds=1)
        self.debate("judge-input", run, "--sources", "E1")
        self.cmd("batch", run, "JUDGE", "--set", "MODEL=codex/gpt-judge")
        self.assertIn("已由 codex/gpt-judge 完成", self.cmd("batch", run, "JUDGE", "--set", "MODEL=claude/c", code=2))
        self.cmd("batch", run, "JUDGE", "--set", "MODEL=codex/gpt-judge")
        self.assertEqual(len(self.asked("JUDGE")), 1)

    def test_pages_named_in_the_question_reach_a_verifier_that_cannot_open_them(self):
        run = self.first_round(models=LINEUP[1:])  # 没有一席拿得到网页原文
        self.cmd("batch", run, "VERIFY-1", "--set", f"QUESTION=看 {PAGE}，上限是多少？")
        self.assertIn(f"<<<网页：{PAGE}>>>\n官方文档：不设上限时填 0。", self.asked("VERIFY-1")[0])

    def test_a_finished_task_does_not_answer_a_different_request(self):
        run = self.first_round(models=NATIVE)
        ask = ("--set", "QUESTION=上限是多少？", "--set", f"MATERIALS={run}/materials/M1.txt")
        self.cmd("batch", run, "VERIFY-1", *ask)
        calls = len(self.log())
        self.cmd("batch", run, "VERIFY-1", *ask)  # 同一个问题：还是原来的结果，不重复调用
        self.assertIn("换一个编号", self.cmd("batch", run, "VERIFY-1", "--set", "QUESTION=下限是多少？", code=2))
        for task, item, why in (("R1", "DIRECTION=反证", "R1 用不上 DIRECTION"), ("JUDGE", "只写了值", "KEY=VALUE"),
                                ("VERIFY-2", "MATERIALS=/etc/passwd", "要写场次目录里的文件"), ("VERIFY-2", f"MATERIALS={run}/materials/M2.txt", "要写场次目录里的文件")):
            self.assertIn(why, self.cmd("batch", run, task, "--set", item, code=2))
        self.assertEqual(len(self.log()), calls)

    # ---------- 停止与入口 ----------

    def test_stop_then_the_same_batch_again_keeps_finished_answers(self):
        run = self.open(models=NATIVE)
        self.assertIn("同一条 batch 命令", self.stopped(("batch", run, "R0"), lambda: self.statuses(run).get("R0-A") == "accepted" and self.asked("R0-B"), {"R0-B": ["hang"]}))
        self.cmd("batch", run, "R0", "R0-A")
        self.assertEqual([len(self.asked(t)) for t in ("R0-A", "R0-B")], [1, 2])
        self.assertEqual(len(self.data(run)["tasks"]["R0-B"]["attempts"]), 1)

    def test_each_mode_has_its_own_command(self):
        self.assertIn("用 batch", self.cmd("run", self.open(), code=2))
        self.assertIn("只用于 Pro", self.cmd("batch", self.new(), "R0", code=2))

    def test_saved_judge_and_reviewer(self):
        two = ("--seat", "A=codex/g", "--seat", "B=claude/c")
        self.assertIn("自动，优先选没参加讨论的厂商", self.cmd("config", "--mode", "pro", "--rounds", 3, *two))
        self.assertIn("Pro，最多 3 轮\nA 建构者：codex/g\nB 证伪者：claude/c\nPro 的裁判：agy/m\nPro 的终稿复查：codex/r",
                      self.cmd("config", "--judge", "agy/m", "--review", "codex/r"))
        self.cmd("config", "--mode", "plus")
        saved = json.loads(self.cmd("config", "--review", "", "--json"))["saved"]
        self.assertEqual(saved, {"mode": "plus", "rounds": 3, "seats": {"A": "codex/g", "B": "claude/c"}, "roles": {"judge": "agy/m"}})
        self.assertIn("Pro 的裁判：自动，", self.cmd("config", "--judge", ""))
        self.cmd("config", "--judge", "agy/m")
        self.assertIn("错误", self.cmd("config", "--judge", "没有斜杠", code=2))
        self.assertIn("裁判 agy/m；最多 3 轮，预计调用 4–8 次", self.cmd("new", "--mode", "pro", "--question-file", self.question))
        shown = json.loads(self.cmd("config", "--json"))
        self.assertTrue(all(r["name"] and r["brief"] for r in shown["pro_roles"]))


class MaterialTest(Bench):
    def test_lite_and_plus_send_materials_but_only_name_them_in_the_report(self):
        (self.tmp / "会议 总结.md").write_text("第一条：预算 500 元。GPT 说过的话。\n")
        (self.tmp / "价格.csv").write_text("甲,1\n乙,2\n")
        self.question.write_text("选哪个？\n每位回答不超过600字\n")
        two = ("--seat", "A=codex/gpt-test", "--seat", "B=claude/claude-test")
        for mode in ("lite", "plus"):
            with self.subTest(mode=mode):
                self.calls.unlink(missing_ok=True)
                run = self.made(self.cmd("new", "--mode", mode, "--rounds", 2, *two, "--question-file", self.question,
                                         "--material", self.tmp / "会议 总结.md", "--material", self.tmp / "价格.csv"))
                self.cmd("run", run)
                asked = [c["prompt"] for c in self.log() if c["kind"] != "stance"]
                self.assertEqual(len(asked), 4)
                for text in asked:
                    self.assertIn("附带材料：M1 会议 总结.md；M2 价格.csv", text)
                    self.assertIn("【材料 M1】\n第一条：预算 500 元。GPT 说过的话。\n【材料 M1 完】", text)
                    self.assertIn("【材料 M2】\n甲,1\n乙,2\n【材料 M2 完】", text)
                if mode == "lite":
                    self.assertEqual(self.data(run)["constraints"][0]["limit"], 600)  # 材料名和正文不影响篇幅要求
                else:
                    self.finish(run)
                final = (run / "final.md").read_text()
                self.assertIn("附带材料：M1 会议 总结.md；M2 价格.csv", final)
                self.assertNotIn("预算 500 元", final)

    def test_unusable_materials_are_refused_before_creating_anything(self):
        for name, content, why in (("图.pdf", b"%PDF-1.7\n\xe2\xe3\xcf\xd3", "不是 UTF-8 文本"), ("空.md", b" \n", "是空的"),
                                   ("长.txt", "字".encode() * 100_001, "最多 100000 字")):
            (self.tmp / name).write_bytes(content)
            self.assertIn(why, self.cmd("new", "--mode", "plus", "--rounds", 1, "--seat", "A=codex/m", "--seat", "B=claude/m", "--question-file", self.question,
                                        "--material", self.tmp / name, code=2))
        self.assertFalse((WS / "plus/runs").exists())


class ReplyTest(unittest.TestCase):
    """回复拆成文件：只修形式，认不出的留给验收去说。"""

    def test_evidence_lines(self):
        a, b = {"id": "A-E1", "quote": "x\ny"}, {"type": "假设", "id": "A-E2"}
        rows = [json.dumps(x, ensure_ascii=False) for x in (a, b)]
        want, api = "\n".join(rows) + "\n", '接口返回 {"id": 42, "owner": {"id": "x"}}，见 https://a.example.com'
        sources = "\n\nSources:\n- [文档](https://a.example.com)"
        for first in (True, False):
            for text in ("\n".join(rows), json.dumps([a, b], indent=2), "```jsonl\n" + "\n\n".join(rows) + "\n```", "证据如下：\n" + ",\n".join(rows) + "\nEND-OF-ANSWER x A R0",
                         want + sources, f"### A-E1\n{rows[0]}\n### A-E2\n{rows[1]}", want + "A-E1、A-E2 同源。"):  # 证据都收进来了，剩下的只是附注
                self.assertEqual(pro.evidence(text, "A", api, first), want, text)
                for under in ("", "证据见正文。", "A-E1、A-E2 见正文。" + sources):  # 标记下面没有，就到整篇里找；正文里别的 JSON 不算
                    self.assertEqual(pro.evidence(under, "A", f"{api}\n{text}", first), want, text)
            for text in ("", "无", "没有新证据，沿用 A-E1、A-E2。"):
                self.assertEqual(pro.evidence(text, "A", api, first), "")
            for text in ('{"id": "A-E3", "quote": "没有转义的"引号""}', '{"id": "B-E1"}', "| 编号 | 标题 |\n| A-E3 | 说明 |", "1. A-E3｜常识", "### 证据 A-E3\n常识"):
                self.assertEqual(pro.evidence(text, "A", api, first), text)  # 写了证据、格式不对：留给验收退回，不能当成没有
                self.assertEqual(pro.evidence(f"{rows[0]}\n{text}", "A", api, first).split("\n", 1), [rows[0], f"\n{text}"])  # 只有一部分写对，也不能只收那部分
            for text in (sources, "官方文档 https://a.example.com 写了上限"):  # 只有链接：首答要有证据，后面几轮当作没有新证据
                self.assertEqual(pro.evidence(text, "A", api, first), text if first else "")

    def test_files_in_a_reply(self):
        run, end = Path(tempfile.mkdtemp(dir=TMP)), "END-OF-ANSWER x A R1"
        outputs = [{"rel": "r1/A.md", "sections": [], "end": end}, {"rel": "r1/A.evidence.jsonl", "sections": [], "end": None, "evidence_prefix": "A"}]
        attempt = {"task_file": "task.md", "outputs": outputs, "files": {o["rel"]: o["rel"] for o in outputs}}
        (run / "task.md").write_text("任务")
        row, whole = '{\n "id": "A-E3"\n}\n', f"正文\n\n{end}\n"

        def saved(reply):
            for o in outputs:
                (run / o["rel"]).unlink(missing_ok=True)
            pro.save(run, attempt, reply)
            return [(run / o["rel"]).read_text() if (run / o["rel"]).exists() else None for o in outputs]

        for reply in (f"<<<FILE 1>>>\n正文\n<<<FILE 2>>>\n{row}", f"<<<FILE 2>>>\n{row}<<<FILE 1>>>\n正文", f"**<<<File_1>>>** A.md\n正文\n<<<END FILE 1>>>\n> <<<FILE 2>>>{row}<<<END>>>",
                      f"<<<FILE 1>>> 正文\n<<<FILE 2>>> 证据\n如下\n\n<<<FILE 1>>>\n正文\n<<<FILE 2>>>\n{row}", f"<<<FILE 1：A.md>>>\n正文\n<<<FILE 2：证据文件>>>\n{row}"):
            self.assertEqual(saved(reply), [whole, '{"id": "A-E3"}\n'], reply)
        self.assertEqual(saved(f"<<<FILE 1>>>\n正文\n{row}")[1], '{"id": "A-E3"}\n')  # 漏了标记，证据接在正文后面
        self.assertEqual(saved("<<<FILE 1>>>\n正文\n"), [whole, None])  # 后面几轮没写，就是没有新证据
        api = '正文\n{"id": 42}\n还是正文'
        self.assertEqual(saved(f"<<<FILE 1>>>\n{api}\n"), [f"{api}\n\n{end}\n", None])  # 正文里的接口示例不是证据
        self.assertEqual(saved("没有写标记"), ["没有写标记", None])  # 没有结束标记，验收不会通过
        for o, name in zip(outputs, ("A.md", "A.evidence.jsonl")):
            o["rel"] = f"r0/{name}"
            attempt["files"][o["rel"]] = o["rel"]
        self.assertIn("没有 <<<FILE 2>>>", saved("<<<FILE 1>>>\n正文\n")[1])  # 首答一定要交证据文件

    def test_document(self):
        end, titles = "END-OF-ANSWER r A R0", ["当前完整立场", "主张"]
        want = f"## 当前完整立场\n选甲\n## 主张\nA-P1\n\n{end}\n"
        for text in ("## 当前完整立场\n选甲\n## 主张\nA-P1", f"```markdown\n## 当前完整立场\n选甲\n## 主张\nA-P1\n{end}\n```",
                     f"### 当前完整立场\n选甲\n**主张**：\nA-P1\n`{end}`"):
            self.assertEqual(pro.document(text, titles, end, ""), want, text)
        self.assertEqual(pro.document(f"草稿\n{end}\n\nSources:\n- 文档", [], end, ""), f"草稿\n\nSources:\n- 文档\n\n{end}\n")  # 结束标记带着席位字母，不能留在中间
        kept = textwrap.dedent("""\
            ## 1. 当前完整立场（结论）
            选甲
            ### 主张
            小标题不动
            ## 主张
            A-P1""")
        self.assertEqual(pro.document(kept, titles, end, ""), f"{kept}\n\n{end}\n")
        slip = "## 当前完整立场\n## 理由\n选甲\n```\n## 代码里的不动\n```\n## 主张\n## A-P1：上限\n是 0\n## 附加贡献\n无"
        task = "## 理由\n判定表里的标题不算\n写成：\n## 当前完整立场\n## 主张\n## 附加贡献\n"
        self.assertEqual(pro.document(slip, titles, end, task),
                         "## 当前完整立场\n### 理由\n选甲\n```\n## 代码里的不动\n```\n## 主张\n### A-P1：上限\n是 0\n## 附加贡献\n无\n\n" + end + "\n")
        self.assertEqual(pro.document("# 草稿\n## 随便什么标题", [], end, task), f"# 草稿\n## 随便什么标题\n\n{end}\n")  # 成品草稿不动
        self.assertEqual(pro.document('## 主张\n{"text": "甲\u2028乙"}', ["主张"], end, ""), f'## 主张\n{{"text": "甲 乙"}}\n\n{end}\n')  # 特殊换行符不能断开 JSON

    def test_pages_share_the_space_and_links_are_cut_correctly(self):
        a, b = "https://a.example.com/x", "https://b.example.com"
        pack = f"1｜文档｜{a}_(y)｜说明\n[甲]({a})和[乙]({b})。{a}，见 {b}/?q=1.\n'{b}/Amdahl's_law'；《{b}/?id[]=1》\n"
        with mock.patch.object(pro.quotes, "fetch_url", lambda url, cache: mock.Mock(text="字" * (70_000 if url in (a, b) else 5_000))):
            got = pro.pages(Path("/x/run"), pack)
        self.assertEqual([re.match("<<<网页：(.+)>>>", page)[1] for page in got], [f"{a}_(y)", a, b, f"{b}/?q=1", f"{b}/Amdahl's_law", f"{b}/?id[]=1"])
        self.assertEqual([page.count("字") for page in got if "只附前" not in page], [5_000] * 4)
        self.assertEqual(sum("字" * 50_000 + "\n（原文共 70000 字，这里只附前 50000 字）" in page for page in got), 2)  # 短的用不完，留给长的


if __name__ == "__main__":
    unittest.main()
