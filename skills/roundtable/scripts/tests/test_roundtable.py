"""统一入口 roundtable.py：分流、场次汇总、更新。在 skills/roundtable/scripts 运行 python3 -I -m unittest discover -s tests"""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import roundtable  # noqa: E402

KEY = "agent:roundtable:dashboard:0f6a3c1e-1111-4222-8333-444455556666"
SEATS = {"A": "anthropic/claude-sonnet-5-5", "B": "openai/gpt-6.1-sol", "C": "deepseek/deepseek-flash"}
ENTRY = "skills/roundtable/scripts/roundtable.py"


class Workspace(unittest.TestCase):
    """临时工作区；在本进程里运行 roundtable.py。"""

    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.ws = Path(box.name)

    def cmd(self, *args, code=0):
        out = io.StringIO()
        with mock.patch.object(roundtable, "WORKSPACE", self.ws), contextlib.redirect_stdout(out):
            got = roundtable.main([str(a) for a in args])
        self.assertEqual(got, code, out.getvalue())
        return out.getvalue()


class RouteTest(Workspace):
    def setUp(self):
        super().setUp()
        for mode in ("lite", "plus"):
            self.write(f"{mode}/settings.json", {"seats": SEATS, "rounds": 3})
        self.write("pro/team-settings.json", {"discussion": {
            "seats": SEATS, "max_debate_rounds": 2, "judge": "anthropic/claude-opus-5-5", "review_model": "deepseek/deepseek-v4-pro"}})
        self.write("settings.json", {"default_mode": "plus"})

    def write(self, name, data):
        path = self.ws / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path.parent

    def route(self, *extra, code=0, key=KEY):
        return json.loads(self.cmd("route", "--session-key", key, *extra, code=code))

    def select(self, **value):
        self.write(f".roundtable/{hashlib.sha256(KEY.encode()).hexdigest()}.json",
                   {"schema": 2, "session_key": KEY, "agent_id": "roundtable", "revision": 1, "mode": "plus", "seats": SEATS, "rounds": 3, **value})

    def run_json(self, rel, **data):
        return self.write(f"{rel}/run.json", {"session_key": KEY, **data})

    def test_default_mode_without_topic_settings(self):
        out = self.route()
        self.assertEqual((out["mode"], out["mode_source"], out["rounds"]), ("plus", "default", 3))
        self.assertEqual(out["read"], "skills/roundtable/engines/plus/MODE.md")
        self.assertNotIn("command", out)
        self.assertIsNone(out["latest_run"])

    def test_local_settings_override_the_tracked_defaults(self):
        two = {"A": "x/one", "B": "y/two"}
        self.write("settings.local.json", {"default_mode": "pro"})
        self.write("plus/settings.local.json", {"seats": two})
        self.write("pro/team-settings.local.json", {"discussion": {"seats": two, "judge": "z/judge"}})
        out = self.route()
        self.assertEqual((out["mode"], out["seats"], out["rounds"]), ("pro", two, 3))
        self.assertEqual(out["roles"], {"judge": "z/judge", "review": "deepseek/deepseek-v4-pro"})
        out = self.route("--mode", "plus")
        self.assertEqual((out["seats"], out["rounds"]), (two, 3))
        self.assertEqual(self.route("--mode", "lite")["seats"], SEATS)

    def test_topic_lite_with_four_seats_gives_start_command(self):
        four = {**SEATS, "D": "google/gemini-x"}
        self.select(mode="lite", seats=four, rounds=1)
        out = self.route()
        self.assertEqual((out["mode"], out["mode_source"], out["rounds"]), ("lite", "topic", 1))
        self.assertEqual(out["seats"], four)
        self.assertEqual(out["command"], f"python3 -I skills/roundtable/engines/lite/scripts/rtl.py start --session-key {KEY}")

    def test_text_override_and_pro_roles(self):
        self.select(mode="lite", roles={"judge": "openai/gpt-6.1-sol"})
        out = self.route("--mode", "pro")
        self.assertEqual((out["mode"], out["mode_source"]), ("pro", "text"))
        self.assertEqual(out["roles"], {"judge": "openai/gpt-6.1-sol", "review": "deepseek/deepseek-v4-pro"})
        self.assertEqual(out["read"], "skills/roundtable/engines/pro/MODE.md")

    def test_terminal_and_exited_runs_are_not_unfinished(self):
        self.run_json("plus/runs/20261029-1000-stop", status="cancelled")
        self.run_json("pro/debates/20261029-1031-fail", status="failed")
        self.run_json("pro/debates/20261029-1032-end", finished_at="done")
        run = self.run_json("lite/runs/20261029-1100-exit", status="running")
        out = self.route()
        self.assertTrue(out["latest_run"]["finished"])
        self.assertEqual(out["unfinished_runs"], [])
        with mock.patch.object(roundtable.runner.seats, "exit_on_signal"), roundtable.runner.running(run):
            self.assertFalse(self.route()["latest_run"]["finished"])

    def test_latest_and_unfinished_runs_across_modes(self):
        self.run_json("plus/runs/20261029-1000-old", created="x")
        self.run_json("lite/runs/20261029-1100-new", status="done")
        (self.run_json("pro/debates/20261029-0900-pro") / "final.md").write_text("done")
        self.run_json("plus/runs/20261029-1200-other", session_key="agent:roundtable:other")
        out = self.route()
        self.assertEqual(out["latest_run"], {"mode": "lite", "path": "lite/runs/20261029-1100-new", "finished": True})
        self.assertEqual(out["unfinished_runs"], [{"mode": "plus", "path": "plus/runs/20261029-1000-old", "finished": False}])
        self.assertIn("plus/runs/20261029-1200-other", self.cmd("status"))
        self.assertIn("还有未结束的场次", self.cmd("release", code=2))

    def test_route_rejects_invalid_session_before_building_command(self):
        for suffix in (";echo", " space", "$(id)", "`id`", "/", "\n", "x" * 512, ""):
            with self.subTest(suffix=suffix):
                out = self.route("--mode", "lite", key="agent:roundtable:" + suffix, code=2)
                self.assertIn("error", out)
                self.assertNotIn("command", out)

    def test_bad_key_or_corrupt_topic_is_an_error(self):
        self.assertIn("error", self.route(key="agent:roundtable-plus:main", code=2))
        self.select(mode="turbo")
        self.assertIn("error", self.route(code=2))


class UpdateTest(Workspace):
    """用两个小仓库代替真实仓库：origin 是远端，ws 是本机的克隆。"""

    def setUp(self):
        super().setUp()
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.origin = Path(box.name)
        self.git("init", "-q", "-b", "main", at=self.origin)
        self.push("v1")
        self.git("clone", "-q", self.origin, self.ws, at=self.origin)

    def git(self, *args, at=None):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        return subprocess.run(["git", "-C", str(at or self.ws), *identity, *map(str, args)], check=True, capture_output=True, text=True).stdout.strip()

    def push(self, text, passes=True, branch="main"):
        """远端多一个版本：它的测试通过或不通过。"""
        self.git("checkout", "-q", "-B", branch, at=self.origin)
        entry = self.origin / ENTRY
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(f"import sys\nprint({text!r})\nsys.exit({0 if passes else 1})\n")
        self.git("add", "-A", at=self.origin)
        self.git("commit", "-q", "-m", text, at=self.origin)

    def version(self):
        return self.git("log", "-1", "--format=%s"), self.git("branch", "--show-current")

    def test_moves_forward_only_after_the_new_version_passes(self):
        self.assertIn("已是最新：main", self.cmd("update"))
        (self.ws / "plus.local.json").write_text("{}")  # 本机设置不碍事
        self.push("v2")
        self.assertRegex(self.cmd("update"), "(?s)已更新.*v2")
        self.assertEqual(self.version(), ("v2", "main"))
        self.push("broken", passes=False)
        self.assertIn("没有通过测试，继续使用", self.cmd("update", code=1))
        self.assertEqual(self.version(), ("v2", "main"))
        self.assertEqual(self.git("worktree", "list").count("\n"), 0)

    def test_switches_branch_and_then_follows_it(self):
        self.push("feature", branch="next")
        self.cmd("update", "--branch", "next")
        self.assertEqual(self.version(), ("feature", "next"))
        self.push("feature 2", branch="next")
        self.cmd("update")
        self.assertEqual(self.version(), ("feature 2", "next"))
        self.cmd("update", "--branch", "main")
        self.assertEqual(self.version(), ("v1", "main"))

    def test_local_edits_and_commits_are_never_overwritten(self):
        self.push("v2")
        (self.ws / ENTRY).write_text("mine")
        self.assertIn("没有更新", self.cmd("update", code=1))
        self.assertEqual((self.ws / ENTRY).read_text(), "mine")
        self.git("commit", "-q", "-am", "mine")
        self.assertIn("没有更新", self.cmd("update", "--branch", "main", code=1))
        self.assertEqual(self.version(), ("mine", "main"))

    def test_plain_copy_is_explained(self):
        (self.ws / ".git").rename(self.ws / "old")
        self.assertIn("不是用 git clone 装的", self.cmd("update", code=1))


if __name__ == "__main__":
    unittest.main()
