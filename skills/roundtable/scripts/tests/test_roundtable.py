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

    def test_latest_and_unfinished_runs_across_modes(self):
        self.run_json("plus/runs/20261029-1000-old", created="x")
        self.run_json("lite/runs/20261029-1100-new", status="done")
        pro = self.run_json("pro/debates/20261029-0900-pro")
        (pro / "final.md").write_text("done")
        self.run_json("plus/runs/20261029-1200-other", session_key="agent:roundtable:other")
        out = self.route()
        self.assertEqual(out["latest_run"], {"mode": "lite", "path": "lite/runs/20261029-1100-new", "finished": True})
        self.assertEqual(out["unfinished_runs"], [{"mode": "plus", "path": "plus/runs/20261029-1000-old", "finished": False}])

    def test_bad_key_or_corrupt_topic_is_an_error(self):
        self.assertIn("error", self.route(key="agent:roundtable-plus:main", code=2))
        self.select(mode="turbo")
        self.assertIn("error", self.route(code=2))


if __name__ == "__main__":
    unittest.main()
