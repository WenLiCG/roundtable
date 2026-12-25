#!/usr/bin/env python3
"""Roundtable 的 Lite 模式：由固定脚本主持的多 AI 圆桌（2–6 位讨论者）。

主持不用 AI：派发、收集、交叉转发、表态统计和拼装结果都由本脚本完成。各位讨论者通过
`openclaw agent exec --model …` 调用各自的模型；进度和结果用 Gateway 的 `chat.inject`
直接贴回发起的对话，不经过任何模型。

在工作区根目录运行：python3 -I skills/roundtable/engines/lite/scripts/rtl.py <命令>
  start  --session-key KEY [--rounds N]   取该对话最新的用户消息作为问题，后台开一场，结果贴回该对话
  ask    "问题" [--rounds N]               在终端前台跑一场并打印结果，不贴回对话
  run    RUN_DIR                           前台运行或续跑一场（start 在后台调用它）
  status [--session-key KEY]               查看进度
  cancel --session-key KEY                 停止该对话里正在跑的场次
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import fcntl
import itertools
import json
import os
import random
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPT = Path(__file__).resolve()
sys.path.insert(0, str(SCRIPT.parent))
sys.path.insert(1, str(SCRIPT.parents[3] / "scripts"))  # skills/roundtable/scripts：三种模式共用的话题设置
import length_policy as length
import topic_selection
import run_state
SKILL_DIR = SCRIPT.parents[1]   # skills/roundtable/engines/lite
WORKSPACE = SCRIPT.parents[5]   # 智能体工作区根目录：话题设置与相对路径的基准
DATA = WORKSPACE / "lite"       # Lite 模式的默认设置与记录
TEMPLATES = SKILL_DIR / "templates"
SETTINGS = DATA / "settings.json"
RUNS = DATA / "runs"
WORK = DATA / "work"
NODE_BIN = Path.home() / ".openclaw" / "tools" / "node" / "bin"
INBOUND = Path.home() / ".openclaw" / "media" / "inbound"

SESSION_KEY_RE = topic_selection.SESSION_KEY_RE
H2_RE = re.compile(r"^##(?!#)\s*(.+?)\s*[:：]?\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
MEDIA_RE = re.compile(r"media://inbound/([^\s\"'\])]+)")
STANCE_LINE_RE = re.compile(r"^\s*(?:[-*•]\s*|\d+[.、)]\s*)?\**\s*参考\s*(\d+)\s*\**\s*[｜|:：,，]?\s*(.*)$")
SECTIONS = ("结论", "完整回答", "本轮修改")
TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".json", ".yaml", ".yml"}
MAX_ATTACHMENT_CHARS = 60_000
MAX_INJECT_BYTES = 90_000  # chat.inject 走命令行参数，单个参数不能超过 128 KiB
STANCE_ZH = {"agree": "同意", "partial": "部分同意", "disagree": "不同意", "unknown": "表态未确认", "unable": "无法判断"}
DEFAULTS = {
    "rounds": 3,
    "hang_guard_seconds": 1800,
    "language": "中文",
    "timezone": "Asia/Shanghai",
    "reference_note": "以下是我找到的一些参考，不一定正确，请基于你的思考给出你认为最佳的答案。",
    "stance_check": True,
}


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def minutes_since(stamp: str) -> int:
    started = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return max(1, round((datetime.now(timezone.utc) - started).total_seconds() / 60))


def die(msg: str, code: int = 2):
    print(f"错误：{msg}", file=sys.stderr)
    sys.exit(code)


def load_settings() -> dict:
    if not SETTINGS.exists():
        die(f"找不到设置文件 {SETTINGS}")
    settings = {**DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
    if not settings.get("seats"):
        die("settings.json 里没有 seats")
    return settings


def short(model: str | None) -> str:
    return (model or "未知").split("/")[-1]


def lineup(seats: dict) -> str:
    return " · ".join(f"{s} {short(m)}" for s, m in seats.items())


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_run(run: Path) -> dict:
    if not (run / "run.json").exists():
        die(f"{run} 不是 Roundtable Lite 场次目录")
    return json.loads(read(run / "run.json"))


class _Cancelled(Exception):
    """The worker must exit without progress, failure or delivery messages."""


_stop_requested = False


def _check_cancel(run: Path) -> None:
    if _stop_requested or load_run(run).get("status") == "cancelled":
        raise _Cancelled


def save_run(run: Path, data: dict) -> None:
    # A short state lock, distinct from worker/delivery locks: cancellation
    # never waits on a model or gateway, and a stale writer cannot undo it.
    with (run / "state.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (run / "run.json").exists():
            _check_cancel(run)
        _write_locked(run, data)


def _cancel_run(run: Path) -> dict:
    with (run / "state.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_run(run)
        if data.get("status") in ("created", "pending", "running"):
            data.update(status="cancelled", generation_status="cancelled", finished_at=now_utc())
            _write_locked(run, data)
        return data


def _write_locked(run: Path, data: dict) -> None:
    data["updated_at"] = now_utc()
    tmp = run / "run.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(run / "run.json")


def log(run: Path, msg: str) -> None:
    line = f"{now_utc()} {msg}"
    print(line, flush=True)
    with (run / "log.txt").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


# ---------- 调用 OpenClaw ----------

def openclaw_bin() -> str:
    if os.environ.get("RTL_OPENCLAW"):
        return os.environ["RTL_OPENCLAW"]
    if (NODE_BIN / "openclaw").exists():
        return str(NODE_BIN / "openclaw")
    return shutil.which("openclaw") or die("找不到 openclaw 命令")


def child_env() -> dict:
    env = dict(os.environ)
    env["PATH"] = f"{NODE_BIN}{os.pathsep}{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
    return env


def call_model(model: str, prompt: Path, timeout: int) -> dict:
    """调用一次模型，返回 {ok, text, model, seconds, error}。"""
    WORK.mkdir(parents=True, exist_ok=True)
    binary = openclaw_bin()
    cwd = Path(tempfile.mkdtemp(prefix=f"{prompt.parent.parent.name}-{prompt.stem}-", dir=WORK))
    cmd = [binary, "agent", "exec", "--model", model, "--json", "--timeout", str(timeout),
           "--cwd", str(cwd), "--message-file", str(prompt)]
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 300, cwd=cwd, env=child_env())
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": "", "model": None, "seconds": round(time.monotonic() - started),
                "error": f"{timeout} 秒内没有结束，调用结果不明"}
    finally:
        try:
            cwd.rmdir()  # Preserve non-empty directories for investigation.
        except OSError:
            pass
    seconds = round(time.monotonic() - started)
    try:
        envelope = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        envelope = {}
    if not isinstance(envelope, dict):
        envelope = {}
    text = envelope["final"].strip() if isinstance(envelope.get("final"), str) else ""
    actual = f"{envelope['provider']}/{envelope['model']}" if envelope.get("provider") and envelope.get("model") else None
    if proc.returncode == 0 and envelope.get("ok") is True and text:
        return {"ok": True, "text": text, "model": actual, "seconds": seconds, "error": None}
    err = envelope.get("error")
    err = err.get("message") if isinstance(err, dict) else err
    if not err:
        tail = [ln for ln in proc.stderr.splitlines() if ln.strip()]
        err = tail[-1] if tail else ("回复为空" if proc.returncode == 0 else f"退出码 {proc.returncode}")
    return {"ok": False, "text": "", "model": actual, "seconds": seconds, "error": str(err)[:300]}


def ask_seat(model: str, prompt: Path, timeout: int) -> dict:
    """Only a trusted pre-dispatch failure can authorize a second attempt."""
    run = prompt.parent.parent
    if (run / "run.json").is_file():
        _check_cancel(run)
    first = call_model(model, prompt, timeout)
    if first["ok"] or first.get("definitely_not_sent") is not True:
        return {**first, "attempts": 1}
    if (run / "run.json").is_file():
        _check_cancel(run)
    retry = call_model(model, prompt, timeout)
    return {**retry, "attempts": 2, "error": None if retry["ok"] else (retry["error"] or first["error"])}


def gateway_call(method: str, params: dict, timeout_ms: int = 30_000) -> tuple[bool, object]:
    cmd = [openclaw_bin(), "gateway", "call", method, "--params", json.dumps(params, ensure_ascii=False),
           "--json", "--timeout", str(timeout_ms)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_ms / 1000 + 60, env=child_env())
    except subprocess.TimeoutExpired:
        return False, "Gateway 没有响应"
    if proc.returncode != 0:
        try:
            rejection = json.loads(proc.stdout)
            error = rejection.get("error", {})
            # INVALID_REQUEST also wraps exceptions after transcript append.
            # Only known pre-dispatch outcomes prove this was not delivered.
            preflight = isinstance(error, dict) and (
                error.get("type") == "gateway_credentials_required" or
                (error.get("type") == "gateway_request_error"
                 and error.get("code") == "INVALID_REQUEST"
                 and error.get("message") == "session not found"))
            if method == "chat.inject" and rejection.get("ok") is False and preflight:
                return False, {"definitely_not_sent": True, "error": error}
        except (ValueError, AttributeError):
            pass
        lines = [ln for ln in (proc.stderr + proc.stdout).splitlines() if ln.strip()]
        return False, lines[-1] if lines else f"退出码 {proc.returncode}"
    try:
        return True, json.loads(proc.stdout)
    except json.JSONDecodeError:
        return True, {}


def inject_message(session_key: str, text: str, attempts: int = 1) -> bool:
    """Best-effort progress, never blindly retry uncertain transport failures."""
    status, _ = send_part(session_key, text)
    return status == "confirmed"


# ---------- 问题 ----------

def message_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def is_question(message: dict) -> bool:
    """用户自己发的消息，或别的会话转来的消息（记录里是 assistant 角色，带 inter_session 来源）。"""
    provenance = message.get("provenance")
    forwarded = isinstance(provenance, dict) and provenance.get("kind") == "inter_session"
    return message.get("role") == "user" or forwarded


def fetch_question(session_key: str) -> str:
    ok, history = gateway_call("chat.history", {"sessionKey": session_key, "limit": 40})
    if not ok:
        die(f"读不到这个对话的记录：{history}")
    texts = [message_text(m).strip() for m in history.get("messages", []) if is_question(m)]
    texts = [t for t in texts if t]
    if not texts:
        die("这个对话里没找到你的问题")
    return with_attachments(texts[-1])


def with_attachments(text: str) -> str:
    """消息引用了附件、正文里又没有附件内容时，把文本附件接在问题后面。"""
    if "<file " in text:
        return text
    root = INBOUND.resolve()
    extra = []
    for name in dict.fromkeys(MEDIA_RE.findall(text)):
        path = (INBOUND / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        if path.suffix.lower() in TEXT_SUFFIXES:
            body = path.read_text(encoding="utf-8", errors="replace")
            if len(body) > MAX_ATTACHMENT_CHARS:
                body = body[:MAX_ATTACHMENT_CHARS] + "\n…（附件太长，后面省略）"
            extra.append(f"【附件 {name}】\n{body}")
        else:
            extra.append(f"【附件 {name}】（不是文本文件，讨论者看不到内容）")
    return text + ("\n\n" + "\n\n".join(extra) if extra else "")


def new_run(question: str, settings: dict, rounds: int | None = None, session_key: str | None = None) -> Path:
    rounds = settings["rounds"] if rounds is None else rounds
    try:
        selected_seats = topic_selection.validate(settings["seats"], rounds)
    except ValueError as exc:
        die(str(exc))
    if not question.strip():
        die("问题是空的")
    stamp = datetime.now(ZoneInfo(settings["timezone"])).strftime("%Y%m%d-%H%M%S")
    run = RUNS / f"{stamp}-{secrets.token_hex(2)}"
    run.mkdir(parents=True)
    (run / "question.md").write_text(question.strip() + "\n", encoding="utf-8")
    save_run(run, {
        "id": run.name, "created_at": now_utc(), "session_key": session_key, "status": "created",
        "seats": selected_seats, "rounds": rounds, "hang_guard_seconds": settings["hang_guard_seconds"],
        "topic_selection": settings.get("topic_selection"),
        "language": settings["language"], "reference_note": settings["reference_note"],
        "constraints": length.extract_constraint(question), "generation_status": "pending",
        "delivery": {"status": "pending" if session_key else "not_required", "parts": []},
        "stance_check": settings["stance_check"], "state": {}, "stance": {}, "finished_at": None,
    })
    return run


# ---------- 答案与提示词 ----------

def render(name: str, values: dict) -> str:
    template = read(TEMPLATES / name)
    # 单遍替换：问题和答案里即使有 {XXX} 也不会被再次替换。
    return re.sub(r"\{([A-Z_]+)\}", lambda m: values.get(m.group(1), m.group(0)), template).rstrip() + "\n"


def parse_answer(text: str) -> dict[str, str]:
    """按「结论 / 完整回答 / 本轮修改」切分；其他二级标题算作所在小节的内容，代码块里的 # 不算标题。"""
    parts: dict[str, list[str]] = {name: [] for name in SECTIONS}
    current, in_fence = None, False
    for line in text.splitlines():
        if not in_fence:
            m = H2_RE.match(line)
            if m and m.group(1).strip() in SECTIONS:
                current = m.group(1).strip()
                continue
        if FENCE_RE.match(line):
            in_fence = not in_fence
        if current:
            parts[current].append(line)
    out = {name: "\n".join(lines).strip() for name, lines in parts.items()}
    if not out["结论"] and not out["完整回答"]:
        out["完整回答"] = text.strip()
    return out


def forward_text(text: str) -> str:
    """转发和展示用：只留结论和完整回答，去掉过程性的「本轮修改」。"""
    p = parse_answer(text)
    blocks = [f"## {name}\n\n{p[name]}" for name in ("结论", "完整回答") if p[name]]
    return "\n\n".join(blocks)


def conclusion_of(text: str, limit: int = 300) -> str:
    p = parse_answer(text)
    flat = " ".join((p["结论"] or p["完整回答"]).split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def demote(text: str) -> str:
    """标题全部降一级，嵌进汇总时层级不乱。"""
    out, in_fence = [], False
    for line in text.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
        elif not in_fence and re.match(r"^#{1,5}\s", line):
            line = "#" + line
        out.append(line)
    return "\n".join(out)


def refs_block(texts: list[str]) -> str:
    return "\n\n".join(f"【参考 {i}】\n{text}" for i, text in enumerate(texts, 1))


# ---------- 一轮 ----------

def answer_file(run: Path, n: int, seat: str) -> Path:
    return run / f"r{n}" / f"{seat}.md"


def active_seats(data: dict, n: int) -> list[str]:
    if n == 1:
        return list(data["seats"])
    prev = data["state"].get(str(n - 1), {})
    return [s for s in data["seats"] if prev.get(s, {}).get("ok")]


def final_rounds(data: dict) -> dict[str, int]:
    """每位最后一份成功答案所在的轮次。"""
    latest = {}
    for n in range(1, data["rounds"] + 1):
        for seat, st in data["state"].get(str(n), {}).items():
            if st.get("ok"):
                latest[seat] = n
    return {s: latest[s] for s in data["seats"] if s in latest}


def run_jobs(run: Path, data: dict, jobs: dict[str, Path], record) -> None:
    if not jobs:
        return
    timeout = int(data["hang_guard_seconds"]) or 172_800
    with cf.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {pool.submit(ask_seat, data["seats"][seat], task, timeout): seat for seat, task in jobs.items()}
        for future in cf.as_completed(futures):
            seat = futures[future]
            try:
                result = future.result()
            except Exception as exc:  # 单个线程出意外，不拖垮整场
                result = {"ok": False, "text": "", "model": None, "seconds": 0, "attempts": 1, "error": f"脚本错误：{exc}"}
            _check_cancel(run)
            record(seat, result)
            save_run(run, data)


def run_round(run: Path, data: dict, n: int) -> None:
    seats = active_seats(data, n)
    question = read(run / "question.md").strip()
    state = data["state"].setdefault(str(n), {})
    jobs = {}
    for seat in seats:
        if seat in state:
            # Even a failed response can represent a billed request.
            if state[seat].get("ok") and not answer_file(run, n, seat).is_file():
                raise RuntimeError(f"第{n}轮 {seat} 已完成的答案文件缺失，不重新调用")
            continue
        values = {"QUESTION": question, "LANG": data["language"], "ROUND": str(n), "ROUNDS": str(data["rounds"])}
        refs: list[str] = []
        if n == 1:
            prompt = render("round1.md", values)
        else:
            refs = [s for s in seats if s != seat]
            random.shuffle(refs)
            prompt = render("revise.md", {
                **values,
                "OWN": forward_text(read(answer_file(run, n - 1, seat))),
                "NOTE": data["reference_note"],
                "REFS": refs_block([forward_text(read(answer_file(run, n - 1, r))) for r in refs]),
                "LAST_NOTE": "这是最后一轮，你这次的答案就是你的最终答案。" if n == data["rounds"] else "",
            })
        constraints = data.get("constraints", length.extract_constraint(question))
        prompt += "\n" + length.DESCRIPTION + "\n"
        if constraints:
            prompt += "明确约束：" + json.dumps(constraints, ensure_ascii=False) + "\n"
            if n > 1:
                prompt += "上一版完整回答计数：" + length.feedback(parse_answer(read(answer_file(run, n-1, seat)))["完整回答"], constraints) + "\n"
        task = run / "tasks" / f"r{n}-{seat}.md"
        task.parent.mkdir(exist_ok=True)
        task.write_text(prompt, encoding="utf-8")
        state[seat] = {"ok": False, "refs": refs}
        jobs[seat] = task
    save_run(run, data)

    def record(seat: str, result: dict) -> None:
        state[seat].update(ok=result["ok"], seconds=result["seconds"], attempts=result["attempts"],
                           model=result["model"], requested_model=data["seats"][seat], error=result["error"], finished_at=now_utc())
        if result["ok"]:
            path = answer_file(run, n, seat)
            path.parent.mkdir(exist_ok=True)
            path.write_text(result["text"].rstrip() + "\n", encoding="utf-8")
            state[seat]["answer_count"] = {"version":length.VERSION,"metric":"mixed","count":length.count_text(parse_answer(result["text"])["完整回答"])}
            state[seat]["length"] = length.measure(parse_answer(result["text"])["完整回答"], data.get("constraints", []))
        status = "完成" if result["ok"] else f"未完成：{result['error']}"
        log(run, f"第{n}轮 {seat}：{status}（{result['seconds']} 秒，第 {result['attempts']} 次）")

    run_jobs(run, data, jobs, record)


# ---------- 表态与共识 ----------

def stance_of(head: str) -> str:
    return {"同意": "agree", "部分同意": "partial", "不同意": "disagree", "无法判断": "unable"}.get(head.strip(), "unknown")


def parse_stance(text: str, refs: list[str]) -> dict[str, dict]:
    """Strict JSON schema. Legacy lines are retained as unknown, never inferred."""
    unknown = lambda why: {"stance": "unknown", "reason": why, "differences": [], "style": []}
    views = {r: unknown("缺项或格式未确认") for r in refs}
    try:
        def unique_object(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("duplicate JSON key")
                obj[key] = value
            return obj
        rows = json.loads(text, object_pairs_hook=unique_object)
    except (ValueError, TypeError):
        return views
    if not isinstance(rows, list):
        return views
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("reference")) is not int:
            continue
        idx = row["reference"] - 1
        if not 0 <= idx < len(refs):
            # An unrecognized target makes ownership of the response uncertain.
            return {r: unknown("参考归属未确认") for r in refs}
        target = refs[idx]
        if target in seen:
            views[target] = unknown("重复或矛盾表态")
            continue
        seen.add(target)
        stance = stance_of(row.get("status", "") if isinstance(row.get("status"), str) else "")
        diffs, style, reason = row.get("differences"), row.get("style"), row.get("reason")
        valid = (isinstance(diffs, list) and len(diffs) <= 3 and isinstance(style, list)
                 and all(isinstance(x, str) for x in style) and isinstance(reason, str) and bool(reason.strip()))
        if valid:
            valid = all(isinstance(d, dict) and d.get("category") in {"结论", "关键条件/依据", "非关键细节"}
                        and isinstance(d.get("detail"), str) and bool(d["detail"].strip()) for d in diffs)
        if valid and stance == "agree" and any(d["category"] in {"结论", "关键条件/依据"} for d in diffs):
            valid = False
        if valid and stance == "partial" and (any(d["category"] == "结论" for d in diffs) or not any(d["category"] == "关键条件/依据" for d in diffs)):
            valid = False
        if valid and stance == "disagree" and not any(d["category"] == "结论" for d in diffs):
            valid = False
        views[target] = ({"stance": stance, "reason": reason, "differences": diffs, "style": style}
                         if valid and stance != "unknown" else unknown("未知或矛盾字段"))
    return views


def identity_confirmed(data: dict, seat: str) -> bool:
    st = data.get("stance", {}).get(seat, {})
    finals = final_rounds(data) if "rounds" in data and "state" in data and "seats" in data else {}
    answer = data.get("state", {}).get(str(finals.get(seat)), {}).get(seat, {})
    requested = data.get("seats", {}).get(seat)
    actual, final_actual = st.get("model"), answer.get("model")
    # Only explicit exact identities; no short-name/provider inference.
    aliases = data.get("model_aliases", {})
    canonical = lambda m: aliases.get(m, m) if m else None
    return bool(st.get("ok") and requested and actual and final_actual
                and canonical(actual) == canonical(requested) == canonical(final_actual))


def run_stance(run: Path, data: dict) -> None:
    finals = final_rounds(data)
    if len(finals) < 2 or not data.get("stance_check", True):
        return
    question = read(run / "question.md").strip()
    jobs = {}
    for seat, n in finals.items():
        if data["stance"].get(seat, {}).get("done"):
            continue
        refs = [s for s in finals if s != seat]
        random.shuffle(refs)
        prompt = render("stance.md", {
            "QUESTION": question, "LANG": data["language"],
            "OWN": forward_text(read(answer_file(run, n, seat))),
            "REFS": refs_block([forward_text(read(answer_file(run, finals[r], r))) for r in refs]),
            "COUNT": cn(len(refs)),
            "LINES": json.dumps([{"reference": i, "status": "同意", "reason": "具体判断依据", "differences": [], "style": []} for i in range(1, len(refs)+1)], ensure_ascii=False),
        })
        task = run / "tasks" / f"stance-{seat}.md"
        task.parent.mkdir(exist_ok=True)
        task.write_text(prompt, encoding="utf-8")
        data["stance"][seat] = {"done": False, "refs": refs}
        jobs[seat] = task
    save_run(run, data)

    def record(seat: str, result: dict) -> None:
        st = data["stance"][seat]
        st.update(done=True, ok=result["ok"], seconds=result["seconds"], attempts=result["attempts"],
                  error=result["error"], requested_model=data["seats"][seat], model=result["model"])
        if result["ok"]:
            (run / "stance").mkdir(exist_ok=True)
            (run / "stance" / f"{seat}.md").write_text(result["text"].rstrip() + "\n", encoding="utf-8")
            st["views"] = parse_stance(result["text"], st["refs"])
        log(run, f"表态 {seat}：{'完成' if result['ok'] else '未完成：' + str(result['error'])}")

    run_jobs(run, data, jobs, record)


def views_of(data: dict, seats: list[str]) -> dict[str, dict]:
    return {s: (data.get("stance", {}).get(s, {}).get("views", {}) if identity_confirmed(data, s)
                else {t: {"stance": "unknown", "reason": "原模型身份或历史表态格式未确认"} for t in seats if t != s}) for s in seats}


def pair_status(views: dict, x: str, y: str) -> str:
    a = views.get(x, {}).get(y, {}).get("stance", "unknown")
    b = views.get(y, {}).get(x, {}).get("stance", "unknown")
    if "disagree" in (a, b):
        return "分歧"
    if a == b == "agree":
        return "一致"
    if "unknown" in (a, b) or "unable" in (a, b):
        return "未表态"
    return "部分一致"


def cn(n: int) -> str:
    """小整数的中文写法：两、三……三十，用于“N方一致”“N条表态”。"""
    digits = "零一二三四五六七八九"
    if n == 2:
        return "两"
    if n < 10:
        return digits[n]
    tens, ones = divmod(n, 10)
    return ("十" if tens == 1 else digits[tens] + "十") + (digits[ones] if ones else "")


def agreeing_groups(seats: list[str], status: dict) -> list[list[str]]:
    """两两表态都是“一致”的最大组（三位及以上），按席位顺序。最多六位，直接枚举。"""
    agree = lambda x, y: status.get((x, y), status.get((y, x))) == "一致"
    groups: list[list[str]] = []
    for size in range(len(seats), 2, -1):
        for combo in itertools.combinations(seats, size):
            if all(agree(x, y) for i, x in enumerate(combo) for y in combo[i + 1:]) and not any(set(combo) <= set(g) for g in groups):
                groups.append(list(combo))
    return groups


def consensus_lines(data: dict, finals: dict) -> list[str]:
    seats = list(finals)
    if len(seats) < 2:
        return ["只有一份最终答案，没有可比的共识。"]
    views = views_of(data, seats)
    if not any(views.values()):
        return ["没有拿到表态结果，请直接对照上面的结论。"]
    pairs = [(x, y) for i, x in enumerate(seats) for y in seats[i + 1:]]
    status = {p: pair_status(views, *p) for p in pairs}
    if len(seats) == 2:
        names = {"一致": "双方一致", "部分一致": "双方部分一致", "分歧": "双方有分歧", "未表态": "有一方没有表态"}
        return [f"**{names[status[pairs[0]]]}**（{pairs[0][0]} 与 {pairs[0][1]}）"]
    if len(seats) == len(data.get("seats", seats)) and all(v == "一致" for v in status.values()):
        n = len(seats)
        return [f"**{cn(n)}方一致**：{cn(n * (n - 1))}条有向表态均明确认可所评结论和关键条件。"]
    lines, covered = [], set()
    for group in agreeing_groups(seats, status):
        lines.append(f"- **{cn(len(group))}方一致**：" + "、".join(group))
        covered |= {(x, y) for i, x in enumerate(group) for y in group[i + 1:]}
    for label, key in (("两方一致", "一致"), ("部分一致", "部分一致"), ("有分歧", "分歧"), ("未表态", "未表态")):
        group = [f"{x} 与 {y}" for (x, y), v in status.items() if v == key and (x, y) not in covered]
        if group:
            lines.append(f"- **{label}**：" + "；".join(group))
    return lines


def stance_table(data: dict, finals: dict) -> list[str]:
    seats = list(finals)
    views = views_of(data, seats)
    if len(seats) < 2 or not any(views.values()):
        return []
    rows = ["| 表态 | " + " | ".join(f"对 {s}" for s in seats) + " |", "|---|" + "---|" * len(seats)]
    for x in seats:
        cells = ["—" if x == y else STANCE_ZH[views[x].get(y, {}).get("stance", "unknown")] for y in seats]
        rows.append(f"| {x} 认为 | " + " | ".join(cells) + " |")
    return rows


def stance_reasons(data: dict, finals: dict) -> list[str]:
    seats = list(finals)
    views = views_of(data, seats)
    out = []
    for x in seats:
        for y in seats:
            v = views[x].get(y)
            if x != y and v:
                out.append(f"- {x} → {y}：{STANCE_ZH[v['stance']]}。{v['reason']}" + ("；实质分歧：" + json.dumps(v["differences"], ensure_ascii=False) if v.get("differences") else "") + ("；表达问题：" + "；".join(v["style"]) if v.get("style") else ""))
    return out


# ---------- 汇总与交付 ----------

def changes_lines(run: Path, data: dict) -> list[str]:
    lines = []
    for seat in data["seats"]:
        items = []
        for n in range(1, data["rounds"] + 1):
            if not data["state"].get(str(n), {}).get(seat, {}).get("ok"):
                continue
            if n == 1:
                lines.append(f"- **{seat} 首轮结论**：{conclusion_of(read(answer_file(run, n, seat)))}（独立作答，不自动认证首轮一致）")
                continue
            change = " ".join(parse_answer(read(answer_file(run, n, seat)))["本轮修改"].split())
            if change:
                items.append(f"  - 第 {n} 轮：{change[:200]}{'…' if len(change) > 200 else ''}")
        if items:
            lines += [f"- **{seat}**", *items]
    return lines


def incidents(data: dict) -> list[str]:
    notes = []
    for n in range(1, data["rounds"] + 1):
        for seat, st in data["state"].get(str(n), {}).items():
            if "finished_at" not in st:
                continue
            if st["ok"] and st.get("attempts", 1) > 1:
                notes.append(f"第{n}轮 {seat} 重试一次后完成")
            if not st["ok"]:
                notes.append(f"第{n}轮 {seat} 未完成（{st.get('error')}），之后不再参加")
            actual = st.get("model")
            if not actual:
                notes.append(f"第{n}轮 {seat} 实际模型未记录，身份未确认")
            elif actual != data["seats"][seat]:
                notes.append(f"第{n}轮 {seat} 请求 {data['seats'][seat]}，实际 {actual}")
    for seat, st in data.get("stance", {}).items():
        if st.get("done") and not st.get("ok"):
            notes.append(f"{seat} 表态未完成（{st.get('error')}）")
        if st.get("done") and (not st.get("model") or st.get("model") != data["seats"].get(seat)):
            notes.append(f"{seat} 表态请求 {st.get('requested_model') or data['seats'].get(seat)}；实际 {st.get('model') or '未记录，身份未确认'}")
    return notes


def build_report(run: Path, data: dict) -> dict:
    finals = final_rounds(data)
    seats = data["seats"]
    question = read(run / "question.md").strip()
    flat = " ".join(question.split())
    done = max((n for n in range(1, data["rounds"] + 1)
                if any(st.get("ok") for st in data["state"].get(str(n), {}).values())), default=0)
    lines = [f"**Roundtable Lite**：{lineup(seats)}｜完成 {done}/{data['rounds']} 轮｜用时约 "
             f"{minutes_since(data['created_at'])} 分钟", "",
             f"**问题**：{flat if len(flat) <= 80 else flat[:80] + '…'}", "", "## 各方结论", ""]
    for seat, n in finals.items():
        lines.append(f"- **{seat}**（{short(seats[seat])}）：{conclusion_of(read(answer_file(run, n, seat)))}")
    lines += ["", "## 共识与分歧", "", "这是模型间的表态统计，不是事实正确性认证。身份未知/不一致或旧格式表态未确认。", ""]
    lines += consensus_lines(data, finals)
    table = stance_table(data, finals)
    if table:
        lines += ["", *table]
    reasons = stance_reasons(data, finals)
    if reasons:
        lines += ["", "<details>", "<summary>各方表态理由</summary>", "", *reasons, "", "</details>"]
    changes = changes_lines(run, data)
    if changes:
        lines += ["", "<details>", "<summary>讨论中的变化（各方自述）</summary>", "", *changes, "", "</details>"]
    title = "三份最终答案" if len(finals) == 3 else f"{len(finals)} 份最终答案"
    answers = [f"<details>\n<summary>答案 {seat} · {short(seats[seat])}（第{n}轮终稿）</summary>\n\n"
               f"{demote(forward_text(read(answer_file(run, n, seat))))}\n\n</details>" for seat, n in finals.items()]
    notes = incidents(data)
    for seat, n in finals.items():
        note = length.feedback(parse_answer(read(answer_file(run, n, seat)))["完整回答"], data.get("constraints", []))
        if note:
            notes.append(f"{seat} 终稿字数：{note}（不另加调用，未满足照实保留）")
    footer = ("运行情况：" + ("；".join(notes) if notes else "各方都完成，没有重试、缺席或模型回退")
              + f"\n\n完整记录：`{RUNS.relative_to(WORKSPACE)}/{data['id']}/final.md`")
    report = {"summary": "\n".join(lines), "title": title, "answers": answers, "footer": footer}
    reply = "\n\n".join([report["summary"], f"## {title}", *answers, footer])
    (run / "reply.md").write_text(reply + "\n", encoding="utf-8")
    (run / "final.md").write_text(f"# Roundtable Lite · {data['id']}\n\n## 问题\n\n{demote(question)}\n\n{reply}\n",
                                  encoding="utf-8")
    return report


def truncate_bytes(text: str, limit: int) -> str:
    return text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")


def delivery_parts(report: dict) -> list[str]:
    whole = "\n\n".join([report["summary"], f"## {report['title']}", *report["answers"], report["footer"]])
    if len(whole.encode("utf-8")) <= MAX_INJECT_BYTES:
        return [whole]
    parts = [report["summary"] + "\n\n" + report["footer"]]
    parts.extend(report["answers"])
    # Split without losing content; every persisted part is below the transport bound.
    result = []
    for part in parts:
        while len(part.encode("utf-8")) > MAX_INJECT_BYTES:
            chunk = truncate_bytes(part, MAX_INJECT_BYTES)
            result.append(chunk)
            part = part[len(chunk):]
        if part:
            result.append(part)
    return result


def deliver(session_key: str, report: dict) -> bool:
    """Compatibility API; durable delivery uses deliver_saved below."""
    return all([inject_message(session_key, p, attempts=1) for p in delivery_parts(report)])


def send_part(session_key: str, text: str) -> tuple[str, object]:
    ok, receipt = gateway_call("chat.inject", {"sessionKey": session_key, "message": text})
    if ok and isinstance(receipt, dict) and (receipt.get("ok") is True or receipt.get("messageId")) and receipt.get("error") is None and receipt.get("ok") is not False:
        return "confirmed", receipt
    # Timeout, malformed/empty success and transport errors may have committed.
    if not ok and isinstance(receipt, dict) and receipt.get("definitely_not_sent") is True:
        return "failed", receipt
    return "unknown", receipt


def deliver_saved(run: Path, data: dict) -> bool:
    # Serialize resend and initial dispatch; refresh persisted receipts under lock.
    with (run / "delivery.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fresh = load_run(run)
        result = _deliver_saved(run, fresh)
        data.clear()
        data.update(fresh)
        return result


def _deliver_saved(run: Path, data: dict) -> bool:
    delivery = data.get("delivery")
    if not delivery or delivery.get("status") == "legacy_unknown":
        return False  # Historical done is not evidence of delivery or permission to duplicate.
    if not data.get("session_key"):
        delivery["status"] = "not_required"
        save_run(run, data)
        return True
    for part in delivery.get("parts", []):
        if part["status"] not in {"pending", "failed"}:
            continue
        part["status"] = "unknown"  # Persist before dispatch: process death is ambiguous.
        save_run(run, data)
        try:
            status, receipt = send_part(data["session_key"], part["text"])
        except Exception as exc:
            status, receipt = "unknown", str(exc)
        part.update(status=status, receipt=receipt, attempted_at=now_utc())
        save_run(run, data)
    states = [p["status"] for p in delivery.get("parts", [])]
    delivery["status"] = ("confirmed" if states and all(s == "confirmed" for s in states)
                          else "unknown" if "unknown" in states else "failed" if "failed" in states else "pending")
    save_run(run, data)
    return delivery["status"] == "confirmed"


def cmd_resend(a) -> None:
    if getattr(a, "session_key", None):
        matches = [(r, d) for r, d in all_runs() if d.get("session_key") == a.session_key]
        if not matches:
            die("本对话没有可补发的场次")
        run, data = matches[-1]
    else:
        run = Path(a.run).resolve()
        data = load_run(run)
    if data.get("status") != "done":
        die("尚未生成完成；补发不会调用模型")
    deliver_saved(run, data)
    print(describe(run, data))
    if data.get("delivery", {}).get("status", "legacy_unknown") in {"unknown", "legacy_unknown"}:
        print("送达状态未知/历史未记录；没有可查询回执或幂等接口，未盲目重发未知片段，无法保证重复发送不会发生。结果在 reply.md。")


def round_marks(data: dict, n: int) -> str:
    st = data["state"].get(str(n), {})
    return " ".join(f"{s} {'✓' if st[s].get('ok') else '✗'}" for s in data["seats"] if s in st)


def run_all(run: Path) -> dict:
    with (run / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("本场已有执行进程，不重复运行")
            return load_run(run)
        try:
            return _run_all(run)
        except _Cancelled:
            return _cancel_run(run)


def _run_all(run: Path) -> dict:
    data = load_run(run)
    if data.get("status") in ("done", "failed", "cancelled"):
        print(describe(run, data))
        return data
    # Both answer and stance requests are written before submission. A crash
    # in that window leaves no evidence that replay would be safe.
    if (any(not st.get("ok") and not st.get("finished_at")
            for row in data["state"].values() for st in row.values())
            or any(not st.get("done") for st in data["stance"].values())):
        data.update(status="failed", generation_status="unknown", finished_at=now_utc(),
                    error="上次调用结果不明，请先核对宿主回执；未重新调用模型")
        save_run(run, data)
        print(describe(run, data))
        return data
    key = data.get("session_key")
    data.update(status="running", generation_status="running", runner_pid=os.getpid())
    save_run(run, data)
    try:
        total = data["rounds"]
        for n in range(1, total + 1):
            if n > 1 and len(active_seats(data, n)) < 2:
                log(run, f"只剩 {len(active_seats(data, n))} 位，不再互看")
                break
            started = time.monotonic()
            _check_cancel(run)
            run_round(run, data, n)
            _check_cancel(run)
            more = n < total and len(active_seats(data, n + 1)) >= 2
            nxt = (f"开始第 {n + 1} 轮" if more
                   else "正在请各方互相表态" if data.get("stance_check", True) and len(final_rounds(data)) >= 2
                   else "正在整理结果")
            if key:
                inject_message(key, f"Roundtable Lite · 第 {n}/{total} 轮完成（{round_marks(data, n)}，"
                                    f"{round(time.monotonic() - started)} 秒），{nxt}…", attempts=1)
            if not more:
                break
        if not final_rounds(data):
            raise RuntimeError("所有讨论者第 1 轮都没有完成")
        _check_cancel(run)
        run_stance(run, data)
        _check_cancel(run)
        report = build_report(run, data)
        data.update(status="done", generation_status="done", finished_at=now_utc())
        delivery = data.setdefault("delivery", {"status": "pending" if key else "not_required", "parts": []})
        delivery["parts"] = [{"index": i, "text": text, "status": "pending"} for i, text in enumerate(delivery_parts(report))] if key else []
        save_run(run, data)
    except _Cancelled:
        raise
    except Exception as exc:
        _check_cancel(run)
        data.update(status="failed", generation_status="failed", error=str(exc)[:300], finished_at=now_utc())
        save_run(run, data)
        log(run, f"出错：{exc}")
        if key:
            _check_cancel(run)
            inject_message(key, f"Roundtable Lite 没能完成：{exc}。记录在 `{RUNS.relative_to(WORKSPACE)}/{data['id']}/`。")
        raise
    log(run, "完成")
    _check_cancel(run)
    if key and not deliver_saved(run, data):
        log(run, "结果没能贴回对话，见 reply.md")
    return data


# ---------- 后台运行、进度、停止 ----------

def launch(run: Path) -> None:
    """用 systemd 用户单元在后台跑，独立于发起它的进程；不可用时退回到脱离会话的子进程。"""
    data = load_run(run)
    cmd = [sys.executable, "-I", str(SCRIPT), "run", str(run)]
    if shutil.which("systemd-run"):
        unit = f"rtl-{data['id']}"
        data["unit"] = unit
        save_run(run, data)  # 先写好单元名再启动，避免和后台进程同时写 run.json
        env = [f"--setenv=PATH={child_env()['PATH']}", f"--setenv=HOME={Path.home()}"]
        if os.environ.get("OPENCLAW_SHELL"):  # 保留 OpenClaw 的 exec 标记，后台进程受同样的归属规则约束
            env.append(f"--setenv=OPENCLAW_SHELL={os.environ['OPENCLAW_SHELL']}")
        proc = subprocess.run(["systemd-run", "--user", "--collect", "--quiet", f"--unit={unit}",
                               f"--working-directory={WORKSPACE}", *env, *cmd], capture_output=True, text=True)
        if proc.returncode == 0:
            return
        # An unsuccessful launcher receipt can arrive after the service has
        # started. Never overwrite that worker's progress with stale state.
        with (run / "state.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = load_run(run)
            if data.get("status") != "created":
                return
            data["unit"] = None
            _write_locked(run, data)
    with (run / "log.txt").open("a", encoding="utf-8") as fh:
        child = subprocess.Popen(cmd, cwd=WORKSPACE, stdout=fh, stderr=fh, stdin=subprocess.DEVNULL,
                                 start_new_session=True, env=child_env())
    (run / "pid").write_text(str(child.pid), encoding="utf-8")


def all_runs() -> list[tuple[Path, dict]]:
    out = []
    for f in sorted(RUNS.glob("*/run.json")) if RUNS.exists() else []:
        try:
            out.append((f.parent, json.loads(read(f))))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def is_alive(run: Path, data: dict) -> bool:
    return run_state.lite_alive(run, data)


def describe(run: Path, data: dict) -> str:
    status = data.get("status")
    if status == "done":
        state = data.get("delivery", {}).get("status", "legacy_unknown")
        label = {"confirmed": "结果已确认发回对话", "not_required": "终端 ask 仅落盘，不要求发回对话", "pending": "结果已落盘，待发送", "failed": "结果已落盘，投递失败，可只补发", "unknown": "结果已落盘，尚未确认送达（未知片段不自动重发）", "legacy_unknown": "结果已落盘，历史未记录送达状态"}.get(state, "送达状态未知")
        parts = data.get("delivery", {}).get("parts", [])
        if parts:
            label += f"（片段确认 {sum(p.get('status') == 'confirmed' for p in parts)}/{len(parts)}）"
        return f"场次 {data['id']} 已完成生成；{label}。"
    if status == "failed":
        return f"场次 {data['id']} 没能完成：{data.get('error')}"
    if status == "cancelled":
        return f"场次 {data['id']} 已停止。"
    closed = [n for n in range(1, data["rounds"] + 1)
              if data["state"].get(str(n)) and all("finished_at" in st for st in data["state"][str(n)].values())]
    if not is_alive(run, data):
        return f"场次 {data['id']} 中断了：后台进程已经退出，完成到第 {max(closed, default=0)} 轮。"
    stage = (f"第 {len(closed) + 1}/{data['rounds']} 轮" if len(closed) < data["rounds"] else "各方表态")
    return f"场次 {data['id']} 正在进行：{stage}，已用 {minutes_since(data['created_at'])} 分钟。"


def cmd_start(a) -> None:
    key = a.session_key
    if not SESSION_KEY_RE.fullmatch(key):
        die(f"session key 格式不对：{key}")
    busy = [d["id"] for r, d in all_runs()
            if d.get("session_key") == key and d.get("status") in ("created", "running") and is_alive(r, d)]
    if busy:  # 同一对话同时跑两场，进度会混在一起
        die(f"这个对话里已有一场讨论在进行（场次 {busy[-1]}）。等它发完结果或说“停止”后再提新问题，也可以开一个新对话来问。")
    settings = selected_settings(a, key)
    run = new_run(fetch_question(key), settings, settings["rounds"], key)
    launch(run)
    data = load_run(run)
    rounds = data["rounds"]
    print(f"已开始 Roundtable Lite：{lineup(data['seats'])}，共 {rounds} 轮。简单问题几分钟，需要长答案的问题可能要二三十分钟；"
          f"进度和结果会直接发到这里。（场次 {data['id']}）")


def selected_settings(a, key=None):
    settings = load_settings()
    try:
        selected = topic_selection.load_selection(WORKSPACE, topic_selection.AGENT_ID, key)
        seats, rounds = topic_selection.resolve(settings, selected, getattr(a, "seats", None), getattr(a, "model", None), a.rounds)
    except (ValueError, OSError) as exc:
        die(str(exc))
    return {**settings, "seats": seats, "rounds": rounds, "topic_selection": selected}


def cmd_ask(a) -> None:
    settings = selected_settings(a, getattr(a, "session_key", None))
    run = new_run(a.question, settings, settings["rounds"])
    run_all(run)
    print(read(run / "reply.md"))


def cmd_run(a) -> None:
    global _stop_requested

    def request_stop(signum, frame):
        global _stop_requested
        _stop_requested = True

    previous = signal.signal(signal.SIGTERM, request_stop)
    try:
        run_all(Path(a.run).resolve())
    finally:
        signal.signal(signal.SIGTERM, previous)
        _stop_requested = False


def cmd_status(a) -> None:
    runs = all_runs()
    if a.session_key:
        runs = [(r, d) for r, d in runs if d.get("session_key") == a.session_key.strip()]
        if not runs:
            print("这个对话里还没有开过 Roundtable Lite。")
            return
        print(describe(*runs[-1]))
        return
    active = [(r, d) for r, d in runs if d.get("status") in ("created", "running")]
    print("\n".join(describe(r, d) for r, d in active) if active else "没有正在进行的场次。")


def cmd_cancel(a) -> None:
    key = a.session_key.strip()
    targets = [(r, d) for r, d in all_runs() if d.get("session_key") == key and d.get("status") in ("created", "running")]
    if not targets:
        print("这个对话里没有正在进行的 Roundtable Lite。")
        return
    stopped = []
    for run, _ in targets:
        data = _cancel_run(run)  # Persist before signalling, including on unit stop failure.
        if data.get("status") != "cancelled":
            continue
        stopped.append(run.name)
        try:
            if data.get("unit") == f"rtl-{run.name}":
                subprocess.run(["systemctl", "--user", "stop", "--", data["unit"]], capture_output=True, timeout=30)
            elif (run / "pid").is_file():
                pid = int(read(run / "pid"))
                # A stale PID is not authority to kill an unrelated process group.
                if pid > 1 and os.getpgid(pid) == pid:
                    argv = Path(f"/proc/{pid}/cmdline").read_bytes().rstrip(b"\0").split(b"\0")
                    if argv[-3:] == [os.fsencode(SCRIPT), b"run", os.fsencode(run)]:
                        os.killpg(pid, signal.SIGTERM)
        except (OSError, ValueError, OverflowError, subprocess.TimeoutExpired):
            pass  # The worker also checks the durable cancellation marker.
    if stopped:
        print("已停止：" + "、".join(stopped) + "。在途调用是否已结束需以宿主回执为准。")
    else:
        print("场次已结束。")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="rtl.py", description="Roundtable Lite：固定脚本主持的三AI圆桌")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("start", help="取对话里最新的用户消息作为问题，后台开一场，结果贴回该对话")
    s.add_argument("--session-key", required=True)
    s.add_argument("--rounds", type=int)
    s.add_argument("--seats")
    s.add_argument("--model", action="append")
    s.set_defaults(func=cmd_start)

    s = sub.add_parser("ask", help="在终端前台跑一场并打印结果")
    s.add_argument("question")
    s.add_argument("--rounds", type=int)
    s.add_argument("--session-key")
    s.add_argument("--seats")
    s.add_argument("--model", action="append")
    s.set_defaults(func=cmd_ask)

    s = sub.add_parser("run", help="前台运行或续跑一场")
    s.add_argument("run")
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("resend", help="只补发已保存的待发/明确失败片段；零模型调用")
    group = s.add_mutually_exclusive_group(required=True)
    group.add_argument("--session-key")
    group.add_argument("--run", dest="run")
    s.set_defaults(func=cmd_resend)

    s = sub.add_parser("status", help="查看进度")
    s.add_argument("--session-key")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("cancel", help="停止该对话里正在跑的场次")
    s.add_argument("--session-key", required=True)
    s.set_defaults(func=cmd_cancel)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
