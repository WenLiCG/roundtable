"""Hermes 入口：表单能生成、参数能直接交给 discuss.py，技能说明里的路径都存在。不联网、不调用模型。"""
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
HOST = ROOT / "hosts/hermes/roundtable"
GROUPS = [
    {"route": "codex", "label": "GPT", "models": [{"id": "codex/g1", "note": "G1"}, {"id": "codex/g2", "note": "G2"}], "unavailable": None},
    {"route": "claude", "label": "Claude", "models": [{"id": "claude/c1", "note": "C1"}], "unavailable": None},
    {"route": "agy", "label": "Gemini", "models": [], "unavailable": "未登录"},
    {"route": "hermes", "label": "其他", "models": [{"id": "hermes/x/k", "note": "K"}], "unavailable": None}]


@unittest.skipUnless(HOST.is_dir(), "发布包里没有 Hermes 入口")
class HermesHostTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("roundtable_form", HOST / "scripts/form.py")
        self.form = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.form)
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.tmp = Path(box.name)
        self.form.discuss.all_runs = lambda: []

    def data(self, html):
        return json.loads(re.search(r"const DATA = (.*);\n", html)[1])

    def test_defaults_to_one_model_per_available_vendor(self):
        q = self.tmp / "q.md"
        q.write_text("选甲还是乙？")
        data = self.data(self.form.build(q, GROUPS))
        self.assertEqual(data["last"], {"mode": "plus", "rounds": 2, "seats": {"A": "codex/g1", "B": "claude/c1", "C": "hermes/x/k"}})
        self.assertEqual([r[0] for r in data["roles"]], list("ABCDEF"))
        self.assertEqual(data["file"], str(q))

    def test_reuses_last_lineup_without_unavailable_models(self):
        runs = {}
        for name, seats in (("new", {"A": "openai/x", "B": "agy/m"}), ("old", {"A": "codex/g2", "B": "claude/c1", "C": "agy/m"})):
            run = self.tmp / "lite/runs" / name
            run.mkdir(parents=True)
            (run / "run.json").write_text(json.dumps({"seats": seats, "rounds": 1}))
            runs[name] = run
        self.form.discuss.all_runs = lambda: [runs["new"], runs["old"]]
        self.assertEqual(self.form.last_choice(GROUPS), {"mode": "lite", "rounds": 1, "seats": {"A": "codex/g2", "B": "claude/c1"}})

    def test_question_cannot_break_out_of_the_script(self):
        q = self.tmp / "q.md"
        q.write_text("</script><script>alert(1)</script>")
        html = self.form.build(q, GROUPS)
        self.assertEqual(html.count("</script>"), 1)
        self.assertEqual(self.data(html)["question"], "</script><script>alert(1)</script>")

    def test_bad_question_file_is_refused(self):
        spaced = self.tmp / "a b.md"
        spaced.write_text("问")
        for path, why in ((self.tmp / "none.md", "不存在"), (spaced, "空格")):
            proc = subprocess.run([sys.executable, "-I", str(HOST / "scripts/form.py"), "--question-file", str(path), "--dir", str(self.tmp)],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1)
            self.assertIn(why, proc.stderr)

    def test_skill_page_matches_the_files_it_points_to(self):
        text = (HOST / "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(re.search(r"^description: (.+)$", text, re.M)[1]), 60)
        paths = set(re.findall(r"\$\{HERMES_SKILL_DIR\}/([\w./-]+)", text))
        self.assertGreaterEqual(len(paths), 4)
        for path in paths:
            self.assertTrue((HOST / path).is_file(), path)
        form = (HOST / "assets/form.html").read_text(encoding="utf-8")
        self.assertIn("圆桌开始（按 roundtable 技能第 3 步）", form)
        self.assertIn("「圆桌开始」", text)
        self.assertIn("## 3. 开始", text)


if __name__ == "__main__":
    unittest.main()
