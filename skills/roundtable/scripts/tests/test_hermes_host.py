"""Hermes 入口：表单、设置页的后端、技能说明里的路径。不联网、不调用模型，也不碰本机保存的设置。"""
import importlib.util
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from bench import ROOT, WS, Bench, discuss

HOST = ROOT / "hosts/hermes"
GROUPS = [
    {"route": "codex", "label": "GPT", "models": [{"id": "codex/g1", "note": "G1"}, {"id": "codex/g2", "note": "G2"}], "unavailable": None},
    {"route": "claude", "label": "Claude", "models": [{"id": "claude/c1", "note": "C1"}], "unavailable": None},
    {"route": "agy", "label": "Gemini", "models": [], "unavailable": "未登录"},
    {"route": "hermes", "label": "其他", "models": [{"id": "hermes/x/k", "note": "K"}], "unavailable": None}]


class HTTPException(Exception):
    def __init__(self, status_code, detail=None):
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(name):
    return (HOST / name).read_text(encoding="utf-8")


@unittest.skipUnless(HOST.is_dir(), "发布包里没有 Hermes 入口")
class FormTest(Bench):
    def data(self, groups=GROUPS, **kw):
        html = load(HOST / "roundtable/scripts/form.py").build(self.question, groups, **kw)
        self.assertEqual(html.count("</script>"), 1)
        return json.loads(re.search(r"const DATA = (.*);\n", html)[1])

    def test_suggests_a_lineup_until_one_is_saved(self):
        data = self.data()
        self.assertEqual(data["last"], {"mode": "plus", "rounds": 2, "seats": {"A": "codex/g1", "B": "claude/c1", "C": "hermes/x/k"}, "roles": {}})
        self.assertEqual({m: list(names) for m, names in data["roles"].items()}, {"plus": list("ABCDEF"), "pro": list("ABCDEF")})
        saved = {"mode": "pro", "rounds": 3, "seats": {"B": "codex/g2", "E": "claude/c1"}, "roles": {"judge": "agy/m"}}
        discuss.save_config(saved)
        self.assertEqual(self.data()["last"], saved)

    def test_mode_and_materials_given_with_the_command_are_kept(self):
        data = self.data(items=[self.tmp / "报 告.md", self.tmp / "b.csv"], mode="pro")
        self.assertEqual(data["last"]["mode"], "pro")
        self.assertEqual(data["args"], f"--question-file {self.question} --material '{self.tmp}/报 告.md' --material {self.tmp}/b.csv")

    def test_question_cannot_break_out_of_the_script(self):
        self.question.write_text("</script><script>alert(1)</script>")
        self.assertEqual(self.data()["question"], "</script><script>alert(1)</script>")


@unittest.skipUnless(HOST.is_dir(), "发布包里没有 Hermes 入口")
class SkillTest(unittest.TestCase):
    def test_skill_page_matches_the_files_it_points_to(self):
        text = read("roundtable/SKILL.md")
        self.assertLessEqual(len(re.search(r"^description: (.+)$", text, re.M)[1]), 60)
        paths = set(re.findall(r"\$\{HERMES_SKILL_DIR\}/([\w./-]+)", text))
        self.assertGreaterEqual(len(paths), 8)
        for path in paths:
            self.assertTrue((HOST / "roundtable" / path).is_file(), path)
        self.assertIn("圆桌开始（按 roundtable 技能第 3 步）", read("roundtable/assets/form.html"))
        self.assertIn("「圆桌开始」", text)
        self.assertIn("## 3. 开始", text)

    def test_the_three_commands_only_fix_the_mode(self):
        for mode in discuss.NAMES:
            text = read(f"roundtable-{mode}/SKILL.md")
            about = re.search(r"^description: (.+)$", text, re.M)[1]
            self.assertLessEqual(len(about), 60)
            self.assertIn(f"Use when 用户输入 /roundtable-{mode}.", about)
            self.assertRegex(text, rf"(?m)^name: roundtable-{mode}$")
            self.assertIn(f"`--mode {mode}`", text)


@unittest.skipUnless(HOST.is_dir(), "发布包里没有 Hermes 入口")
class SettingsPageTest(Bench):
    def setUp(self):
        super().setUp()
        self.routes = {}

        def route(method):
            return lambda path: lambda func: self.routes.setdefault((method, path), func)
        fastapi = types.ModuleType("fastapi")  # 系统 Python 里没有；这里只用到注册路由和报错
        fastapi.APIRouter = lambda: types.SimpleNamespace(get=route("GET"), post=route("POST"))
        fastapi.HTTPException = HTTPException
        with mock.patch.dict(sys.modules, {"fastapi": fastapi}):
            self.api = load(HOST / "plugin/dashboard/plugin_api.py")
        self.api.DISCUSS = WS / "skills/roundtable/scripts/discuss.py"

    def test_only_the_fields_sent_are_changed(self):
        """页面只交改过的项，别的项可能刚在聊天里改过。"""
        self.assertIsNone(self.api.read_config()["saved"])
        self.api.write_config({"mode": "plus", "rounds": 2, "seats": {"A": "codex/g", "B": "claude/c"}, "judge": "", "review": ""})
        self.api.write_config({"rounds": 4})
        self.api.write_config({"mode": "pro", "judge": "codex/j", "review": "codex/r"})
        self.api.write_config({"seats": {"C": "agy/m", "B": "claude/c"}, "judge": ""})
        want = {"mode": "pro", "rounds": 4, "seats": {"B": "claude/c", "C": "agy/m"}, "roles": {"review": "codex/r"}}
        self.assertEqual(self.api.read_config()["saved"], want)
        self.assertEqual(json.loads((WS / "settings.local.json").read_text())["discuss"], want)

    def test_refusal_carries_the_reason_and_keeps_the_saved_settings(self):
        good = {"mode": "plus", "rounds": 2, "seats": {"A": "codex/g", "B": "claude/c"}, "roles": {}}
        discuss.save_config(good)
        for change, why in (({"rounds": 6}, "1–5"), ({"seats": {"A": "codex/g", "B": "codex/g"}}, "不同的 AI 模型"),
                            ({"mode": "max"}, "--mode"), ({"judge": "x;id"}, "裁判")):
            with self.subTest(change=change), self.assertRaises(HTTPException) as refused:
                self.api.write_config(change)
            self.assertEqual(refused.exception.status_code, 422)
            self.assertIn(why, refused.exception.detail)
            self.assertFalse(refused.exception.detail.startswith("错误"))
        self.assertEqual(self.api.read_config()["saved"], good)

    def test_model_list_is_passed_through(self):
        self.assertEqual([g["route"] for g in self.api.models()], ["codex", "claude", "agy", "hermes"])

    def test_page_calls_the_routes_that_exist(self):
        self.assertEqual(set(self.routes), {("GET", "/models"), ("GET", "/config"), ("POST", "/config")})
        self.assertEqual(set(re.findall(r"^const \w+ = '(/\w+)\?profile=default'", read("plugin/ui/plugin.js"), re.M)), {path for _, path in self.routes})

    def test_names_and_version_agree(self):
        manifest = json.loads(read("plugin/dashboard/manifest.json"))
        about = read("plugin/plugin.yaml")
        self.assertIn(f"\nname: {manifest['name']}\n", about)
        self.assertIn(f"const ID = '{manifest['name']}'", read("plugin/ui/plugin.js"))  # 界面按这个名字找后端接口
        self.assertIn(f"\nversion: {(ROOT / 'skills/roundtable/VERSION').read_text().strip()}\n", about)
        self.assertTrue((HOST / "plugin/dashboard" / manifest["api"]).is_file())


if __name__ == "__main__":
    unittest.main()
