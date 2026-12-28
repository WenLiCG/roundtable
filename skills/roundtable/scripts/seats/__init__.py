"""席位入口：给一段提示词，拿回正文和实际型号。各宿主、各模式共用。

型号写成「入口/型号」，第一段对应本目录的一个文件：codex、claude、agy、hermes；其余按 OpenClaw 的 provider/model 处理。
接入新的 CLI：加一个 <入口>.py 并写进 ROUTES，提供两个函数：
- call(model, prompt, run) → (正文, 实际型号)，失败时抛 SeatError。run(argv, stdin=…) 负责限时、停止和独立空目录；
- models() → [(型号, 说明)]，第一个是默认推荐；没安装或没登录时抛 SeatError。
席位只能联网，不能读写本机文件、运行命令或使用连接器。这一条靠各 CLI 自己的开关保证，改参数后要重新实测。
"""
from __future__ import annotations

import concurrent.futures as cf
import importlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time

ROUTES = {"codex": "GPT（Codex CLI）", "claude": "Claude（Claude Code）", "agy": "Gemini 等（Antigravity CLI）",
          "hermes": "Hermes 已登录的其他模型"}
# 只用各 CLI 的订阅登录：环境里的 API 密钥和 CLAUDE_CODE_USE_*（改走 Bedrock、Vertex 等云厂商）会变成按量计费，
# 或把请求发到别处。CLAUDECODE 是例外：从 Claude Code 里运行时带着它，再启动 claude 会被当成嵌套会话拒绝。
DROP_ENV = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_BASE_URL", "GEMINI_API_KEY", "GOOGLE_API_KEY", "CLAUDECODE")

_live: set = set()
_stopped = False


class SeatError(Exception):
    """这次调用没有得到可用的回答；消息会写进报告。"""


def handles(model: str) -> bool:
    return model.partition("/")[0] in ROUTES


def _module(name: str):
    return importlib.import_module(f"{__name__}.{name}")


def _env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in DROP_ENV and not k.startswith("CLAUDE_CODE_USE_")}


def _kill(proc, sig) -> None:
    try:
        os.killpg(proc.pid, sig)  # 每次调用自成一个进程组，CLI 再起的子进程一并结束
    except (ProcessLookupError, PermissionError):
        pass


def stop_all() -> None:
    """停止所有进行中的调用，之后也不再发起新的。"""
    global _stopped
    _stopped = True
    for proc in list(_live):
        _kill(proc, signal.SIGTERM)


def stopped() -> bool:
    return _stopped


class Runner:
    """交给适配器的执行器：限时、可停止，工作目录是每次新建的空目录。"""

    def __init__(self, timeout: int, cwd: str):
        self.timeout, self.cwd = timeout, cwd

    def __call__(self, argv, stdin=None, grace=0, env=None):
        if _stopped:
            raise SeatError("已停止")
        if not shutil.which(argv[0]):
            raise SeatError(f"找不到命令 {argv[0]}")
        proc = subprocess.Popen(argv, cwd=self.cwd, env=env or _env(), text=True, encoding="utf-8", errors="replace",
                                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        _live.add(proc)
        if _stopped:  # 停止请求恰好落在检查和启动之间
            _kill(proc, signal.SIGTERM)
        try:
            out, err = proc.communicate(stdin, timeout=self.timeout + grace)
        except subprocess.TimeoutExpired:
            raise SeatError(f"{self.timeout} 秒内没有结束") from None
        finally:
            if proc.returncode is None:  # 没有正常收完。主进程可能已经退出，只是它的子进程还占着输出，也要结束
                _kill(proc, signal.SIGKILL)
                try:
                    proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    pass  # 有后代脱离了进程组，还占着输出；不等它
            _live.discard(proc)
        if _stopped:
            raise SeatError("已停止")
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def ask(model: str, prompt: str, timeout: int) -> dict:
    """调用一次，返回 {ok, text, model, seconds, error}；失败写在 error 里，不抛异常。"""
    started = time.monotonic()
    result = {"ok": False, "text": "", "model": None, "error": None}
    try:
        name, _, rest = model.partition("/") if handles(model) else ("openclaw", "", model)
        with tempfile.TemporaryDirectory(prefix="roundtable-seat-") as cwd:
            text, actual = _module(name).call(rest, prompt, Runner(timeout, cwd))
        if not (text or "").strip():
            raise SeatError("回复为空")
        result.update(ok=True, text=text.strip(), model=(f"{name}/{actual}" if name in ROUTES else actual) if actual else None)
    except SeatError as exc:
        result["error"] = " ".join(str(exc).split())[:300]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        result["error"] = f"{model} 的返回无法解析：{type(exc).__name__} {exc}"[:300]
    result["seconds"] = round(time.monotonic() - started)
    return result


def catalog() -> list[dict]:
    """本机可选的型号，按入口分组；不可用的入口写明原因。只查登录和列表，不调用模型。"""
    def group(name: str) -> dict:
        try:
            if not shutil.which(name):
                raise SeatError("未安装")
            rows, reason = [{"id": f"{name}/{m}", "note": note} for m, note in _module(name).models()], None
        except (SeatError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            rows, reason = [], str(exc) or type(exc).__name__
        return {"route": name, "label": ROUTES[name], "models": rows, "unavailable": reason}
    with cf.ThreadPoolExecutor(len(ROUTES)) as pool:  # 每家要等一两秒，一起查
        try:
            return list(pool.map(group, ROUTES))
        except KeyboardInterrupt:  # 按了 Ctrl-C，就不用等卡住的那家到点
            stop_all()
            raise


LIST_SECONDS = 20  # 查一次登录或型号列表最多等多久。每家最多查两次，合计要明显小于设置页的 60 秒


def quick(argv):
    """登录与型号查询用的短命令：在当前目录运行，超时就连同它的子进程一起结束。"""
    return Runner(LIST_SECONDS, None)(argv)


def events(proc):
    """逐行读取 CLI 输出的 JSON 事件，跳过夹杂的普通文字。"""
    for line in proc.stdout.split("\n"):  # 不能用 splitlines()：答案里的 U+2028 等字符会把一行 JSON 切断
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def tail(proc) -> str:
    """CLI 没给出结构化错误时，取输出的最后一行。"""
    lines = [ln.strip() for ln in (proc.stderr or proc.stdout or "").splitlines() if ln.strip()]
    return lines[-1] if lines else f"退出码 {proc.returncode}"
