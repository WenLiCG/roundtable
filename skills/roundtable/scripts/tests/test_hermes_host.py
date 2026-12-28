"""Hermes 入口：表单、设置页的后端、技能说明里的路径。不联网、不调用模型，也不碰本机保存的设置。"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[4]
HOST = ROOT / "hosts/hermes/roundtable"
PLUGIN = ROOT / "hosts/hermes/plugin"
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
        self.form.discuss.saved_config = lambda: None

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

    def test_saved_settings_come_before_the_last_run(self):
        run = self.tmp / "plus/runs/last"
        run.mkdir(parents=True)
        (run / "run.json").write_text(json.dumps({"seats": {"A": "codex/g1", "B": "hermes/x/k"}, "rounds": 5}))
        self.form.discuss.all_runs = lambda: [run]
        saved = {"mode": "lite", "rounds": 4, "seats": {"B": "codex/g2", "E": "claude/c1", "F": "agy/m"}}
        self.form.discuss.saved_config = lambda: saved
        self.assertEqual(self.form.last_choice(GROUPS), {"mode": "lite", "rounds": 4, "seats": {"B": "codex/g2", "E": "claude/c1"}})

        def broken():
            raise ValueError("保存的阵容无效")
        self.form.discuss.saved_config = broken  # 设置坏了也要能打开表单重选
        self.assertEqual(self.form.last_choice(GROUPS)["rounds"], 5)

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


class HTTPException(Exception):
    def __init__(self, status_code, detail=None):
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


@unittest.skipUnless(PLUGIN.is_dir(), "发布包里没有 Hermes 入口")
class HermesSettingsPageTest(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.ws = Path(box.name)
        skip = shutil.ignore_patterns("__pycache__", "tests", "*.local.json")
        for part in ("skills", "hosts/hermes/plugin"):
            shutil.copytree(ROOT / part, self.ws / part, ignore=skip)
        self.routes = {}

        def route(method):
            return lambda path: lambda func: self.routes.setdefault((method, path), func)
        fastapi = types.ModuleType("fastapi")  # 系统 Python 里没有；这里只用到注册路由和报错
        fastapi.APIRouter = lambda: types.SimpleNamespace(get=route("GET"), post=route("POST"))
        fastapi.HTTPException = HTTPException
        spec = importlib.util.spec_from_file_location("roundtable_settings_api", self.ws / "hosts/hermes/plugin/dashboard/plugin_api.py")
        self.api = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"fastapi": fastapi}):
            spec.loader.exec_module(self.api)

    def test_saves_and_reads_back(self):
        self.assertIsNone(self.api.read_config()["saved"])
        want = {"mode": "plus", "rounds": 3, "seats": {"A": "codex/g", "D": "claude/c"}}
        self.assertEqual(self.api.write_config(want)["saved"], want)
        self.assertEqual(self.api.read_config()["saved"], want)
        self.assertEqual(json.loads((self.ws / "settings.local.json").read_text())["discuss"], want)

    def test_only_the_fields_sent_are_changed(self):
        """页面只交改过的项，别的项可能刚在聊天里改过。"""
        with self.assertRaises(HTTPException) as refused:
            self.api.write_config({"rounds": 3})
        self.assertIn("还没有保存阵容", refused.exception.detail)
        self.api.write_config({"mode": "plus", "rounds": 2, "seats": {"A": "codex/g", "B": "claude/c"}})
        self.api.write_config({"rounds": 4})
        self.api.write_config({"mode": "lite"})
        self.assertEqual(self.api.write_config({"seats": {"C": "agy/m", "B": "claude/c"}})["saved"],
                         {"mode": "lite", "rounds": 4, "seats": {"B": "claude/c", "C": "agy/m"}})

    def test_refusal_carries_the_reason_and_keeps_the_saved_settings(self):
        good = {"mode": "plus", "rounds": 2, "seats": {"A": "codex/g", "B": "claude/c"}}
        self.api.write_config(good)
        for change, why in (({"seats": {}}, "没有选讨论者"), ({"seats": None}, "没有选讨论者"), ({"rounds": 6}, "1–5"),
                            ({"seats": {"A": "codex/g", "B": "codex/g"}}, "不同的 AI 模型"), ({"mode": "pro"}, "--mode")):
            with self.subTest(change=change), self.assertRaises(HTTPException) as refused:
                self.api.write_config({**good, **change})
            self.assertEqual(refused.exception.status_code, 422)
            self.assertIn(why, refused.exception.detail)
            self.assertFalse(refused.exception.detail.startswith("错误"))
        self.assertEqual(self.api.read_config()["saved"], good)

    def test_page_calls_the_routes_that_exist(self):
        page = (PLUGIN / "ui/plugin.js").read_text(encoding="utf-8")
        self.assertEqual(set(self.routes), {("GET", "/models"), ("GET", "/config"), ("POST", "/config")})
        self.assertEqual(set(re.findall(r"^const \w+ = '(/\w+)\?profile=default'", page, re.M)), {path for _, path in self.routes})

    def test_model_list_is_passed_through(self):
        with mock.patch.dict(os.environ, {"PATH": str(self.ws)}):  # 一家都没装；也不会碰到本机真正的命令
            groups = self.api.models()
        self.assertEqual({g["route"]: g["unavailable"] for g in groups}, dict.fromkeys(("codex", "claude", "agy", "hermes"), "未安装"))

    def test_one_stuck_cli_cannot_use_up_the_wait(self):
        """codex 要查两次（登录、列表）。加起来超过后端的等待时间，一家卡住就会让所有型号都读不出来。"""
        core = (self.ws / "skills/roundtable/scripts/seats/__init__.py").read_text(encoding="utf-8")
        self.assertLessEqual(2 * int(re.search(r"^LIST_SECONDS = (\d+)", core, re.M)[1]), self.api.WAIT - 15)
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("discuss.py", self.api.WAIT)), self.assertRaises(HTTPException) as late:
            self.api.models()
        self.assertEqual(late.exception.status_code, 504)

    def test_names_and_version_agree(self):
        manifest = json.loads((PLUGIN / "dashboard/manifest.json").read_text(encoding="utf-8"))
        about = (PLUGIN / "plugin.yaml").read_text(encoding="utf-8")
        page = (PLUGIN / "ui/plugin.js").read_text(encoding="utf-8")
        self.assertIn(f"\nname: {manifest['name']}\n", about)
        self.assertIn(f"const ID = '{manifest['name']}'", page)  # 界面按这个名字找后端接口
        self.assertIn(f"\nversion: {(ROOT / 'skills/roundtable/VERSION').read_text().strip()}\n", about)
        self.assertTrue((PLUGIN / "dashboard" / manifest["api"]).is_file())
        self.assertFalse((PLUGIN / "desktop").exists())


if __name__ == "__main__":
    unittest.main()
