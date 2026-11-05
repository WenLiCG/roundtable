"""v10.5：话题下拉框选择的裁判与终稿复查冻结进 run.json；在 scripts/ 运行 python3 -I -m unittest discover -s tests。"""
import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from mad import common, tasks  # noqa: E402

SETTINGS = {
    "language": "zh-CN", "lead_model": "openai/gpt-6.1-sol",
    "discussion": {
        "seats": {"A": "anthropic/claude-sonnet-5-5", "B": "openai/gpt-6.1-sol", "C": "deepseek/deepseek-flash"},
        "judge": "anthropic/claude-opus-5-5", "review_model": "deepseek/deepseek-v4-pro",
        "max_debate_rounds": 2, "max_judge_returns": 1,
        "retrieval_limits": {"A": {"R0": 15, "debate": 8}, "B": {"R0": 15, "debate": 8},
                             "C": {"R0": 10, "debate": 6}, "helper": {"R0": 12, "debate": 6}},
        "time_limits": {"run_deadline_minutes": None, "hang_guard_seconds": 1800},
        "search": {"native": {"anthropic/claude-sonnet-5-5": True}, "helper_model": "anthropic/claude-sonnet-5-5"},
    },
}
KEY = "agent:roundtable:dashboard:11111111-2222-4333-8444-555555555555"


class TopicRolesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mad-roles-")
        self._saved = (common.settings, common.WORKSPACE, common.HOST_DIR)
        common.settings = lambda: copy.deepcopy(SETTINGS)
        common.WORKSPACE = self.tmp
        common.HOST_DIR = os.path.join(self.tmp, ".host")

    def tearDown(self):
        common.settings, common.WORKSPACE, common.HOST_DIR = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def select(self, **roles):
        value = {"schema": 2, "session_key": KEY, "agent_id": "roundtable", "mode": "pro", "revision": 1,
                 "seats": {"A": "anthropic/claude-sonnet-5-5", "C": "deepseek/deepseek-flash"}, "rounds": 2, "roles": roles}
        path = os.path.join(self.tmp, ".roundtable", hashlib.sha256(KEY.encode()).hexdigest() + ".json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(value, f)

    def init(self, name, **kw):
        run = os.path.join(self.tmp, "debates", name)
        tasks.cmd_init(run, "决策", False, session_key=KEY, **kw)
        return common.load_run(run)["settings"], common.read(os.path.join(run, "log.md"))

    def test_topic_roles_are_frozen_into_run(self):
        self.select(judge="openai/gpt-6.1-sol", review="anthropic/claude-opus-5-5")
        s, log = self.init("20261029-1500-roles")
        self.assertEqual((s["judge"], s["review"]), ("openai/gpt-6.1-sol", "anthropic/claude-opus-5-5"))
        self.assertEqual(s["seats"], {"A": "anthropic/claude-sonnet-5-5", "C": "deepseek/deepseek-flash"})
        self.assertEqual((s["discussion_rounds"], s["max_debate_rounds"]), (2, 1))
        self.assertIn("裁判（一位）：openai/gpt-6.1-sol；终稿复查：anthropic/claude-opus-5-5", log)
        self.assertIn("独立性·裁判：openai，与各席都不同厂商", log)

    def test_unset_role_uses_default_and_text_override_wins(self):
        self.select(judge="openai/gpt-6.1-sol")
        s, _ = self.init("20261029-1501-partial")
        self.assertEqual((s["judge"], s["review"]), ("openai/gpt-6.1-sol", "deepseek/deepseek-v4-pro"))
        s, _ = self.init("20261029-1502-text", judge="deepseek/deepseek-v4-pro", review="anthropic/claude-opus-5-5")
        self.assertEqual((s["judge"], s["review"]), ("deepseek/deepseek-v4-pro", "anthropic/claude-opus-5-5"))

    def test_without_topic_selection_team_roles_are_kept(self):
        s, _ = self.init("20261029-1503-default")
        self.assertEqual((s["judge"], s["review"]), ("anthropic/claude-opus-5-5", "deepseek/deepseek-v4-pro"))
        self.assertEqual(s["round_policy"], "adaptive")

    def test_invalid_role_is_rejected_before_run_is_written(self):
        self.select(judge="not-a-model")
        with self.assertRaises(common.UsageError):
            self.init("20261029-1504-bad")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "debates", "20261029-1504-bad", "run.json")))


if __name__ == "__main__":
    unittest.main()
