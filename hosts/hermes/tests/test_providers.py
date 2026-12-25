"""Provider contracts and offline, credential-free Linux transport checks."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
try:
    from providers import subscriptions as p
finally:
    sys.path.pop(0)


ROUTES = {"codex": "gpt-6.2-sol", "claude": "claude-sonnet-5-5", "agy": "gemini-4-neon-medium"}
PROMPT = "private-text\n第二行"


def ask(name="codex", *, route=None, timeout=5, cancelled=lambda: False):
    target = f"{name}/{ROUTES[name]}" if route is None else route
    return p.call(target, PROMPT, timeout=timeout, cancelled=cancelled)


ANSWER = "  quota exhausted? 429\n这是答复，不是错误。\n"
CLAUDE_AUTH = dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty", subscriptionType="pro")
CLAUDE = dict(type="result", subtype="success", is_error=False, stop_reason="end_turn", num_turns=1,
              session_id="claude-session", result=ANSWER, modelUsage={ROUTES["claude"]: {"outputTokens": 12}})


def receipt(doc, rc=0, err=b""):
    return rc, json.dumps(doc).encode(), err


AGY_INIT = dict(permission_mode="request-review", model=ROUTES["agy"], conversation_id="event-id")
AGY_DONE = dict(response=ANSWER, num_turns=1, status="SUCCESS", usage={"output_tokens": 22})


def quota(amount=1):
    buckets = [{"id": k, "remaining_fraction": amount} for k in ("gemini-5h", "gemini-weekly")]
    return receipt(dict(status="SUCCESS", num_turns=0,
                        command={"data": {"groups": [{"name": "Gemini Models", "buckets": buckets}]}}))


def stream(init=AGY_INIT, result=AGY_DONE, step="agent_response"):
    events = [dict(event="init", init=init)]
    if step is not None:
        events.append(dict(event="step_update", step_update={"step_type": step}))
    events.append(dict(event="result", result=result))
    return 0, b"\n".join(json.dumps(event).encode() for event in events), b""


THREAD = {"id": "thread-1", "model": ROUTES["codex"], "modelProvider": "openai", "ephemeral": True,
          "environments": [], "turns": [], "cwd": "/work"}
START = {"thread": THREAD, "approvalPolicy": "never", "sandbox": {"type": "readOnly", "networkAccess": False},
         "isolatedDynamicTools": True, "model": ROUTES["codex"], "modelProvider": "openai",
         "runtimeWorkspaceRoots": [], "instructionSources": []}
CHATGPT = {"account": {"type": "chatgpt", "planType": "plus"}}
LIMITS = {"ordinaryUsageAllowed": True, "rateLimits": {"primary": {"usedPercent": 6},
          "credits": {"hasCredits": False, "unlimited": False}}}
TURN = {"id": "turn-1", "status": "inProgress", "items": []}
ITEM = {"type": "agentMessage", "id": "item-1", "phase": "final_answer", "text": ANSWER}


def notification(method, **params):
    return {"method": method, "params": {"threadId": THREAD["id"], "turnId": TURN["id"], **params}}


class Server:
    """Drive the same bidirectional protocol without running any executable."""
    def __init__(self, *, account=CHATGPT, limits=LIMITS, start=START, final=THREAD,
                 extras=(), item=ITEM, tokens=31, status="completed", rc=0):
        results = [{}, account, limits, start, {"turn": TURN}]
        self.events = [{"id": i, "result": result} for i, result in enumerate(results, 1)]
        self.events += [notification("turn/started", turn=TURN), *extras,
                        notification("item/completed", item=item),
                        notification("thread/tokenUsage/updated", tokenUsage={"last": {"outputTokens": tokens}}),
                        notification("turn/completed", turn=TURN | {"status": status}),
                        {"id": 6, "result": {"thread": final}}]
        self.sent = []
        self.rc = rc

    def execute(self, args, data, fds, check, stream):
        self.args = args
        for event in self.events:
            self.sent.extend(json.loads(raw) for raw in data.splitlines())
            data = stream(event)
            if data is None:
                break
        return self.rc, b"", b"quota exhausted"


class ProviderTests(unittest.TestCase):
    def rejected(self, kind, operation=ask, **kwargs):
        with self.assertRaises(p.ProviderError) as failure:
            operation(**kwargs)
        self.assertEqual(kind, failure.exception.kind)
        self.assertEqual(kind, str(failure.exception))

    def test_contract(self):
        self.assertEqual(ROUTES, p.DEFAULTS)
        with patch("subprocess.Popen", side_effect=AssertionError("no execution")):
            for route in ("over/api", "codex", "codex/-e", "claude/sonnet", "agy/gemini-1\n",
                          "codex/gpt-1/other", "agy/gemini-1 --auto", "claude/gpt-2", 1):
                self.rejected("invalid", route=route)
            for timeout in (float("inf"), float("nan"), True, -1):
                self.rejected("invalid", timeout=timeout)
            self.rejected("timeout", timeout=0)
            self.rejected("cancelled", cancelled=lambda: True)

    def fake(self, *responses):
        self.enterContext(patch.object(p, "_sandbox",
                                       return_value=nullcontext((["/test"], ()))))
        return self.enterContext(patch.object(p, "_execute", side_effect=responses))

    def test_claude_one_turn(self):
        execute = self.fake(receipt(CLAUDE_AUTH), receipt(CLAUDE))
        self.assertEqual(ask("claude"), {"id": "claude-session", "model": "claude/claude-sonnet-5-5",
                                         "text": ANSWER})
        self.assertEqual(execute.call_count, 2)
        status, query = execute.call_args_list
        self.assertEqual(status.args[0][1:], ["auth", "status", "--json"])
        args = query.args[0]
        self.assertNotIn(PROMPT, args)
        self.assertEqual(query.args[1], PROMPT.encode())
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertEqual(args[args.index("--permission-mode") + 1], "dontAsk")
        for flag in ("--strict-mcp-config", "--safe-mode", "--no-session-persistence",
                     "--disable-slash-commands", "--restricted", "--max-turns"):
            self.assertIn(flag, args)
        self.assertNotIn("--bare", args)

    def test_no_api_or_metered_claude(self):
        for change in ({"loggedIn": False}, {"authMethod": "apiKey"}, {"apiProvider": "bedrock"},
                       {"subscriptionType": None}, {"subscriptionType": "unknown"}):
            execute = self.fake(receipt(CLAUDE_AUTH | change))
            self.rejected("auth", name="claude")
            self.assertEqual(execute.call_count, 1)

    def test_claude_evidence(self):
        for field, values, error in [
            ("modelUsage", [{}, {"claude-other": {"outputTokens": 4}}, {ROUTES["claude"]: {}},
                            {ROUTES["claude"]: {"outputTokens": True}},
                            CLAUDE["modelUsage"] | {"other": {"outputTokens": 1}}], "invalid"),
            ("permission_denials", [["Bash"]], "denied"), ("denied_actions", [["read"]], "denied"),
            ("stop_reason", ["max_tokens", "tool_use", "refusal"], "denied"),
            ("session_id", [None, "", "id with path/"], "invalid"),
            ("num_turns", [True, 2], "uncertain"), ("result", [" ", None, []], "uncertain")]:
            for value in values:
                with self.subTest(field=field, value=value):
                    self.fake(receipt(CLAUDE_AUTH), receipt(CLAUDE | {field: value}))
                    self.rejected(error, name="claude")
        for response in (receipt(CLAUDE, rc=1, err=b"quota exhausted"),
                         (0, b'{"type":"result", "type":"result"}', b""),
                         (1, b"{", b"quota exhausted")):
            self.fake(receipt(CLAUDE_AUTH), response)
            self.rejected("uncertain", name="claude")

    def test_errors_only_from_failure_envelopes(self):
        for msg, kind in [("HTTP 429", "rate"), ("resource_exhausted", "rate"),
                          ("usage_limit_reached", "quota"), ("quota exhausted", "quota"),
                          ("You've hit your weekly limit", "quota"), ("invalid token", "auth"),
                          ("payment required", "denied"), ("Forbidden", "denied"),
                          ("unexpected failure", "uncertain")]:
            doc = {"type": "result", "subtype": "error_during_execution", "is_error": True,
                   "num_turns": 0, "usage": {"output_tokens": 0}, "result": msg + " " + PROMPT}
            self.fake(receipt(CLAUDE_AUTH), receipt(doc, rc=1))
            self.rejected(kind, name="claude")
        self.fake(receipt(CLAUDE_AUTH), receipt(CLAUDE | {"is_error": True}, rc=1))
        self.rejected("uncertain", name="claude")

    def test_claude_error_needs_explicit_no_generation(self):
        error = {"type": "result", "subtype": "error_during_execution", "is_error": True,
                 "error": "HTTP 429", "modelUsage": {}}
        refused = error | {"num_turns": 0, "usage": {"output_tokens": 0}}
        for doc in (error, error | {"num_turns": 0}, refused | {"num_turns": 1},
                    refused | {"usage": {"output_tokens": 2}}, refused | {"modelUsage": CLAUDE["modelUsage"]},
                    refused | {"total_cost_usd": 0.01}, refused | {"result": "partial"},
                    refused | {"stop_reason": "end_turn"}):
            with self.subTest(doc=doc):
                self.fake(receipt(CLAUDE_AUTH), receipt(doc, rc=1))
                self.rejected("uncertain", name="claude")

    def test_agy_isolated_stream(self):
        execute = self.fake((0, b"", b""), quota(), stream())
        self.assertEqual(ask("agy"), dict(model="agy/" + ROUTES["agy"], id="event-id", text=ANSWER))
        status, usage, request = execute.call_args_list
        self.assertEqual(status.args[0][-2:], ["login", "--status"])
        self.assertEqual(usage.args[0][-2:], ["usage", "--json"])
        for invocation in (status, usage, request):
            args = invocation.args[0]
            self.assertIn("--no-server", args)
            options = json.loads(args[args.index("--settings") + 1])
            self.assertIs(options["useG1Credits"], False)
            self.assertIn("read_file(*)", options["permissions"]["deny"])
        self.assertEqual(args[args.index("--mode") + 1], "plan")
        self.assertIn("--disable-slash-commands", args)
        self.assertEqual(request.args[1].count(b"\n"), 1)
        self.assertEqual(json.loads(request.args[1]), {"event": "user", "message": {"content": PROMPT}})

    def test_agy_quota_before_prompt(self):
        for status, usage, kind in [(1, quota(), "auth"), (0, quota(0), "quota"),
                                    (0, quota(-1), "uncertain"), (0, quota(True), "uncertain"),
                                    (0, receipt({"status": "SUCCESS"}), "uncertain")]:
            execute = self.fake((status, b"", b""), usage)
            self.rejected(kind, name="agy")
            self.assertEqual(execute.call_count, 1 if status else 2)

    def test_agy_rejects_mixed_or_unsafe_streams(self):
        for response, kind in [(stream(step="run_command"), "denied"),
                               (stream(AGY_INIT | {"permission_mode": "auto"}), "denied"),
                               (stream(AGY_INIT | {"model": "other"}), "invalid"),
                               (stream(result=AGY_DONE | {"model": "other"}), "invalid"),
                               (stream(result=AGY_DONE | {"usage": {}}), "invalid"),
                               (stream(result=AGY_DONE | {"num_turns": 2}), "uncertain"),
                               (stream(result=AGY_DONE | {"denied_actions": ["write"]}), "denied"),
                               (stream(result={"status": "ERROR", "error": "quota exhausted"}), "uncertain"),
                               (stream(result=AGY_DONE | {"status": "ERROR", "error": "quota exhausted"}),
                                "uncertain"), ((1, stream()[1], b"quota exhausted"), "uncertain")]:
            self.fake((0, b"", b""), quota(), response)
            self.rejected(kind, name="agy")

    def test_agy_error_needs_explicit_no_generation(self):
        error = {"status": "ERROR", "error": "quota exhausted", "response": ""}
        refused = error | {"num_turns": 0, "usage": {"output_tokens": 0}}
        self.fake((0, b"", b""), quota(), stream(result=refused, step=None))
        self.rejected("quota", name="agy")
        for result, step in [(error, None), (refused | {"usage": {}}, None),
                             (refused, "thinking"), (refused, "agent_response"),
                             (refused | {"num_turns": 1}, None),
                             (refused | {"error": "invalid token", "usage": {"output_tokens": 1}}, None)]:
            with self.subTest(result=result, step=step):
                self.fake((0, b"", b""), quota(), stream(result=result, step=step))
                self.rejected("uncertain", name="agy")

    def test_agy_checks_all_ids_before_selecting_receipt(self):
        init = AGY_INIT | {"session_id": "sess", "command_id": "cmd"}
        for key, value in (("session_id", "other"), ("command_id", "other"), ("command_id", "")):
            with self.subTest(key=key, value=value):
                self.fake((0, b"", b""), quota(), stream(init, AGY_DONE | {key: value}))
                self.rejected("invalid", name="agy")
        events = [json.loads(line) for line in stream(init)[1].splitlines()]
        events[1]["step_update"]["command_id"] = "other"
        self.fake((0, b"", b""), quota(), (0, b"".join(p._line(event) for event in events), b""))
        self.rejected("invalid", name="agy")
        self.fake((0, b"", b""), quota(), stream(init, AGY_DONE | {"command_id": "cmd"}))
        self.assertEqual(ask("agy")["id"], init["conversation_id"])

    def codex(self, **opts):
        server = Server(**opts)
        self.fake().side_effect = server.execute
        return server

    def test_intermediate_model_disagreement(self):
        for index in (4,5):
            with self.subTest(event=index):
                server = self.codex()
                event = server.events[index]
                event['result' if index==4 else 'params']['turn'] = TURN | {'model':'other'}
                self.rejected('invalid')
        events = [json.loads(line) for line in stream()[1].splitlines()]
        events[1]['step_update']['model'] = 'other'
        self.fake((0, b'', b''), quota(), (0, b''.join(p._line(event) for event in events), b''))
        self.rejected('invalid',name='agy')

    def test_codex_protocol(self):
        server = self.codex()
        self.assertEqual(ask(), {"id": TURN["id"], "model": "codex/" + ROUTES["codex"], "text": ANSWER})
        self.assertIn("--stdio", server.args)
        self.assertIn('forced_login_method="chatgpt"', server.args)
        self.assertNotIn(PROMPT, server.args)
        self.assertEqual([msg["method"] for msg in server.sent],
                         ["initialize", "initialized", "account/read", "account/rateLimits/read",
                          "thread/start", "turn/start", "thread/read"])
        start, turn, read = [msg["params"] for msg in server.sent[-3:]]
        self.assertEqual(start["sandbox"], "read-only")
        self.assertIs(start["allowProviderModelFallback"], False)
        self.assertIs(start["isolatedDynamicTools"], True)
        self.assertIs(start["ephemeral"], True)
        self.assertEqual(start["environments"], [])
        self.assertEqual(turn["input"], [{"type": "text", "text": PROMPT}])
        self.assertEqual(turn["threadId"], read["threadId"])
        self.assertNotIn("model", turn)

    def test_codex_stops_before_turn(self):
        for overrides, kind in [
            ({"account": {"account": {"type": "apiKey"}}}, "auth"),
            ({"account": {"account": {"type": "chatgpt", "planType": "unknown"}}}, "auth"),
            ({"limits": LIMITS | {"ordinaryUsageAllowed": False}}, "denied"),
            ({"limits": {"rateLimits": {"credits": {"hasCredits": True}}}}, "denied"),
            ({"limits": {"rateLimits": {"primary": {"usedPercent": 100}}}}, "quota"),
            ({"start": START | {"isolatedDynamicTools": False}}, "denied"),
            ({"start": START | {"sandbox": {"type": "readOnly", "networkAccess": True}}}, "denied"),
            ({"start": START | {"thread": THREAD | {"ephemeral": False}}}, "denied"),
            ({"start": START | {"modelProvider": "external"}}, "denied"),
            ({"start": START | {"model": "other"}}, "invalid")]:
            with self.subTest(overrides=overrides):
                server = self.codex(**overrides)
                self.rejected(kind)
                self.assertNotIn("turn/start", [msg["method"] for msg in server.sent])

    def test_codex_proves_same_model_thread_and_turn(self):
        for changes, kind in [({"final": THREAD | {"model": "gpt-other"}}, "invalid"),
                              ({"final": THREAD | {"id": "foreign-thread"}}, "invalid"),
                              ({"final": THREAD | {"model": None}}, "invalid"),
                              ({"item": ITEM | {"phase": "commentary"}}, "uncertain"),
                              ({"item": {"type": "fileChange"}}, "denied"),
                              ({"status": "failed"}, "uncertain"), ({"rc": 1}, "uncertain"),
                              ({"tokens": 0}, "invalid")]:
            with self.subTest(changes=changes):
                self.codex(**changes)
                self.rejected(kind)
        for event, kind in [(notification("item/started", item={"type": "commandExecution"}), "denied"),
                            (notification("item/completed", item=ITEM, turnId="wrong"), "invalid"),
                            (notification("item/completed", item=ITEM), "uncertain"),
                            (notification("model/rerouted", toModel="other"), "invalid"),
                            ({"method": "item/permissions/requestApproval", "id": 42}, "denied"),
                            (notification("error", error={"message": "HTTP 429"}), "uncertain")]:
            with self.subTest(event=event):
                self.codex(extras=[event])
                self.rejected(kind)
        server = self.codex()
        server.events.pop()
        self.rejected("uncertain")

    def test_codex_errors_after_turn_dispatch_block_replay(self):
        error = {"message": "quota exhausted"}
        server = self.codex()
        server.events[2] = {"id": 3, "error": error}
        self.rejected("quota")  # Preflight failed before turn/start.
        delta = notification("item/agentMessage/delta", delta="partial")
        reasoning = notification("item/started", item={"type": "reasoning"})
        tokens = notification("thread/tokenUsage/updated", tokenUsage={"last": {"outputTokens": 1}})
        failed = notification("turn/completed", turn=TURN | {"status": "failed", "error": error})
        for progress, failure in [(delta, notification("error", error={"message": "invalid token"})),
                                  (reasoning, failed), (tokens, notification("error", error=error)),
                                  (delta, {"id": 5, "error": error}),
                                  (reasoning, notification("account/updated", authMode=None))]:
            with self.subTest(progress=progress, failure=failure):
                self.codex(extras=[progress, failure])
                self.rejected("uncertain")

    def test_credential_scope(self):
        for name, suffixes in {"claude": {".credentials.json"}, "codex": {"auth.json"},
                               "agy": {"antigravity-oauth-token-unified-session",
                                       "antigravity-oauth-token-unified", "antigravity-unified-session"}}.items():
            with patch.object(p, "_binary", return_value=Path("/usr/bin/python3")), \
                    patch.object(p, "_login_fd", side_effect=self.public_fd), p._sandbox(name) as (cmd, fds):
                self.assertEqual(len(fds), len(suffixes))
                self.assertEqual({Path(cmd[i+2]).name for i, arg in enumerate(cmd) if arg == "--ro-bind-fd"},
                                 suffixes)
                self.assertIn("--die-with-parent", cmd)
                self.assertIn("--clearenv", cmd)
                self.assertIn("--unshare-all", cmd)
                self.assertNotIn("--bind", cmd)
                sources = {cmd[i+1] for i, arg in enumerate(cmd) if arg in ("--ro-bind", "--ro-bind-try")}
                self.assertFalse(sources & {"/usr", "/", str(Path.home()), os.getcwd()})
            for fd in fds:
                with self.assertRaises(OSError):
                    os.fstat(fd)

    @staticmethod
    def public_fd(path):
        # Public substitute mounted read-only; never open a real login.
        return os.open(sys.executable, os.O_PATH)

    def test_missing_sandbox_never_runs_a_cli(self):
        with patch.object(p, "_binary", side_effect=OSError(PROMPT)), \
                patch("subprocess.Popen", side_effect=AssertionError("no fallback")) as child:
            self.rejected("denied")
            child.assert_not_called()
        with patch.object(p, "_binary", return_value=Path("/usr/bin/python3")), \
                patch.object(p, "_login_fd", side_effect=OSError(PROMPT)), patch("subprocess.Popen") as child:
            self.rejected("auth")
            child.assert_not_called()

    def offline(self, code):
        if not (Path("/usr/bin/bwrap").exists() and Path("/usr/bin/python3").exists()):
            self.skipTest("requires bubblewrap and a system Python")
        self.enterContext(patch.object(p, "_binary", return_value=Path("/usr/bin/python3")))
        self.enterContext(patch.object(p, "_login_fd", side_effect=self.public_fd))
        prefix, fds = self.enterContext(p._sandbox("codex"))
        prefix.remove("--share-net")
        self.assertEqual(prefix[0], "/usr/bin/bwrap")
        self.assertIn("--unshare-all", prefix)
        self.assertNotIn("--share-net", prefix)
        self.assertIn("/usr/bin/python3", prefix)
        # Some outer CI sandboxes deliberately forbid a nested user namespace.
        # Probe with the same offline mounts; never fall back to a host process.
        probe = subprocess.run(prefix + ["-B", "-I", "-c", "pass"], cwd="/", env={}, pass_fds=fds,
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
        if probe.returncode and b"namespace" in probe.stderr.lower():
            self.skipTest("kernel disallows nested bubblewrap namespaces")
        self.assertEqual(probe.returncode, 0)
        return prefix + ["-B", "-I", "-c", code], fds

    def test_private_process_with_duplex_io(self):
        cmd, fds = self.offline("""
import os, sys
assert os.getcwd() == '/work' and not os.listdir('.')
assert not os.path.exists('/usr/bin') and not os.path.exists('/bin/sh')
assert not os.path.exists('/home/member/.claude')
assert not os.path.exists('/home/member/.codex/sessions')
assert 'OPENAI_API_KEY' not in os.environ and 'ALL_PROXY' not in os.environ
assert not os.access('/home/member/.codex/auth.json', os.W_OK)
sys.stderr.write('x'*100000)
print(os.stat('/proc/self/ns/net').st_ino, flush=True)
sys.stdout.buffer.write(sys.stdin.buffer.read())
""")
        payload = PROMPT.encode() * 10000
        with patch.dict(os.environ, {"OPENAI_API_KEY": "forbidden", "ALL_PROXY": "forbidden"}):
            rc, out, _ = p._execute(cmd, payload, fds, lambda: None, None)
        self.assertEqual(rc, 0)
        inode, _, body = out.partition(b"\n")
        self.assertNotEqual(int(inode), os.stat("/proc/self/ns/net").st_ino)
        self.assertEqual(body, payload)

    def test_subprocess_conversation(self):
        # Fragmented lines, multiple events in one read, explicit EOF handshake.
        cmd, fds = self.offline("""
import sys
assert input() == 'start'
print('{"n":', end='', flush=True)
print('1}\\n{"n":2}', flush=True)
assert input() == 'next'
print('{"n":3}', flush=True)
assert sys.stdin.read() == ''
""")
        seen = []

        def receive(event):
            seen.append(event["n"])
            return {1: b"", 2: b"next\n", 3: None}[event["n"]]

        rc, _, _ = p._execute(cmd, b"start\n", fds, lambda: None, receive)
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [1, 2, 3])

    def test_cancel_and_timeout_reap_process(self):
        cmd, fds = self.offline("import time;time.sleep(12)")
        children = []
        spawn = subprocess.Popen

        def track(*args, **kwargs):
            child = spawn(*args, **kwargs)
            children.append(child)
            return child

        with patch.object(p, "_sandbox", return_value=nullcontext((cmd, fds))), \
                patch("subprocess.Popen", side_effect=track):
            start = time.monotonic()
            self.rejected("timeout", timeout=0.2)
            self.rejected("cancelled", cancelled=lambda: time.monotonic() - start > 0.5)
            self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(len(children), 2)
        for child in children:
            self.assertIsNotNone(child.returncode)

    def test_reject_metered_or_tool_conflicts(self):
        self.fake(receipt(CLAUDE_AUTH), receipt(CLAUDE | {"modelUsage": {
            ROUTES["claude"]: {"outputTokens": 3, "webSearchRequests": 1}}}))
        self.rejected("denied", name="claude")
        self.fake(receipt(CLAUDE_AUTH | {"extraUsageEnabled": True}))
        self.rejected("denied", name="claude")
        self.fake((0, b"", b""), quota(), stream(result=AGY_DONE | {"finished_reason": "MAX_TOKENS"}))
        self.rejected("denied", name="agy")
        mixed = stream(result=AGY_DONE | {"conversation_id": "unrelated"})
        self.fake((0, b"", b""), quota(), mixed)
        self.rejected("invalid", name="agy")

    def test_codex_needs_single_turn_receipt(self):
        for alter, kind in [(lambda rows: rows.pop(4), "uncertain"),
                            (lambda rows: rows.insert(4, rows[4]), "uncertain"),
                            (lambda rows: rows[-2]["params"]["turn"].update(model="gpt-other"), "invalid"),
                            (lambda rows: rows[-2]["params"]["turn"].update(denied_actions=["exec"]), "denied"),
                            (lambda rows: rows[-2]["params"]["turn"].update(items=[ITEM | {"text": "changed"}]),
                             "uncertain")]:
            server = self.codex()
            alter(server.events)
            self.rejected(kind)

    def test_alternate_model_and_post_auth_cancellation(self):
        model = "claude-opus-4-8"
        self.fake(receipt(CLAUDE_AUTH), receipt(CLAUDE | {"modelUsage": {model: {"outputTokens": 8}}}))
        route = f"claude/{model}"
        self.assertEqual(ask(route=route)["model"], route)
        execute = self.fake(receipt(CLAUDE_AUTH))
        self.rejected("cancelled", name="claude", cancelled=lambda: execute.called)
        self.assertEqual(execute.call_count, 1)


    def test_codex_benign_settings_update_and_no_model_switch(self):
        settings = {"model": ROUTES["codex"], "modelProvider": "openai", "approvalPolicy": "never",
                    "environments": [], "sandboxPolicy": START["sandbox"], "cwd": "/work"}
        self.codex(extras=[notification("thread/settings/updated", threadSettings=settings)])
        self.assertEqual(ask()["text"], ANSWER)
        self.codex(extras=[notification("thread/settings/updated", threadSettings=settings | {"model": "other"})])
        self.rejected("invalid")

    def test_nonempty_valid_alternative_routes(self):
        for model in ("o3", "gpt-4.1"):
            thread = THREAD | {"model": model}
            self.codex(start=START | {"thread": thread, "model": model}, final=thread)
            self.assertEqual(ask(route="codex/" + model)["model"], "codex/" + model)
        model = "gemini-3.1-pro"
        self.fake((0, b"", b""), quota(), stream(AGY_INIT | {"model": model}))
        self.assertEqual(ask(route="agy/" + model)["model"], "agy/" + model)


if __name__ == "__main__":
    unittest.main()