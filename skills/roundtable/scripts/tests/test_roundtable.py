"""统一入口 roundtable.py：在 skills/roundtable/scripts 运行 python3 -I -m unittest discover -s tests"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
KEY = "agent:roundtable:dashboard:0f6a3c1e-1111-4222-8333-444455556666"
SEATS = {"A": "anthropic/claude-sonnet-5-5", "B": "openai/gpt-6.1-sol", "C": "deepseek/deepseek-flash"}


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        shutil.copytree(SCRIPTS, self.ws / "skills/roundtable/scripts", ignore=shutil.ignore_patterns("__pycache__", "tests"))
        for mode in ("lite", "plus"):
            (self.ws / mode).mkdir()
            (self.ws / mode / "settings.json").write_text(json.dumps({"seats": SEATS, "rounds": 3}))
        (self.ws / "pro").mkdir()
        (self.ws / "pro/team-settings.json").write_text(json.dumps({"discussion": {
            "seats": SEATS, "max_debate_rounds": 2, "judge": "anthropic/claude-opus-5-5", "review_model": "deepseek/deepseek-v4-pro"}}))
        (self.ws / "settings.json").write_text(json.dumps({"default_mode": "plus"}))

    def tearDown(self):
        self.tmp.cleanup()

    def route(self, *extra, code=0, key=KEY):
        p = subprocess.run([sys.executable, "-I", str(self.ws / "skills/roundtable/scripts/roundtable.py"), "route", "--session-key", key, *extra],
                           cwd=self.ws, capture_output=True, text=True)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def select(self, **value):
        record = {"schema": 2, "session_key": KEY, "agent_id": "roundtable", "revision": 1, "mode": "plus", "seats": SEATS, "rounds": 3}
        record.update(value)
        path = self.ws / ".roundtable" / (hashlib.sha256(KEY.encode()).hexdigest() + ".json")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(record))

    def run_json(self, rel, **data):
        d = self.ws / rel
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({"session_key": KEY, **data}))
        return d

    def test_default_mode_without_topic_settings(self):
        out = self.route()
        self.assertEqual((out["mode"], out["mode_source"], out["rounds"]), ("plus", "default", 3))
        self.assertEqual(out["read"], "skills/roundtable/engines/plus/MODE.md")
        self.assertNotIn("command", out)
        self.assertIsNone(out["latest_run"])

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
        self.run_json("pro/debates/20261029-1030-stop", status="cancelled")
        self.run_json("pro/debates/20261029-1031-fail", status="failed")
        self.run_json("pro/debates/20261029-1032-end", finished_at="done")
        run = self.run_json("lite/runs/20261029-1100-exit", status="running")
        (run / "pid").write_text("2147483647")
        out = self.route()
        self.assertTrue(out["latest_run"]["finished"])
        self.assertEqual(out["unfinished_runs"], [])
        self.assertEqual(json.loads((run / "run.json").read_text())["status"], "running")

    def test_running_lite_process_is_not_closed(self):
        import os
        run = self.run_json("lite/runs/20261029-1100-live", status="running")
        (run / "pid").write_text(str(os.getpid()))
        self.assertFalse(self.route()["latest_run"]["finished"])

    def test_lite_status_accepts_inline_pid_field(self):
        import os
        self.run_json("lite/runs/20261029-1110-live", status="running", pid=os.getpid())
        self.assertFalse(self.route()["latest_run"]["finished"])

    def test_latest_and_unfinished_runs_across_modes(self):
        self.run_json("plus/runs/20261029-1000-old", created="x")
        self.run_json("lite/runs/20261029-1100-new", status="done")
        pro = self.run_json("pro/debates/20261029-0900-pro")
        (pro / "final.md").write_text("done")
        self.run_json("plus/runs/20261029-1200-other", session_key="agent:roundtable:other")
        out = self.route()
        self.assertEqual(out["latest_run"], {"mode": "lite", "path": "lite/runs/20261029-1100-new", "finished": True})
        self.assertEqual(out["unfinished_runs"], [{"mode": "plus", "path": "plus/runs/20261029-1000-old", "finished": False}])

    def test_route_rejects_invalid_session_before_building_command(self):
        for suffix in (';echo', ' space', '$(id)', '`id`', '/', '\n', 'x' * 512, ''):
            with self.subTest(suffix=suffix):
                out = self.route('--mode', 'lite', key='agent:roundtable:' + suffix, code=2)
                self.assertIn('error', out)
                self.assertNotIn('command', out)
        self.assertIn('error', self.route('--mode', 'pro', key='', code=2))

    def test_bad_key_or_corrupt_topic_is_an_error(self):
        self.assertIn("error", self.route(key="agent:roundtable-plus:main", code=2))
        self.select(mode="turbo")
        self.assertIn("error", self.route(code=2))


if __name__ == "__main__":
    unittest.main()
