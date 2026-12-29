"""discuss.py（Lite、Plus）与 seats/ 的端到端测试：用假的 CLI 按各家的真实输出格式应答，不联网、不调用模型。"""
import http.server
import json
import re
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bench import BIN, WS, Bench, discuss, rt, seats


class DiscussTest(Bench):
    # ---------- Plus ----------

    def test_plus_runs_to_the_end_and_reports_models(self):
        run = self.new()
        self.assertIn("预计调用 6 次", self.new_output)
        self.assertIn("digest.md", self.cmd("run", run))
        self.assertEqual(sorted((c["kind"], c["who"]) for c in self.log()), [(k, s) for k in ("r1", "r2") for s in "ABC"])
        self.assertIn("digest.md", self.cmd("run", run))  # 再运行一次：只重新打印下一步，不再调用
        self.assertEqual(len(self.log()), 6)
        final = self.finish(run)
        for model in ("codex/gpt-test", "claude/claude-test", "agy/gemini-test-high"):
            self.assertIn(f"请求 {model}；实际 {model}", final)
        self.assertIn("- 无异常", final)
        self.assertIn(f"已结束，报告：{run}/final.md", self.cmd("status"))

    def test_plus_reports_explicit_answer_limit_without_extra_calls(self):
        self.question.write_text("选哪种备份？\n每位完整回答不超过 3 字。")
        run = self.new(rounds=1)
        self.cmd("run", run)
        final = self.finish(run)
        self.assertIn("/3 未满足", final)
        self.assertIn("/3 未满足", (run / "reply.md").read_text())
        self.assertNotIn("无异常", final)
        self.assertIn("A r1 的完整回答", final)
        self.assertEqual(len(self.log()), 3)

    def test_plus_does_not_guess_who_a_limit_applies_to(self):
        self.question.write_text("请给出最终建议。\n不超过 3 字。")
        run = self.new(rounds=1)
        self.cmd("run", run)
        self.assertEqual(self.data(run)["constraints"], [])

    def test_peers_are_anonymous_and_seats_return_text_only(self):
        run = self.new()
        self.cmd("run", run)
        r1 = next(c for c in self.log() if c["kind"] == "r1")
        r2 = next(c for c in self.log() if c["kind"] == "r2" and c["who"] == "A")
        self.assertNotIn("写入", r1["prompt"])
        self.assertNotIn("<<<END", r1["prompt"])
        self.assertNotIn("选甲还是乙", r1["prompt"].split("【问题】")[0])
        self.assertIn("直接作为回复输出", r1["prompt"])
        self.assertIsNone(re.search(r"gpt|claude|gemini|codex|agy", r2["prompt"], re.I))
        self.assertIn("B r1 的完整回答", r2["prompt"])
        self.assertNotIn(str(WS), r2["prompt"])

    def test_each_call_gets_an_empty_directory_and_no_api_keys(self):
        self.cmd("run", self.new(rounds=1))
        calls = self.log()
        self.assertEqual(len({c["cwd"] for c in calls}), 3)
        for c in calls:
            self.assertEqual(c["cwd_files"], [".agents"] if c["cli"] == "agy" else [])
            self.assertFalse(Path(c["cwd"]).exists())
            self.assertFalse({"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_BEDROCK"} & set(c["env"]))

    def test_local_access_is_switched_off_for_every_cli(self):
        self.cmd("run", self.new("codex/m", "claude/m", "agy/m", "hermes/xai-oauth/m", rounds=1))
        argv = {c["cli"]: c["argv"] for c in self.log()}
        off = [argv["codex"][i + 1] for i, x in enumerate(argv["codex"]) if x == "--disable"]
        self.assertTrue({"shell_tool", "unified_exec", "view_image", "apps", "plugins", "hooks"} <= set(off))
        self.assertIn("--ignore-user-config", argv["codex"])
        self.assertEqual(argv["codex"][argv["codex"].index("-s") + 1], "read-only")
        self.assertEqual(argv["claude"][argv["claude"].index("--tools") + 1], "WebSearch,WebFetch")
        self.assertEqual(argv["claude"][argv["claude"].index("--permission-mode") + 1], "dontAsk")
        rules = json.loads(argv["agy"][argv["agy"].index("--settings") + 1])
        self.assertTrue({"command(*)", "read_file(*)", "write_file(*)", "mcp(*)"} <= set(rules["permissions"]["deny"]))
        self.assertEqual(argv["agy"][argv["agy"].index("--agent") + 1], "roundtable-seat")
        self.assertIs(rules["useG1Credits"], False)
        self.assertEqual(argv["hermes"][argv["hermes"].index("-t") + 1], "web")
        self.assertIn("--ignore-rules", argv["hermes"])

    def test_openclaw_models_keep_their_own_keys(self):
        run = self.new("openai/x", "codex/gpt-test", rounds=1)
        self.cmd("run", run)
        self.assertEqual({c["cli"]: "OPENAI_API_KEY" in c["env"] for c in self.log()}, {"openclaw": True, "codex": False})
        self.assertIn("请求 openai/x；实际 openai/x", self.finish(run))

    def test_format_slips_are_forgiven_without_another_call(self):
        for fault in ("fence", "h3", "bold", "preamble", "linesep"):
            with self.subTest(fault=fault):
                self.calls.unlink(missing_ok=True)
                run = self.new(rounds=1)
                self.cmd("run", run, faults={f"r1-{s}": [fault] for s in "ABC"})
                self.assertEqual(len(self.log()), 3)
                self.assertTrue(all(st["status"] == "accepted" for st in self.data(run)["state"]["1"].values()))

    def test_one_failure_is_retried_and_the_draft_is_handed_back(self):
        run = self.new(rounds=1)
        self.cmd("run", run, faults={"r1-A": ["quota"], "r1-B": ["missing"], "r1-C": ["empty"]})
        self.assertEqual(len(self.log()), 6)
        again = [c for c in self.log() if c["who"] == "B"][1]["prompt"]
        self.assertIn("缺少「关键依据」一节", again)
        self.assertIn("B r1 的完整回答", again)
        self.assertNotIn(str(WS), again)
        self.assertTrue(all(st["status"] == "accepted" for st in self.data(run)["state"]["1"].values()))

    def test_a_seat_that_keeps_failing_leaves_and_the_rest_finish(self):
        for fault, why in (("quota!", "usage limit reached"), ("garbage!", "panic"), ("missing!", "关键依据")):
            with self.subTest(fault=fault):
                self.calls.unlink(missing_ok=True)
                run = self.new()
                self.assertIn("重试一次", self.cmd("run", run, faults={"r1-C": [fault]}))
                self.assertEqual(sorted(self.data(run)["state"]["2"]), ["A", "B"])
                self.assertEqual(sum(c["who"] == "C" for c in self.log()), 2)
                self.assertIn("第1轮：A 通过，B 通过，C 缺席", self.cmd("status"))
                self.assertRegex(self.finish(run), rf"第1轮 C 未完成：.*{why}")

    def test_a_single_survivor_is_delivered_without_claiming_consensus(self):
        run = self.new("codex/gpt-test", "claude/claude-test")
        self.assertIn("只剩一席，不再互看", self.cmd("run", run, faults={"r1-B": ["quota!"]}))
        self.assertEqual(len(self.log()), 3)
        self.assertIn("A r1 的完整回答", self.finish(run))

    def test_last_round_failure_keeps_the_previous_answer(self):
        run = self.new()
        self.cmd("run", run, faults={"r2-C": ["quota!"]})
        self.assertIn("答案 C · gemini-test-high · 替代与量化（第1轮终稿）", self.finish(run))

    def test_everyone_failing_is_reported_plainly(self):
        out = self.cmd("run", self.new(rounds=1), code=2, faults={f"r1-{s}": ["quota!"] for s in "ABC"})
        self.assertIn("usage limit reached", out)
        self.assertIn("还没有任何通过验收的答案", out)
        self.assertIn("没有一席完成，要重新开一场", self.cmd("status"))

    def test_a_silently_switched_model_is_reported(self):
        run = self.new("codex/gpt-test", "claude/claude-test", "hermes/xai-oauth/grok-test", rounds=1)
        self.cmd("run", run, faults={f"r1-{s}": ["switched"] for s in "ABC"})
        final = self.finish(run)
        for asked, served in (("codex/gpt-test", "codex/older-model"), ("claude/claude-test", "claude/older-model"),
                              ("hermes/xai-oauth/grok-test", "hermes/xai-oauth/older-model")):
            self.assertIn(f"请求 {asked}；实际 {served}", final)
        self.assertNotIn("- 无异常", final)

    def test_a_call_that_takes_too_long_counts_as_a_failure(self):
        (WS / "plus/settings.local.json").write_text('{"hang_guard_seconds": 1}')
        run = self.new(rounds=1)
        self.cmd("run", run, faults={"r1-B": ["hang!"]})
        self.assertIn("1 秒内没有结束", self.data(run)["state"]["1"]["B"]["reason"])

    def test_stop_then_run_again_keeps_finished_answers(self):
        run = self.new()
        answered = lambda: len(self.log()) == 3 and sum(st["status"] == "dispatched" for st in self.data(run)["state"].get("1", {}).values()) == 2
        self.assertIn(f"discuss.py run {run}", self.stopped(("run", run), answered, {"r1-C": ["hang"]}))
        self.assertIn("第1轮：A 已收到，B 已收到，C 还没有", self.cmd("status"))
        self.cmd("run", run)
        self.assertEqual({w: sum(c["who"] == w and c["kind"] == "r1" for c in self.log()) for w in "ABC"}, {"A": 1, "B": 1, "C": 2})
        self.assertEqual(self.data(run)["state"]["1"]["C"]["attempt"], 1)

    def test_a_seat_the_user_will_not_wait_for_is_marked_absent(self):
        run = self.new()
        self.main(rt.main, ("round", run, 1))  # 停在半路：任务已派，C 还没有回答
        self.main(rt.main, ("failed", run, 1, "C", "--reason", "用户不等了"))
        self.cmd("run", run)
        self.assertEqual({c["who"] for c in self.log()}, {"A", "B"})
        self.assertIn("第1轮 C 未完成：用户不等了", self.finish(run))

    def test_a_cancelled_run_is_not_offered_for_resuming(self):
        self.main(rt.main, ("cancel", self.new()))
        self.assertIn("已取消", self.cmd("status"))
        self.assertNotIn("要接着做", self.cmd("status"))

    def test_six_seats_five_rounds(self):
        run = self.new("codex/a", "claude/b", "agy/c", "hermes/xai-oauth/d", "openai/e", "codex/f", rounds=5)
        self.cmd("run", run)
        self.assertEqual(len(self.log()), 30)
        self.assertIn("请求 hermes/xai-oauth/d；实际 hermes/xai-oauth/d", self.finish(run))

    # ---------- Lite ----------

    def test_lite_counts_agreement_between_cli_models(self):
        run = self.new("codex/gpt-test", "claude/claude-test", mode="lite", rounds=1)
        self.assertIn("预计调用 4 次", self.new_output)
        self.assertIn("summary.md", self.cmd("run", run, faults={"stance-gpt-test": ["fenced"]}))
        summary = (run / "summary.md").read_text()
        self.assertIn("**双方一致**（A 与 B）", summary)
        self.assertIn("各方都完成，没有重试、缺席或模型回退", summary)
        self.assertNotIn("份最终答案", summary)
        self.assertIn("全文", (run / "final.md").read_text())
        with mock.patch.object(discuss.rtl, "minutes_since", return_value=75):
            self.cmd("run", run)
        self.assertEqual(summary, (run / "summary.md").read_text())
        self.assertEqual(len(self.log()), 4)

    # ---------- 参数与入口 ----------

    def test_only_stop_and_status_may_leave_out_the_run(self):
        self.new()
        self.assertIn("required: run", self.cmd("run", code=2))
        self.assertIn("不是场次目录", self.cmd("run", "plus/runs/x", code=2))
        self.assertIn("没有正在跑的场次", self.cmd("stop", code=2))

    def test_new_rejects_bad_input_before_creating_anything(self):
        q, two = ("--question-file", self.question), ("--seat", "A=codex/m", "--seat", "B=claude/m")
        for args in (["--seat", "A=codex/m"], ["--seat", "A=codex/m", "--seat", "B=codex/m"], ["--seat", "A=codex/m", "--seat", "B=x;id"],
                     ["--seat", "A=codex/m", "--seat", "G=claude/m"], ["--rounds", 6, *two]):
            self.assertIn("错误", self.cmd("new", "--mode", "plus", "--rounds", 2, *args, *q, code=2))
        self.question.write_text("  \n")
        self.assertIn("问题是空的", self.cmd("new", "--mode", "plus", "--rounds", 2, *two, *q, code=2))
        self.question.write_text("问")
        (BIN / "claude").unlink()
        self.assertIn("本机没有 claude 命令", self.cmd("new", "--mode", "lite", "--rounds", 1, *two, *q, code=2))
        self.assertFalse((WS / "plus/runs").exists() or (WS / "lite/runs").exists())

    # ---------- 保存的设置 ----------

    def saved(self):
        return json.loads(self.cmd("config", "--json"))["saved"]

    def test_saved_config_is_used_for_whatever_is_not_specified(self):
        q = ("--question-file", self.question)
        self.assertIn("还没有保存阵容", self.cmd("new", *q, code=2))
        self.assertIn("还没有保存阵容", self.cmd("config"))
        self.cmd("config", "--mode", "lite", "--rounds", 1, "--seat", "D=claude/c", "--seat", "A=codex/g")

        def made(*args):
            run = self.made(self.cmd("new", *args, *q))
            return run.parent.parent.name, self.data(run)["rounds"], self.data(run)["seats"]
        self.assertEqual(made(), ("lite", 1, {"A": "codex/g", "D": "claude/c"}))
        self.assertEqual(made("--mode", "plus", "--rounds", 3), ("plus", 3, {"A": "codex/g", "D": "claude/c"}))
        # 写了 --seat 就是完整阵容，不和保存的混在一起
        self.assertEqual(made("--seat", "B=codex/g", "--seat", "C=agy/x"), ("lite", 1, {"B": "codex/g", "C": "agy/x"}))

    def test_config_changes_only_what_is_given(self):
        local = WS / "settings.local.json"
        local.write_text('{"default_mode": "pro"}')
        self.assertIn("还没有保存阵容", self.cmd("config", "--rounds", 3, code=2))
        self.cmd("config", "--mode", "plus", "--rounds", 2, "--seat", "A=codex/g", "--seat", "B=claude/c")
        self.assertIn("Plus，3 轮\nA 建构：codex/g\n", self.cmd("config", "--rounds", 3))
        self.assertEqual(self.saved(), {"mode": "plus", "rounds": 3, "seats": {"A": "codex/g", "B": "claude/c"}, "roles": {}})
        for bad in (["--rounds", 6], ["--seat", "A=codex/g"], ["--seat", "A=x;id", "--seat", "B=codex/g"]):
            self.assertIn("错误", self.cmd("config", *bad, code=2))
        self.assertEqual(self.saved()["rounds"], 3)
        self.assertEqual(json.loads(local.read_text())["default_mode"], "pro")

    def test_settings_edited_by_hand(self):
        local = WS / "settings.local.json"
        local.write_text('{"discuss": {"mode": "plus", "rounds": 9, "seats": {"A": "codex/g"}}}')
        self.assertIsNone(self.saved())  # 用不了的当作没保存，重新保存一次就好
        local.write_text("{,}")
        self.assertIn("settings.local.json 不是有效的 JSON", self.cmd("config", "--mode", "plus", code=2))
        self.assertEqual(local.read_text(), "{,}")

    def test_config_describes_the_roles_for_a_settings_page(self):
        shown = json.loads(self.cmd("config", "--json"))
        self.assertEqual([r["seat"] for r in shown["roles"]], list("ABCDEF"))
        self.assertEqual(shown["roles"][1]["name"], "找错")
        self.assertTrue(all(r["brief"] and "：" not in r["name"] for r in shown["roles"]))
        self.assertEqual((shown["min_seats"], shown["max_rounds"]), (2, 5))

    # ---------- 型号列表 ----------

    def test_catalog_lists_models_and_explains_gaps(self):
        (BIN / "claude").unlink()
        (BIN / "agy").write_text("#!/bin/sh\nsleep 60\n")
        started = time.monotonic()
        with mock.patch.object(seats, "LIST_SECONDS", 1):
            groups = {g["route"]: g for g in json.loads(self.cmd("models", "--json"))}
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual([m["id"] for m in groups["codex"]["models"]], ["codex/gpt-test"])
        self.assertEqual([groups[g]["unavailable"] for g in ("claude", "agy")], ["未安装", "1 秒内没有结束"])
        self.assertTrue(groups["hermes"]["models"][0]["id"].startswith("hermes/xai-oauth/"))


class JumpLinkTest(unittest.TestCase):
    """Gemini 的搜索工具只给会过期的跳转链接，要换成真实网址。"""

    def test_links_become_the_real_addresses(self):
        asked = []

        class Google(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                where = {"/r/ok=": "https://docs.example.com/a?b=1#c"}.get(self.path)
                self.send_response(302 if where else 404)
                if where:
                    self.send_header("Location", where)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Google)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        from seats import agy
        base = f"http://127.0.0.1:{server.server_port}"
        with mock.patch.object(agy, "JUMP", re.compile(re.escape(base) + r"/r/[\w=-]+")):
            text = f"见[文档]({base}/r/ok=)｜{base}/r/ok=｜{base}/r/gone"
            self.assertEqual(agy.real_links(text), f"见[文档](https://docs.example.com/a?b=1#c)｜https://docs.example.com/a?b=1#c｜{base}/r/gone")
        self.assertEqual(sorted(asked), ["/r/gone", "/r/ok="])  # 同一个链接只问一次，也不去打开目标网页
        link = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZ_x-9=="
        self.assertEqual(agy.JUMP.findall(f"见{link}的说明"), [link])  # 后面紧跟汉字


class TidyTest(unittest.TestCase):
    def test_body_subheadings_and_code_are_not_touched(self):
        text = textwrap.dedent("""\
            ## 结论
            选甲
            ## 完整回答
            ### 结论
            小标题保持原样
            ```md
            ### 关键依据
            ```
            ### 关键依据
            - 一条""")
        got = discuss.tidy(text, "<<<END x>>>", 1)
        self.assertIn("### 结论\n小标题保持原样", got)
        self.assertIn("```md\n### 关键依据\n```\n## 关键依据\n- 一条", got)
        self.assertTrue(got.endswith("- 一条\n\n<<<END x>>>\n"))

    def test_an_answer_that_is_only_code_stays_code(self):
        text = "```python\nprint(1)\n```"
        self.assertIn(text, discuss.tidy(text, "<<<END x>>>", 1))

    def test_later_rounds_also_recognise_the_review_sections(self):
        text = "### 对其他答案的意见\n甲\n### 修改记录\n乙\n## 结论\n丙"
        self.assertIn("## 对其他答案的意见\n甲\n## 修改记录\n乙", discuss.tidy(text, "<<<END x>>>", 2))
        self.assertIn("### 修改记录\n乙", discuss.tidy(text, "<<<END x>>>", 1))


if __name__ == "__main__":
    unittest.main()
