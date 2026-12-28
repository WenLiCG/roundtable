"""v10.6：Pro 支持 2–6 个讨论席（A–F）。在 scripts/ 运行 python3 -I -m unittest discover -s tests。"""
import copy
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from mad import common, judge, tasks  # noqa: E402

SETTINGS = {
    "language": "zh-CN", "lead_model": "openai/gpt-6.1-sol",
    "discussion": {
        "seats": {"A": "anthropic/claude-sonnet-5-5", "B": "openai/gpt-6.1-sol", "C": "deepseek/deepseek-flash"},
        "judge": "anthropic/claude-opus-5-5", "review_model": "deepseek/deepseek-v4-pro",
        "max_debate_rounds": 2, "max_judge_returns": 1,
        "retrieval_limits": copy.deepcopy(common.DEFAULT_SETTINGS["discussion"]["retrieval_limits"]),
        "time_limits": {"run_deadline_minutes": None, "hang_guard_seconds": 1800},
        "search": {"native": {"anthropic/claude-sonnet-5-5": True}, "helper_model": "anthropic/claude-sonnet-5-5"},
    },
}


class SixSeatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mad-six-")
        self._saved = (common.settings, common.WORKSPACE, common.HOST_DIR)
        common.settings = lambda: copy.deepcopy(SETTINGS)
        common.WORKSPACE = self.tmp
        common.HOST_DIR = os.path.join(self.tmp, ".host")

    def tearDown(self):
        common.settings, common.WORKSPACE, common.HOST_DIR = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_init_with_six_seats(self):
        run = os.path.join(self.tmp, "debates", "20261029-1830-six")
        tasks.cmd_init(run, "决策", False, seats=list("ABCDEF"),
                       models=["D=xai/grok-d", "E=google/gemini-e", "F=mistral/large-f"])
        s = common.load_run(run)["settings"]
        self.assertEqual(list(s["seats"]), list("ABCDEF"))
        self.assertEqual(s["seats"]["F"], "mistral/large-f")
        log = common.read(os.path.join(run, "log.md"))
        self.assertIn("F", log)

    def test_six_seat_tasks_match_their_templates_and_log(self):
        run = os.path.join(self.tmp, "debates", "six-roles")
        tasks.cmd_init(run, "决策", False, models=["D=p/d", "E=p/e", "F=p/f"])
        path = os.path.join(run, "problem.md")
        common.write_atomic(path, common.replace_section(common.read(path), "原始问题", "怎么选？"))
        log = common.read(os.path.join(run, "log.md"))
        roles = ("建构者", "证伪者", "替代与量化", "落地者", "风险审查者", "用户代言者")
        for seat, role in zip("ABCDEF", roles):
            with self.subTest(seat=seat):
                tasks.cmd_task(run, f"R0-{seat}", {})
                text = common.read(os.path.join(run, "tasks", f"R0-{seat}.a1.md"))
                self.assertIn(f"【席位 {seat} · {role}】", text)
                self.assertIn(f"你的角色：席位 {seat}（{role}）", text)
                self.assertIn(f"{seat} {role}", log)
                if seat != "C":
                    self.assertNotIn("替代与量化", text)
        template = common.read(os.path.join(common.TEMPLATE_DIR, "judge.md"))
        self.assertNotIn("甲/乙/丙", template)

    def test_defaults_and_templates_cover_d_to_f(self):
        limits = common.DEFAULT_SETTINGS["discussion"]["retrieval_limits"]
        self.assertEqual({k: limits[k] for k in "DEF"}, {k: {"R0": 10, "debate": 6} for k in "DEF"})
        self.assertEqual(len(common.OPTION_NAMES), 6)
        for seat, role in (("D", "落地者"), ("E", "风险审查者"), ("F", "用户代言者")):
            path = os.path.join(common.TEMPLATE_DIR, f"seat-{seat}.md")
            self.assertTrue(common.read(path, "").startswith(f"【席位 {seat} · {role}】"))
            self.assertTrue(tasks._seat_template_line(seat, "职责："))
            self.assertTrue(tasks._seat_template_line(seat, "检索侧重："))

    def test_anonymity_patterns_cover_new_seats(self):
        self.assertTrue(any(r.search("戊=E") for r in judge.MAPPING_RES))
        self.assertTrue(any(r.search("方案己（F）") for r in judge.MAPPING_RES))
        self.assertTrue(judge.ALLOWED_JUDGE_FILES.match("draft-己.md"))
        self.assertFalse(judge.ALLOWED_JUDGE_FILES.match("draft-庚.md"))
        for word in ("落地者", "风险审查者", "用户代言者", "建构者"):
            self.assertTrue(judge.ROLE_RE.search(word), word)
        self.assertFalse(judge.ROLE_RE.search("落地方案和风险清单"))


if __name__ == "__main__":
    unittest.main()
