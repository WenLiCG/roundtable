"""席位入口：给一段提示词，拿回正文和实际型号。各宿主、三种模式共用。

型号写成「入口/型号」，第一段对应本目录的一个文件：codex、claude、agy、hermes；其余按 OpenClaw 的 provider/model 处理。
接入新的 CLI：加一个 <入口>.py 并写进 ROUTES，提供两个函数：
- call(model, prompt, run) → (正文, 实际型号)，失败时抛 SeatError。run(argv, stdin) 执行命令，工作目录是新建的空目录 run.cwd；
- models() → [(型号, 说明)]，第一个是默认推荐；没安装或没登录时抛 SeatError。
拿不到网页原文的入口（只能搜索，或工具只给转述），再写一行 OPENS_PAGES = False：Pro 会让它先列出链接，由脚本取回原文附给它。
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
LIST_SECONDS = 20  # 查一次登录或型号列表最多等多久；一家卡住，设置页还能列出其他几家

_live: set = set()


class SeatError(Exception):
    """这次调用没有得到可用的回答；消息会写进报告。"""


def handles(model: str) -> bool:
    return model.partition("/")[0] in ROUTES


def _module(name: str):
    return importlib.import_module(f"{__name__}.{name}")


def opens_pages(model: str) -> bool:
    """这一席能不能自己打开网页，读到原文。"""
    return not handles(model) or getattr(_module(model.partition("/")[0]), "OPENS_PAGES", True)


def _env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in DROP_ENV and not k.startswith("CLAUDE_CODE_USE_")}


def _end(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)  # 每次调用自成一个进程组，CLI 再起的子进程一并结束
    except ProcessLookupError:
        pass


def exit_on_signal() -> None:
    """收到停止信号，就结束进行中的调用并立即退出。回答都是随到随存的，不用收尾。"""
    def stop(signum, frame):
        for proc in list(_live):
            _end(proc)
        os._exit(130)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, stop)


class Runner:
    """交给适配器执行命令：timeout 是秒数，0 表示不限。"""

    def __init__(self, timeout: int, cwd: str | None = None, web: bool = True):
        self.timeout, self.cwd, self.web = timeout, cwd, web

    def __call__(self, argv, stdin="", env=None):
        if not shutil.which(argv[0]):
            raise SeatError(f"找不到命令 {argv[0]}")
        with subprocess.Popen(argv, cwd=self.cwd, env=env or _env(), text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as proc:
            _live.add(proc)
            try:
                out, err = proc.communicate(stdin, timeout=self.timeout or None)
            except subprocess.TimeoutExpired:
                _end(proc)
                raise SeatError(f"{self.timeout} 秒内没有结束") from None
            finally:
                _live.discard(proc)
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def ask(model: str, prompt: str, timeout: int, *, web: bool = True) -> dict:
    """调用一次，返回 {ok, text, model, seconds, error}。出什么错都写在 error 里，只算这一席没完成。"""
    started = time.monotonic()
    name, _, rest = model.partition("/") if handles(model) else ("openclaw", "", model)
    text = actual = error = None
    try:
        with tempfile.TemporaryDirectory(prefix="roundtable-seat-") as cwd:
            text, actual = _module(name).call(rest, prompt, Runner(timeout, cwd, web))
        if not (text or "").strip():
            raise SeatError("回复为空")
    except Exception as exc:
        error = " ".join(str(exc).split())[:300] or type(exc).__name__
    return {"ok": not error, "text": "" if error else text.strip(), "error": error, "seconds": round(time.monotonic() - started),
            "model": f"{name}/{actual}" if actual and name in ROUTES else actual}


def catalog() -> list[dict]:
    """本机可选的型号，按入口分组；不可用的入口写明原因。只查登录和列表，不调用模型。"""
    def group(name: str) -> dict:
        rows = reason = None
        try:
            if not shutil.which(name):
                raise SeatError("未安装")
            rows = [{"id": f"{name}/{m}", "note": note} for m, note in _module(name).models()]
        except Exception as exc:
            reason = str(exc) or type(exc).__name__
        return {"route": name, "label": ROUTES[name], "models": rows or [], "unavailable": reason, "opens_pages": opens_pages(f"{name}/")}
    with cf.ThreadPoolExecutor(len(ROUTES)) as pool:  # 每家要等一两秒，一起查
        return list(pool.map(group, ROUTES))


def quick(argv):
    """登录与型号查询用的短命令，在当前目录运行。"""
    return Runner(LIST_SECONDS)(argv)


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
