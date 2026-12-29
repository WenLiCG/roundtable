"""v10.8：由脚本代派席位的宿主（例如 Hermes）用到的几处。在 scripts/ 运行 python3 -I -m unittest discover -s tests。"""
import contextlib
import copy
import io
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import debate  # noqa: E402
from mad import check, common, coverage, judge, quotes, tasks  # noqa: E402

SETTINGS = {
    "language": "zh-CN", "lead_model": "openai/lead",
    "discussion": {"seats": {"A": "openai/a", "B": "anthropic/b"}, "judge": "anthropic/j", "review_model": None, "max_debate_rounds": 2,
                   "max_judge_returns": 1, "retrieval_limits": {}, "time_limits": {"hang_guard_seconds": 1800},
                   "search": {"native": {"openai/a": True}, "helper_model": "anthropic/h"}}}
LINEUP = ["A=codex/gpt-x", "B=claude/claude-x", "C=agy/gemini-x"]


class ScriptedHostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mad-host-")
        self._saved = (common.settings, common.HOST_DIR)
        common.settings = lambda: copy.deepcopy(SETTINGS)
        common.HOST_DIR = os.path.join(self.tmp, ".host")
        self.run_dir = os.path.join(self.tmp, "debates", "20261228-0900-host")

    def tearDown(self):
        common.settings, common.HOST_DIR = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def init(self, *extra):
        args = ["init", self.run_dir, "--type", "决策", "--deliverable", "否", "--seats", "A,B,C"]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(debate.main(args + [x for m in LINEUP for x in ("--model", m)] + list(extra)), 0)
        return common.load_run(self.run_dir)["settings"], common.read(os.path.join(self.run_dir, "log.md"))

    def test_init_takes_search_ability_and_host_for_this_run_only(self):
        s, log = self.init("--native", "A,B", "--helper", "agy/gemini-x", "--host", "Hermes")
        self.assertEqual(s["native_search"], {"codex/gpt-x": True, "claude/claude-x": True, "agy/gemini-x": False})
        self.assertEqual((s["helper"], s["host"]), ("agy/gemini-x", "Hermes"))
        self.assertIn("- 主持：Hermes（", log)
        self.assertIn("C 不能自行检索，需要检索员资料包（agy/gemini-x）", log)
        _, log = self.init("--native", "A", "--helper", "agy/gemini-x", "--host", "Hermes", "--force")
        self.assertIn("B 不能自行检索，需要检索员资料包（claude/claude-x）", log)  # 由脚本派发时，各席用自己的型号找来源

    def test_init_without_them_keeps_the_team_settings(self):
        s, log = self.init()
        self.assertEqual((s["helper"], s["host"]), ("anthropic/h", "openai/lead"))
        self.assertEqual(set(s["native_search"].values()), {False})
        self.assertIn("C 不能自行检索，需要检索员资料包（anthropic/h）", log)

    def test_nobody_can_search_is_not_the_same_as_unspecified(self):
        SETTINGS["discussion"]["search"]["native"]["codex/gpt-x"] = True
        self.addCleanup(SETTINGS["discussion"]["search"]["native"].pop, "codex/gpt-x")
        self.assertTrue(self.init()[0]["native_search"]["codex/gpt-x"])
        self.assertFalse(self.init("--native", "", "--force")[0]["native_search"]["codex/gpt-x"])

    def test_native_seat_must_be_in_the_lineup(self):
        args = ["init", self.run_dir, "--type", "决策", "--deliverable", "否", "--native", "A,F"]
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(debate.main(args), 2)
        self.assertIn("不参加的席位：F", said.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "run.json")))

    def test_vendor_sees_through_the_command_line_prefix(self):
        for model, vendor in (("codex/gpt-6", "openai"), ("claude/claude-x", "anthropic"), ("agy/gemini-4", "google"),
                              ("agy/claude-opus-x", "anthropic"), ("hermes/xai-oauth/grok-4.6", "xai"), ("xai/grok-4", "xai"),
                              ("hermes/nous/hermes-5", "nous"), ("hermes/zai/glm-6", "zai"), ("hermes/openrouter/qwen/qwen-4", "qwen")):
            self.assertEqual(common.vendor(model), vendor, model)

    def scan(self, problem, positions):
        self.init("--force")
        source = os.path.join(self.run_dir, "problem.md")
        common.write_atomic(source, common.replace_section(common.read(source), "参考资料", problem))
        jdir = os.path.join(self.run_dir, "judge-input")
        shutil.rmtree(jdir, ignore_errors=True)
        common.write_atomic(os.path.join(jdir, "problem.md"), common.read(source))
        common.write_atomic(os.path.join(jdir, "ledger.md"), "## 证据台账\n\n## 主张台账\n")
        common.write_atomic(os.path.join(jdir, "positions.md"), positions)
        found = judge.scan_judge_input(self.run_dir, common.load_run(self.run_dir), False)
        return [text for level, text in found if level == "WARN" and "身份或内部路径" in text]

    def test_listed_material_is_not_an_internal_path(self):
        folder = os.path.join(self.run_dir, "materials")
        os.makedirs(folder)
        path = os.path.join(folder, "M1.txt")
        common.write_atomic(path, "手册\n")
        # 测试目录不一定在 /home 下，直接用一条真实存在的 /home 路径来比
        real, fake = path, "/home/someone/materials/M1.txt"
        exists = os.path.exists
        os.path.exists = lambda p: p == fake or exists(p)
        self.addCleanup(setattr, os.path, "exists", exists)
        self.assertEqual(self.scan(f"- {fake} （用户提供）\n- {real}", f"## 方案甲\n依据 {fake} 第 3 行。\n"), [])
        leaked = self.scan(f"- {fake} （用户提供）", "## 方案甲\n见 /home/someone/.claude/notes.md。\n")
        self.assertEqual(len(leaked), 1)
        self.assertIn("/home/someone/.claude/notes.md", leaked[0])

    def test_gemini_and_grok_signatures_are_noticed(self):
        for line in ("我是 Gemini，我的结论如下。", "—— Grok 4", "本节由 Grok 撰写"):
            self.assertTrue(self.scan("无", f"## 方案甲\n{line}\n"), line)
        self.assertFalse(self.scan("无", "## 方案甲\n照片放在 Google 相册，或者自建 NAS。\n"))

    def test_quotes_copied_with_markdown_marks_are_still_found(self):
        """网页工具多半返回 Markdown。多了反引号、表格竖线，要能核对、能截到原文附近，也要算有材料。"""
        page = quotes.Page("开头。" * 4200 + "\nThis module provides a class, SharedMemory , for shared memory.\nPillow 13 Yes Yes Yes\n" + "结尾。" * 4200)
        load = quotes.load_source
        quotes.load_source = lambda *args: (page, "")
        self.addCleanup(setattr, quotes, "load_source", load)
        folder = os.path.join(self.run_dir, "judge-input", "sources")
        ledger = "## 证据台账\n- E1 (A-E1) | 支持 K1 | 家族 F1 | 等级 A\n\n## 主张台账\n- K1 (A-P1) | 甲 | 事实 | 关键度 高 | 支持 E1 | 反对 无\n"
        for quote, found in (("This module provides a class, `SharedMemory`, for shared memory.", True), ("Pillow 13  |  Yes  |  Yes  |  Yes", True),
                             ("this module provides a class, sharedmemory, for shared memory.", True), ("Pillow 14 | Yes | Yes | Yes", False)):
            with self.subTest(quote=quote):
                self.assertEqual(quotes.match_quote(quote, page)[0] == "≈", found)
                text, how = judge._source_snapshot(self.run_dir, "x", "https://example.com", quote, [], [])
                self.assertEqual("Pillow 13 Yes" in text, found, how)
                common.write_atomic(os.path.join(folder, "src-01.txt"), f"来源快照 · 对应台账 E1\n定位摘录：{quote}\n\n{text}")
                self.assertEqual(coverage.coverage(self.run_dir, ledger)["K1"]["complete"], found)

    def test_absent_material_pack_is_described_for_search_only_seats(self):
        self.init("--native", "A,B")
        self.assertIn("席位 C 不能自行检索，也没有检索员资料包", check.run_check(self.run_dir)[1])


if __name__ == "__main__":
    unittest.main()
