"""One subscription CLI turn in a disposable Linux namespace.

The caller owns approval (including disabling overage on the account), locks,
limits, and replay policy. No fallback, reauthentication, or retries here.
"""
from contextlib import contextmanager, ExitStack
import json
import math
import os
from pathlib import Path
import pwd
import re
import selectors
import signal
import stat
import subprocess
import time


DEFAULTS = {"codex": "gpt-6.2-sol", "claude": "claude-sonnet-5-5", "agy": "gemini-4-neon-medium"}
_FAMILIES = {"codex": r"(?:gpt-|o(?=[0-9]))", "claude": "claude-", "agy": "gemini-"}


class ProviderError(Exception):
    def __init__(self, kind):
        self.kind = kind
        super().__init__(kind)


def _require(ok, kind="uncertain"):
    if not ok:
        raise ProviderError(kind)


def _binary(name):
    """Use system-installed native CLIs, never a project wrapper or inherited PATH."""
    paths = (Path(directory) / name for directory in ("/usr/local/bin", "/usr/bin"))
    candidates = []
    for path in paths:
        if path.is_file():
            path = path.resolve(strict=True)
            if name == "codex" and path.name == "codex.js":
                # The official npm package is a launcher for an architecture-specific ELF.
                package = path.parents[1]
                machine = os.uname().machine
                arch = {"x86_64": "x64", "aarch64": "arm64"}.get(machine)
                for base in (package, package / "node_modules/@openai" / f"codex-linux-{arch}"):
                    for subdir in ("bin", "codex"):
                        candidates.extend(base.glob(f"vendor/{machine}-unknown-linux-*/{subdir}/codex"))
            else:
                candidates.append(path)
    for candidate in candidates:
        path = candidate.resolve(strict=True)
        _require(path.parts[1] in ("usr", "opt"), "denied")
        for part in (path, *path.parents):
            info = part.stat()
            _require(info.st_uid == 0 and not info.st_mode & 0o022, "denied")
        if path.is_file() and os.access(path, os.X_OK):
            with path.open("rb") as f:
                if f.read(4) == b"\x7fELF":
                    return path
    raise ProviderError("denied")


def _login_fd(relative):
    # Pin the same file across preflight and generation without reading its bytes.
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
    path = home / relative
    _require(path.resolve(strict=True) == path, "auth")
    fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1, "auth")
        return fd
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def _sandbox(name):
    try:
        binary = _binary(name)
    except OSError:
        raise ProviderError("denied") from None
    home, cli = "/home/member", f"/cli/{name}"
    cmd = ["/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--share-net",
           "--new-session", "--die-with-parent", "--clearenv", "--hostname", "roundtable",
           "--tmpfs", "/home", "--dir", home, "--tmpfs", "/tmp", "--dir", "/work", "--chdir", "/work",
           "--dev", "/dev", "--proc", "/proc", "--setenv", "HOME", home, "--setenv", "PATH", "/cli",
           "--setenv", "LANG", "C.UTF-8", "--ro-bind", str(binary), cli]
    for path in ("/lib", "/lib64", "/usr/lib", "/usr/lib64", "/etc/ssl/certs/ca-certificates.crt",
                 "/etc/hosts", "/etc/resolv.conf", "/etc/nsswitch.conf"):
        cmd.extend(["--ro-bind-try", path, path])
    marker = ".gemini/antigravity-unified-session"
    token = ".gemini/antigravity-cli/antigravity-oauth-token-unified"
    sources = {"codex": [".codex/auth.json"], "claude": [".claude/.credentials.json"], "agy": [marker, token]}
    with ExitStack() as stack:
        fds = []

        def mount(fd, dest):
            stack.callback(os.close, fd)
            fds.append(fd)
            cmd.extend(["--ro-bind-fd", str(fd), f"{home}/{dest}"])

        try:
            for path in sources[name]:
                mount(_login_fd(path), path)
            if name == "agy":
                # Unified login is checked at both the shared and CLI-specific locations.
                mount(os.dup(fds[0]), token + "-session")
        except OSError:
            raise ProviderError("auth") from None
        yield cmd + ["--remount-ro", "/", "--", cli], tuple(fds)


def _execute(cmd, data, fds, check, stream):
    """Pump both directions without blocking cancellation on a full pipe.

    A stream handler consumes one JSON event and returns bytes to enqueue,
    b"" to wait for another event or None to close stdin.
    """
    try:
        child = subprocess.Popen(cmd, cwd="/", env={}, pass_fds=fds, start_new_session=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 bufsize=0)
    except OSError:
        raise ProviderError("denied") from None
    with child, selectors.DefaultSelector() as poller:
        try:
            poller.register(child.stdout, selectors.EVENT_READ)
            poller.register(child.stderr, selectors.EVENT_READ)
            if data:
                poller.register(child.stdin, selectors.EVENT_WRITE)
            else:
                child.stdin.close()
            pending = memoryview(data)
            out, err = bytearray(), bytearray()
            remaining = 16 * 1024 * 1024
            while poller.get_map() or child.poll() is None:
                check()
                for key, _ in poller.select(0.05):
                    pipe = key.fileobj
                    if pipe is child.stdin:
                        check()
                        written = os.write(key.fd, pending[:4096])
                        pending = pending[written:]
                        if not pending:
                            poller.unregister(pipe)
                            if stream is None:
                                pipe.close()
                        continue
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        poller.unregister(pipe)
                        continue
                    remaining -= len(chunk)
                    _require(remaining >= 0)
                    if pipe is child.stderr:
                        err.extend(chunk[:max(0, 256 - len(err))])
                        continue
                    out.extend(chunk)
                    if stream is not None:
                        while (end := out.find(b"\n")) >= 0:
                            line = out[:end]
                            del out[:end + 1]
                            check()
                            reply = stream(_json(line))
                            if reply is None:
                                _require(not pending)
                                child.stdin.close()
                            elif reply:
                                _require(not pending and not child.stdin.closed)
                                pending = memoryview(reply)
                                poller.register(child.stdin, selectors.EVENT_WRITE)
            check()
            _require(not pending and (stream is None or not out))
            _require(not (child.returncode and err.startswith(b"bwrap:")), "denied")
            return child.returncode, bytes(out), bytes(err)
        finally:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()


def _object(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _json(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    _require(isinstance(obj, dict))
    return obj


def _line(obj):
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode()


def _positive(count):
    return type(count) is int and count > 0


def _id(value):
    _require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,191}", value),
             "invalid")
    return value


def _result(name, model, identifier, text):
    _require(isinstance(text, str) and text.strip() and text.encode())
    return {"model": f"{name}/{model}", "id": _id(identifier), "text": text}


def _failure(error):
    """Classify CLI errors, never normal text, prompts, or mixed output."""
    message = json.dumps(error).lower().replace("_", " ").replace("-", " ")
    if re.search(r"\b401\b|not (?:signed|logged) in|unauth|invalid (?:token|key)|authentication|login required", message):
        raise ProviderError("auth")
    if re.search(r"\b403\b|denied|forbidden|payment|credits|billing|api key", message):
        raise ProviderError("denied")
    if re.search(r"quota (?:is )?(?:exhausted|depleted)|no remaining quota|out of usage|"
                 r"(?:daily|weekly|usage|plan|monthly|session) limit (?:reached|exceeded)|usagelimitexceeded|"
                 r"(?:hit|reached) your (?:weekly |usage |session |claude )?limit\b", message):
        raise ProviderError("quota")
    if re.search(r"\b429\b|rate ?limit|resource exhausted|too many requests", message):
        raise ProviderError("rate")
    raise ProviderError("uncertain")


def _rejection(doc, error):
    """After sending a prompt, missing final text does not prove zero generation."""
    usage = doc.get("usage")
    _require(type(doc.get("num_turns")) is int and doc["num_turns"] == 0
             and isinstance(usage, dict) and "output_tokens" in usage
             and all(type(v) is int and v == 0 for v in usage.values()))
    _failure(error)


def _check_denials(obj):
    _require(not any(obj.get(k) for k in ("denied_actions", "permission_denials", "refusal", "tool_calls")),
             "denied")


def _claude(run, model, prompt):
    rc, raw, _ = run(["auth", "status", "--json"])
    _require(rc == 0, "auth")
    auth = _json(raw)
    _require(auth.get("loggedIn") is True and auth.get("authMethod") == "claude.ai"
             and auth.get("apiProvider") == "firstParty"
             and auth.get("subscriptionType") in ("pro", "max"), "auth")
    _require(not auth.get("extraUsageEnabled") and not auth.get("apiKeySource"), "denied")
    args = ["--print", "--safe-mode", "--restricted", "--tools", "", "--strict-mcp-config",
            "--setting-sources", "", "--permission-mode", "dontAsk", "--permission-prompts", "none",
            "--disable-slash-commands", "--no-session-persistence", "--no-chrome", "--max-turns", "1",
            "--model", model, "--output-format", "json"]
    rc, raw, _ = run(args, prompt.encode())
    doc = _json(raw)
    _check_denials(doc)
    _require(doc.get("type") == "result")
    if doc.get("is_error") is True:
        error = doc.get("error") or doc.get("errors")
        cost = doc.get("total_cost_usd", 0)
        _require(doc.get("subtype") == "error_during_execution" and doc.get("modelUsage", {}) == {}
                 and type(cost) in (int, float) and cost == 0 and not doc.get("stop_reason")
                 and not (error and doc.get("result")))
        _rejection(doc, error or doc.get("result"))
    _require(rc == 0 and doc.get("subtype") == "success" and doc.get("is_error") is False
             and not doc.get("error") and not doc.get("errors") and type(doc.get("num_turns")) is int
             and doc["num_turns"] == 1)
    _require(doc.get("stop_reason") == "end_turn" and doc.get("terminal_reason", "completed") == "completed",
             "denied")
    usage = doc.get("modelUsage")
    _require(isinstance(usage, dict) and list(usage) == [model]
             and isinstance(usage[model], dict) and _positive(usage[model].get("outputTokens")), "invalid")
    server_tools = doc.get("usage", {}).get("server_tool_use") or {}
    _require(not usage[model].get("webSearchRequests") and not any(server_tools.values()), "denied")
    return _result("claude", next(iter(usage)), doc.get("session_id"), doc.get("result"))


def _gemini_quota(rc, raw):
    doc = _json(raw)
    if doc.get("status") == "ERROR":
        _failure(doc.get("error"))
    _require(rc == 0 and doc.get("status") == "SUCCESS" and doc.get("num_turns") == 0)
    remaining = {}
    for group in doc["command"]["data"]["groups"]:
        if group["name"] == "Gemini Models":
            for bucket in group["buckets"]:
                key, value = bucket["id"], bucket["remaining_fraction"]
                _require(key not in remaining and key.startswith("gemini-")
                         and type(value) in (int, float) and 0 <= value <= 1)
                remaining[key] = value
    _require({"gemini-weekly", "gemini-5h"} <= remaining.keys())
    _require(all(remaining.values()), "quota")


def _agy(run, model, prompt):
    settings = {"useG1Credits": False, "enableTerminalSandbox": True,
                "permissions": {"deny": ["command(*)", "read_file(*)", "write_file(*)", "mcp(*)", "read_url(*)"]}}
    common = ["--no-server", "--sandbox", "--settings", json.dumps(settings)]
    _require(run(common + ["login", "--status"])[0] == 0, "auth")
    rc, raw, _ = run(common + ["usage", "--json"])
    _gemini_quota(rc, raw)
    args = common + ["--mode", "plan", "--disable-slash-commands", "--model", model,
                     "--input-format", "stream-json", "--output-format", "stream-json"]
    rc, raw, _ = run(args, _line({"event": "user", "message": {"content": prompt}}))
    events = [_json(s) for s in raw.split(b"\n") if s.strip()]
    _require(len(events) >= 2 and events[0].get("event") == "init" and events[-1].get("event") == "result")
    for event in events:
        _check_denials(event)
        _require(not event.get("error"))
    init, result = events[0]["init"], events[-1]["result"]
    _require(init.get("permission_mode") == "request-review", "denied")
    _require(init.get("model") == model and result.get("model", model) == model, "invalid")
    _check_denials(result)
    id_sources = [init, result, *events]
    for event in events[1:-1]:
        _require(event.get("event") == "step_update", "denied")
        step = event["step_update"]
        id_sources.append(step)
        _check_denials(step)
        _require(step.get("step_type") in ("agent_response", "checkpoint", "user_input", "thinking", "planning")
                 and not step.get("error"), "denied")
    _require(all(row.get("model", model) == model for row in id_sources), "invalid")
    identifiers = []
    for key in ("conversation_id", "session_id", "command_id"):
        ids = {_id(obj[key]) for obj in id_sources if key in obj}
        _require(len(ids) <= 1, "invalid")
        identifiers.extend(ids)
    if result.get("status") == "ERROR":
        _require(len(events) == 2 and result.get("response") in (None, ""))
        _rejection(result, result.get("error"))
    _require(rc == 0 and result.get("status") == "SUCCESS" and not result.get("error")
             and not result.get("errors") and not result.get("is_error")
             and type(result.get("num_turns")) is int and result["num_turns"] == 1)
    _require(_positive(result.get("usage", {}).get("output_tokens")), "invalid")
    _require(str(result.get("finished_reason", "")).lower() not in
             ("max_tokens", "length", "safety", "error", "cancelled", "refusal", "tool_use"), "denied")
    _require(identifiers, "invalid")
    return _result("agy", init["model"], identifiers[0], result.get("response"))


def _included_usage(doc):
    limits = doc["rateLimits"]
    for key in ("primary", "secondary"):
        window = limits.get(key)
        if window is not None:
            used = window["usedPercent"]
            _require(type(used) is int and used >= 0)
            _require(used < 100, "quota")
    credits = limits.get("credits")
    if credits is not None:
        _require(credits.get("hasCredits") is False and credits.get("unlimited") is False, "denied")
    _require(doc.get("ordinaryUsageAllowed") is True and not limits.get("spendControlReached")
             and not limits.get("rateLimitReachedType"), "denied")


class _Codex:
    """One stdio conversation. Withhold the input until isolation is acknowledged."""
    def __init__(self, model, prompt):
        self.model = model
        self.prompt = prompt
        self.thread = self.turn = self.answer = None
        self.text = None
        self.output_tokens = None
        self.started = self.acknowledged = False
        self.pending = 0

    def request(self, method, **params):
        self.pending += 1
        return _line({"method": method, "id": self.pending, "params": params})

    def start(self):
        return self.request("initialize", clientInfo={"name": "roundtable", "version": "1.0"},
                            capabilities={"experimentalApi": True})

    def verify(self, thread):
        _require(thread.get("modelProvider") == "openai" and thread.get("ephemeral") is True
                 and thread.get("environments") == [] and thread.get("cwd") == "/work"
                 and not thread.get("projectId") and not thread.get("parentThreadId"), "denied")
        _require(thread.get("model") == self.model and _id(thread.get("id")) == self.thread, "invalid")

    def __call__(self, msg):
        if "method" in msg:
            _require("id" not in msg, "denied")  # no approvals, tool calls or login challenges
            return self.notice(msg["method"], msg.get("params", {}))
        _require(type(msg.get("id")) is int and msg["id"] == self.pending and self.answer is None)
        if "error" in msg:
            # Request 5 dispatches the prompt. Even before its acknowledgement,
            # an error cannot establish that no generation took place.
            _require("result" not in msg and self.pending < 5)
            _failure(msg["error"])
        data = msg["result"]
        if self.pending == 1:
            return _line({"method": "initialized"}) + self.request("account/read", refreshToken=False)
        if self.pending == 2:
            account = data.get("account") or {}
            _require(account.get("type") == "chatgpt" and account.get("planType") in
                     ("plus", "pro", "go", "prolite", "promax"), "auth")
            return self.request("account/rateLimits/read")
        if self.pending == 3:
            _included_usage(data)
            return self.request("thread/start", cwd="/work", modelProvider="openai", model=self.model,
                                allowProviderModelFallback=False, ephemeral=True, environments=[],
                                isolatedDynamicTools=True, dynamicTools=[], approvalPolicy="never",
                                sandbox="read-only", baseInstructions="Reply only in text. Do not use tools.",
                                developerInstructions="Answer the supplied message in one complete response.")
        if self.pending == 4:
            _require(data.get("isolatedDynamicTools") is True and data.get("approvalPolicy") == "never"
                     and data.get("sandbox") == {"type": "readOnly", "networkAccess": False}
                     and data.get("instructionSources") == [] and data.get("runtimeWorkspaceRoots") == []
                     and data.get("modelProvider") == "openai" and data["thread"].get("turns") == [], "denied")
            _require(data.get("model") == self.model, "invalid")
            self.thread = _id(data["thread"].get("id"))
            self.verify(data["thread"])
            return self.request("turn/start", threadId=self.thread, input=[{"type": "text", "text": self.prompt}])
        if self.pending == 5:
            _require(not self.acknowledged)
            self.acknowledged = True
            self.bind_turn(data["turn"])
            return b""
        # Ephemeral threads support metadata-only reads. Pair the live model with
        # this thread's unique completed turn and usage, not a CLI argument.
        self.verify(data["thread"])
        self.answer = _result("codex", data["thread"]["model"], self.turn, self.text)
        return None  # close stdin, then require a clean exit

    def bind_turn(self, turn):
        _require(turn.get("model", self.model) == self.model, "invalid")
        ident = _id(turn.get("id"))
        _require(self.turn is None or self.turn == ident, "invalid")
        _require(turn.get("status") == "inProgress" and not turn.get("error"))
        self.turn = ident

    def notice(self, method, params):
        if "threadId" in params:
            _require(params["threadId"] == self.thread, "invalid")
        if method == "turn/started":
            _require(self.pending == 5 and not self.started and params["threadId"] == self.thread)
            self.bind_turn(params["turn"])
            self.started = True
        if "turnId" in params:
            _require(params["turnId"] == self.turn, "invalid")
        if method == "thread/started":
            self.verify(params["thread"])
        elif method == "account/updated":
            _require(params.get("authMode") == "chatgpt", "auth" if self.pending < 5 else "uncertain")
        elif method == "model/rerouted":
            raise ProviderError("invalid")
        elif method == "thread/settings/updated":
            settings = params["threadSettings"]
            _require(settings.get("model") == self.model, "invalid")
            _require(settings.get("modelProvider") == "openai" and settings.get("approvalPolicy") == "never"
                     and settings.get("cwd") == "/work" and settings.get("environments") == []
                     and settings.get("sandboxPolicy") == {"type": "readOnly", "networkAccess": False}, "denied")
        elif method == "error":
            _require(self.pending < 5)
            _failure(params["error"])
        elif method in ("item/started", "item/completed", "thread/tokenUsage/updated"):
            _require(self.pending == 5 and self.started and params["threadId"] == self.thread
                     and params["turnId"] == self.turn, "invalid")
            if method == "thread/tokenUsage/updated":
                self.output_tokens = params["tokenUsage"]["last"]["outputTokens"]
            else:
                self.item(params["item"], method == "item/completed")
        elif method == "turn/completed":
            turn = params["turn"]
            _require(self.acknowledged)
            _check_denials(turn)
            _require(turn.get("model", self.model) == self.model, "invalid")
            _require(self.pending == 5 and self.started and params["threadId"] == self.thread
                     and turn["id"] == self.turn, "invalid")
            _require(turn["status"] == "completed" and not turn.get("error") and self.text is not None)
            _require(_positive(self.output_tokens), "invalid")
            for item in turn.get("items", []):
                self.item(item, False)
                if item["type"] == "agentMessage" and item.get("phase") != "commentary":
                    _require(item.get("text") == self.text)
            return self.request("thread/read", threadId=self.thread, includeTurns=False)
        elif method not in ("turn/started", "thread/status/changed", "thread/readState/changed", "thread/closed",
                            "account/rateLimits/updated", "remoteControl/status/changed", "model/verification",
                            "item/agentMessage/delta", "item/reasoning/summaryTextDelta",
                            "item/reasoning/summaryPartAdded", "item/reasoning/textDelta",
                            "turn/moderationMetadata", "warning", "configWarning"):
            raise ProviderError("denied")
        return b""

    def item(self, item, completed):
        _check_denials(item)
        _require(item.get("model", self.model) == self.model, "invalid")
        _require(item.get("type") in ("agentMessage", "reasoning", "userMessage"), "denied")
        if completed and item["type"] == "agentMessage" and item.get("phase") != "commentary":
            _require(item.get("phase") in ("final_answer", None) and self.text is None)
            _require(not item.get("questions") and not item.get("memoryCitation"), "denied")
            self.text = item["text"]


def _codex(run, model, prompt):
    session = _Codex(model, prompt)
    args = ["app-server", "--stdio", "-c", 'forced_login_method="chatgpt"',
            "-c", 'web_search="disabled"', "-c", 'sandbox_mode="read-only"']
    for feature in ("shell_tool", "multi_agent", "apps", "plugins", "hooks", "unbounded_connection_retries"):
        args.extend(["--disable", feature])
    rc, _, _ = run(args, session.start(), session)
    _require(rc == 0 and session.answer is not None)
    return session.answer


def valid_route(route):
    if not isinstance(route, str):
        return False
    name, _, model = route.partition('/')
    return (name in _FAMILIES and len(model) <= 100 and
            bool(re.fullmatch(_FAMILIES[name] + r'[a-zA-Z0-9][a-zA-Z0-9._-]*', model)))


def call(route, prompt, *, timeout, cancelled):
    """Return verified model, command/session id and unabridged text, or fail closed."""
    _require(isinstance(route, str) and isinstance(prompt, str) and prompt.strip()
             and callable(cancelled) and type(timeout) in (int, float)
             and 0 <= timeout <= 1e9 and math.isfinite(timeout), "invalid")
    name, _, model = route.partition("/")
    _require(valid_route(route), 'invalid')
    deadline = time.monotonic() + timeout

    def check():
        _require(not cancelled(), "cancelled")
        _require(time.monotonic() < deadline, "timeout")

    try:
        check()
        with _sandbox(name) as (prefix, fds):
            def run(args, data=b"", stream=None):
                check()
                return _execute(prefix + args, data, fds, check, stream)

            answer = {"codex": _codex, "claude": _claude, "agy": _agy}[name](run, model, prompt)
            check()
            return answer
    except ProviderError:
        raise
    except Exception:
        # Never expose provider diagnostics, local paths, input or auth metadata.
        pass
    raise ProviderError("uncertain")
