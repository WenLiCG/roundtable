#!/usr/bin/env python3
"""Roundtable 的 Plus 模式：场次记账、任务渲染、验收和终稿拼装（2–6 位讨论者）。

在工作区根目录运行：python3 -I skills/roundtable/engines/plus/scripts/rt.py <命令> ...
命令：new、round、dispatched、check、failed、digest、finish、status。各命令用法见 --help。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPT = Path(__file__).resolve()
sys.path.insert(0, str(SCRIPT.parent))
sys.path.insert(1, str(SCRIPT.parents[3] / "scripts"))  # skills/roundtable/scripts：共用模块
import length_policy as length
from markdown_fences import demote, split_sections
import topic_selection
SKILL_DIR = SCRIPT.parents[1]   # skills/roundtable/engines/plus
WORKSPACE = SCRIPT.parents[5]   # 智能体工作区根目录：话题设置与相对路径的基准
DATA = WORKSPACE / "plus"       # Plus 模式的默认设置与记录
TEMPLATES = SKILL_DIR / "templates"
SETTINGS = DATA / "settings.json"
RUNS = DATA / "runs"

PLACEHOLDER = "（待填"
R1_SECTIONS = ["结论", "完整回答", "关键依据", "不确定与前提"]
REVISE_SECTIONS = ["对其他答案的意见", "修改记录", "结论", "完整回答", "关键依据", "不确定与前提", "仍存在的分歧"]
# 这些小节只给主持整理用，不在终稿里展示：「仍存在的分歧」针对的是别人上一轮的版本，放进终稿会过时。
PROCESS_SECTIONS = {"压缩声明", "对其他答案的意见", "修改记录", "仍存在的分歧"}
VENDOR_RE = re.compile(
    r"(?<![A-Za-z])(?:claude|anthropic|chatgpt|openai|gpt-?\d*|codex|deepseek|sonnet|opus|haiku|gemini|qwen|kimi|grok)(?![A-Za-z])|深度求索", re.I)
EXIT_PENDING = 3
STATUS_ZH = {"rendered": "已渲染", "dispatched": "已派发", "accepted": "通过", "failed": "未完成"}

QUESTION_SKELETON = """# 问题

（待填：用户的原话，原样粘贴）

## 补充信息

（待填：对话里用户给过的背景、约束、偏好和附件路径；没有就写"无"）

提问日期：{date}（{tz}）
"""


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def die(msg: str, code: int = 2):
    print(f"错误：{msg}", file=sys.stderr)
    sys.exit(code)


def load_settings() -> dict:
    if not SETTINGS.exists():
        die(f"找不到设置文件 {SETTINGS}")
    return topic_selection.read_settings(SETTINGS)


def run_path(arg: str) -> Path:
    path = Path(arg)
    return (path if path.is_absolute() else Path.cwd() / path).resolve()


def load_run(run: Path) -> dict:
    if not (run / "run.json").exists():
        die(f"{run} 不是圆桌场次目录（缺 run.json）")
    return json.loads((run / "run.json").read_text(encoding="utf-8"))


def save_run(run: Path, data: dict) -> None:
    data["updated_at"] = now_utc()
    tmp = run / "run.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(run / "run.json")


def short(model: str | None) -> str:
    return (model or "未知").split("/")[-1]


def seat_focus(seat: str) -> str:
    """templates/focus.md 每行「席位｜分工名：要求」；设置里新加、没写分工的席位用通用分工。"""
    for line in (TEMPLATES / "focus.md").read_text(encoding="utf-8").splitlines():
        key, sep, text = line.partition("｜")
        if sep and key.strip() == seat:
            return text.strip()
    return "补充：补充其他人可能漏掉的角度。"


def role_name(seat: str) -> str:
    return seat_focus(seat).split("：", 1)[0]


def lineup(models: dict, full: bool = False, sep: str = " · ") -> str:
    return sep.join(f"{s} {m if full else short(m)}（{role_name(s)}）" for s, m in models.items())


def end_marker(data: dict, seat: str, n: int) -> str:
    return f"<<<END {data['id']} {seat} R{n}>>>"


# ---------- Markdown helpers ----------

def last_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1].strip("*` ") if lines else ""


def strip_end(text: str) -> str:
    lines = text.rstrip().splitlines()
    if lines and lines[-1].strip("*` ").startswith("<<<END "):
        lines = lines[:-1]
    return "\n".join(lines).rstrip()


def sections_of(path: Path) -> dict[str, str]:
    return split_sections(strip_end(path.read_text(encoding="utf-8")))


def answer_body(text: str) -> str:
    """终稿展示部分：去掉 PROCESS_SECTIONS 里的过程性小节。"""
    parts = []
    for title, body in split_sections(strip_end(text)).items():
        if title not in PROCESS_SECTIONS:
            parts.append(f"## {title}\n\n{body}".rstrip())
    return "\n\n".join(parts)


def validate_answer(path: Path, end: str, required: list[str]) -> list[str]:
    if not path.exists():
        return ["没有交付文件"]
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return ["文件为空"]
    issues = []
    if last_line(text) != end:
        issues.append("缺结束标记（没写完）")
    sections = split_sections(text)
    issues += [f"缺少「{h}」一节" for h in required if h not in sections]
    issues += [f"「{h}」一节为空" for h in ("结论", "完整回答") if h in sections and not sections[h]]
    return issues


def vendor_mentions(text: str, question: str) -> list[str]:
    allowed = {m.lower() for m in VENDOR_RE.findall(question)}
    return sorted({m for m in VENDOR_RE.findall(text) if m.lower() not in allowed})


# ---------- run state helpers ----------

def round_state(data: dict, n: int) -> dict:
    return data["state"].get(str(n), {})


def closed(rs: dict) -> bool:
    return bool(rs) and all(st["status"] in ("accepted", "failed") for st in rs.values())


def active_seats(data: dict, n: int) -> list[str]:
    if n == 1:
        return list(data["seats"])
    prev = round_state(data, n - 1)
    return [s for s in data["seats"] if prev.get(s, {}).get("status") == "accepted"]


def latest_answers(data: dict) -> dict[str, int]:
    """每席最后一份通过验收的答案所在轮次。"""
    latest = {}
    for n in range(1, data["rounds"] + 1):
        for seat, st in round_state(data, n).items():
            if st["status"] == "accepted":
                latest[seat] = n
    return {s: latest[s] for s in data["seats"] if s in latest}


def done_rounds(data: dict) -> int:
    done = 0
    for n in range(1, data["rounds"] + 1):
        rs = round_state(data, n)
        if closed(rs) and any(st["status"] == "accepted" for st in rs.values()):
            done = n
        else:
            break
    return done


def incidents(data: dict) -> list[str]:
    notes = []
    for n in range(1, data["rounds"] + 1):
        for seat, st in round_state(data, n).items():
            if st["attempt"] > 1:
                notes.append(f"第{n}轮 {seat} 重试过一次")
            if st["status"] == "failed":
                notes.append(f"第{n}轮 {seat} 未完成：{st.get('reason') or '原因未记'}；之后不再参加")
            if st.get("length"):
                notes.append(f"第{n}轮 {seat} 计数：" + "；".join(f"{r['metric']} {r['count']}/{r['limit']} {'满足' if r['met'] else '未满足'}（{r['kind']}/{r['when']}）" for r in st["length"]))
            if st.get("compression_failure"):
                notes.append(f"第{n}轮 {seat} 压缩失败，原有实质答案已保留：{st['compression_failure']}")
            if st.get("substantive_change") and latest_answers(data).get(seat) == n:
                notes.append(f"第{n}轮 {seat}：作者末轮新修订，未经其他席复核；摘要须按当前稿重新核对")
            if st.get("fallback"):
                notes.append(f"第{n}轮 {seat} 请求 {data['seats'][seat]}，实际 {st.get('resolved')}")
    return notes


def next_step(run: Path, data: dict) -> str:
    rel = run_rel(run)
    if data.get("status") == "cancelled":
        return "本场已取消"
    if PLACEHOLDER in (run / "question.md").read_text(encoding="utf-8"):
        return f"填写 {rel}/question.md，然后运行 round {rel} 1"
    for n in range(1, data["rounds"] + 1):
        rs = round_state(data, n)
        if not rs:
            if len(active_seats(data, n)) < 2 and n > 1:
                break
            return f"round {rel} {n}"
        if any(st["status"] == "rendered" for st in rs.values()):
            return f"派发第{n}轮已渲染的任务，然后 dispatched"
        if not closed(rs):
            return f"等第{n}轮成员结束；被唤醒后运行 check {rel} {n}"
    if data.get("finished_at"):
        return "本场已完成"
    digest = run / "digest.md"
    if not digest.exists():
        return f"digest {rel}"
    if PLACEHOLDER in digest.read_text(encoding="utf-8"):
        return f"填写 {rel}/digest.md，然后运行 finish {rel}"
    return f"finish {rel}"


def run_rel(run: Path) -> str:
    try:
        return str(run.relative_to(WORKSPACE))
    except ValueError:
        return str(run)


# ---------- commands ----------

def constraints_of(data: dict) -> list:
    # Legacy runs remain unconstrained until explicitly configured; do not infer
    # limits retroactively from old question text or alter historical acceptance.
    return length.normalize_constraints(data.get("constraints", []))


def cmd_constraints(a) -> None:
    run = run_path(a.run)
    data = load_run(run)
    if data.get("state"):
        die("首轮派发前填写约束；已有场次保持原约束，必要时新开场次")
    try:
        raw = json.loads(Path(a.file).read_text(encoding="utf-8"))
        data["constraints"] = length.normalize_constraints(raw)
    except (OSError, ValueError) as exc:
        die(str(exc))
    data["constraints_status"] = "explicit"
    save_run(run, data)
    print("已保存结构化约束（[] 表示无明确可执行篇幅限制）：" + json.dumps(data["constraints"], ensure_ascii=False))


def length_rows(run: Path, data: dict, n: int, seat: str) -> list:
    path = run / f"r{n}" / f"{seat}.md"
    return length.measure(sections_of(path).get("完整回答", ""), constraints_of(data))


def acceptance_basis(run: Path, data: dict, st: dict) -> dict:
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return {"sha256": digest(run / st["out"]), "constraints": constraints_of(data),
            "version": length.VERSION,
            "original_hash": digest(run / st["compression_original"]) if st.get("compression_original") else None,
            "review": st.get("compression_review")}


def acceptance_current(run: Path, data: dict, st: dict) -> bool:
    basis = acceptance_basis(run, data, st)
    return bool(basis["sha256"] and st.get("sha256") == basis["sha256"]
                and st.get("acceptance_basis") == basis)


def require_current_acceptances(run: Path, data: dict) -> None:
    for n, rs in data["state"].items():
        for seat, st in rs.items():
            if st["status"] == "accepted" and not acceptance_current(run, data, st):
                die(f"第{n}轮 {seat} 验收依据已变化；旧摘要共识不可复用，先 check {run_rel(run)} {n} 重新验收（不重置重试额度）")
            if st["status"] == "revalidation":
                die(f"第{n}轮 {seat} 待重新验收；先 check/review-compression，不得复用旧共识")


def preserve_compression_original(run: Path, data: dict, n: int, seat: str, st: dict, why: str) -> bool:
    original = st.get("compression_original")
    if not original or not (run / original).exists():
        return False
    path = run / st["out"]
    if path.exists():
        path.replace(path.with_name(f"{seat}.compression-rejected.md"))
    path.write_text((run / original).read_text(encoding="utf-8"), encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    st["compression_retry_receipt"] = {k:st.get(k) for k in ("resolved","fallback","run_id")}
    st.update(st.get("compression_original_metadata", {}))
    st["answer_count"] = {"version":length.VERSION,"metric":"mixed","count":length.count_text(sections_of(path).get("完整回答", ""))}
    st.update(status="accepted", chars=len(text), accepted_at=now_utc(), problems=[], length=length_rows(run, data, n, seat),
              length_unmet=True, compression_failure=why, sha256=hashlib.sha256(text.encode()).hexdigest())
    st["acceptance_basis"] = acceptance_basis(run, data, st)
    print(f"{seat}：压缩重试未满足（{why}），保留原有实质答案并明确未达标")
    return True


def cmd_review_compression(a) -> None:
    run = run_path(a.run)
    data = load_run(run)
    seat = a.seat.upper()
    st = round_state(data, a.n).get(seat) or die("不存在该席任务")
    if not st.get("compression_original") or st.get("status") in {"accepted", "failed"}:
        die("没有待验收压缩稿")
    original, candidate = run / st["compression_original"], run / st["out"]
    if not candidate.exists() or not a.note.strip():
        die("需要压缩稿和对照说明")
    st["compression_review"] = {"changed": a.changed == "yes", "note": a.note,
        "original_hash": hashlib.sha256(original.read_bytes()).hexdigest(),
        "candidate_hash": hashlib.sha256(candidate.read_bytes()).hexdigest()}
    save_run(run, data)
    print("已记录主持对照结论/关键条件/来源的检查；这不是其他席复核")


def cmd_new(a) -> None:
    run = run_path(a.run)
    if run.exists() and any(run.iterdir()):
        die(f"{run} 已存在且不为空")
    settings = load_settings()
    try:
        selected = topic_selection.load_selection(WORKSPACE, topic_selection.AGENT_ID, getattr(a, "session_key", None))
        models, rounds = topic_selection.resolve(settings, selected, a.seats, a.model, a.rounds)
    except (ValueError, OSError) as exc:
        die(str(exc))
    tz_name = settings.get("timezone", "Asia/Shanghai")
    run.mkdir(parents=True, exist_ok=True)
    (run / "question.md").write_text(
        QUESTION_SKELETON.format(date=datetime.now(ZoneInfo(tz_name)).strftime("%Y-%m-%d"), tz=tz_name),
        encoding="utf-8",
    )
    data = {
        "id": run.name,
        "created_at": now_utc(),
        "rounds": rounds,
        "seats": models,
        "session_key": getattr(a, "session_key", None),
        "topic_selection": selected,
        "hang_guard_seconds": settings.get("hang_guard_seconds", 1800),
        "language": settings.get("language", "中文"),
        "delivery": a.delivery,
        "state": {},
        "constraints": [], "constraints_status": "unset",
        "finished_at": None,
    }
    save_run(run, data)
    print(f"已建场次 {run_rel(run)}：{lineup(models, full=True, sep='，')}；共 {rounds} 轮。")
    print(f"下一步：填写 {run_rel(run)}/question.md，然后运行 round {run_rel(run)} 1")


def render(template: str, values: dict) -> str:
    # 单遍替换：填进去的内容（问题、答案）里即使有 {XXX} 也不会被再次替换。
    return re.sub(r"\{([A-Z_]+)\}", lambda m: values.get(m.group(1), m.group(0)), template)


def answer_block(seat: str, text: str) -> str:
    return f"<<<答案 {seat} 开始\n{strip_end(text)}\n答案 {seat} 结束>>>"


def cmd_round(a) -> None:
    run = run_path(a.run)
    data = load_run(run)
    n, total = a.n, data["rounds"]
    if not 1 <= n <= total:
        die(f"本场只有 {total} 轮")
    question = (run / "question.md").read_text(encoding="utf-8")
    if PLACEHOLDER in question:
        die("question.md 还有待填项")
    rs = data["state"].setdefault(str(n), {})
    if a.retry:
        seat = a.retry.strip().upper()
        st = rs.get(seat) or die(f"第{n}轮没有 {seat} 的任务")
        if st["status"] in ("accepted", "failed"):
            die(f"第{n}轮 {seat} 已经是 {st['status']}，不能重派")
        if st["attempt"] >= 2:
            die(f"第{n}轮 {seat} 已经重试过一次；请用 failed 登记")
        targets = [seat]
    else:
        if rs:
            die(f"第{n}轮已经渲染过；重派单个席位用 --retry")
        if n > 1 and not closed(round_state(data, n - 1)):
            die(f"第{n - 1}轮还没收齐，先运行 check")
        targets = active_seats(data, n)
        if len(targets) < 2 and n > 1:
            die("只剩 1 席，不能互看；请直接运行 digest 整理交付")
        if not targets:
            die("没有可派发的席位")
    template = (TEMPLATES / ("r1.md" if n == 1 else "revise.md")).read_text(encoding="utf-8")
    by_text = data.get("delivery") == "text"  # 席位只回正文，由执行脚本存文件；否则席位自己写文件
    rules = (TEMPLATES / ("rules-text.md" if by_text else "rules.md")).read_text(encoding="utf-8").strip()
    for seat in targets:
        prev = rs.get(seat, {})
        attempt = prev.get("attempt", 0) + 1
        out = run / f"r{n}" / f"{seat}.md"
        out.parent.mkdir(exist_ok=True)
        old = None
        if out.exists():
            old = out.with_name(f"{seat}.attempt{attempt - 1}.md")
            out.rename(old)
        end = end_marker(data, seat, n)
        deliver, ending = f"写入 {out}", f"文件最后一行单独写：{end}\n写完文件后，回复只写「已完成」。"
        if by_text:
            deliver, ending = "直接作为回复输出，不写文件，前后不加说明", ""
        retry_note = ""
        if a.retry:
            why = "；".join(prev.get("problems") or []) or "没有通过验收"
            retry_note = f"\n\n【重试】上次没有完成：{why}。"
            if old and by_text:
                retry_note += "上次的稿附在最后，已经查过的不必重查；请重新输出一份完整的答案。"
                ending = "【上次的稿】\n" + answer_block(seat, old.read_text(encoding="utf-8"))
            elif old:
                retry_note += f"上次的稿在 {old}，可以接着补完，已经查过的不必重查。"
            if prev.get("needs_compression"):
                retry_note += "只压缩上一稿，保留主结论、关键条件与来源，不引入新观点。增加 ## 压缩声明，明确写实质内容是否变化及具体变化；主持将对照前后检查。"
        if n == 1:
            order = []
        elif a.retry:
            order = prev["order"]
        else:
            order = [s for s in targets if s != seat]
            random.shuffle(order)
        values = {
            "SEAT": seat,
            "RUN_ID": data["id"],
            "ROUND": str(n),
            "ROUNDS": str(total),
            "PREV": str(n - 1),
            "LANG": data["language"],
            "DELIVER": deliver,
            "ENDING": ending,
            "LAST_NOTE": (
                "这是最后一轮：你这次写的「结论」「完整回答」「关键依据」「不确定与前提」会作为你的终稿原样展示给用户。"
                if n == total else ""
            ),
            "RETRY_NOTE": retry_note,
            "FOCUS": seat_focus(seat),
            "RULES": rules,
            "QUESTION": question.strip(),
        }
        if n > 1:
            prev_dir = run / f"r{n - 1}"
            values["OWN"] = answer_block(seat, (prev_dir / f"{seat}.md").read_text(encoding="utf-8"))
            values["PEERS"] = "\n\n".join(
                answer_block(p, (prev_dir / f"{p}.md").read_text(encoding="utf-8")) for p in order
            )
        constraint_note = "\n" + length.DESCRIPTION + "\n结构化约束：" + json.dumps(constraints_of(data), ensure_ascii=False)
        if n > 1:
            constraint_note += "\n上一版完整回答计数：" + length.feedback(sections_of(run / f"r{n-1}" / f"{seat}.md").get("完整回答", ""), constraints_of(data))
        if constraints_of(data):
            constraint_note += "\n硬上限精确为N，无10%宽限；each_round每轮检查，final中间轮记录、终稿检查。"
        values["RULES"] += constraint_note
        task_file = run / "tasks" / f"r{n}-{seat}.a{attempt}.md"
        task_file.parent.mkdir(exist_ok=True)
        task_file.write_text(render(template, values).rstrip() + "\n", encoding="utf-8")
        rs[seat] = {
            "status": "rendered",
            "attempt": attempt,
            "order": order,
            "task": run_rel(task_file),
            "out": f"r{n}/{seat}.md",
            "rendered_at": now_utc(),
            **{k: prev[k] for k in ("resolved", "fallback", "run_id") if k in prev},
            **({"compression_original": str(old.relative_to(run)), "compression_retry": True,
                "compression_original_metadata": {k:prev.get(k) for k in ("resolved","fallback","run_id")}}
               if prev.get("needs_compression") and old else {}),
        }
        if by_text:
            continue
        spawn = {
            "task": f"你是 Roundtable Plus 的讨论者 {seat}。请完整读取任务文件 {task_file} ，严格按其中的要求执行。",
            "model": data["seats"][seat],
            "label": f"Roundtable Plus r{n}-{seat} {data['id']}",
            "runtime": "subagent",
            "mode": "run",
            "context": "isolated",
            "runTimeoutSeconds": data["hang_guard_seconds"],
            "completionTarget": "parent",
        }
        print(json.dumps({"seat": seat, "spawn": spawn}, ensure_ascii=False))
    save_run(run, data)
    if by_text:
        print(f"已渲染第{n}轮：{'、'.join(targets)}")
        return
    print(f"# 对每一行的 spawn 调用一次 sessions_spawn（原样照抄）；全部派发后运行 dispatched {run_rel(run)} {n} ...")


def cmd_dispatched(a) -> None:
    run = run_path(a.run)
    data = load_run(run)
    rs = round_state(data, a.n)
    for item in a.items:
        seat, resolved, run_id = (item.split(",") + ["", ""])[:3]
        seat = seat.strip().upper()
        st = rs.get(seat) or die(f"第{a.n}轮没有 {seat} 的任务")
        requested = data["seats"][seat]
        resolved = resolved.strip()
        st.update(status="dispatched", resolved=resolved or None, run_id=run_id.strip() or None, dispatched_at=now_utc())
        st["fallback"] = bool(resolved) and resolved != requested and not requested.endswith("/" + resolved)
        warn = f"（请求 {requested}，实际 {resolved}：模型回退，交付时要说明）" if st["fallback"] else ""
        print(f"第{a.n}轮 {seat} 已登记派发{warn}")
    save_run(run, data)


def cmd_check(a) -> None:
    run = run_path(a.run)
    data = load_run(run)
    n = a.n
    rs = round_state(data, n)
    if not rs:
        die(f"第{n}轮还没有渲染")
    question = (run / "question.md").read_text(encoding="utf-8")
    required = R1_SECTIONS if n == 1 else REVISE_SECTIONS
    for seat, st in rs.items():
        if st["status"] == "accepted" and not acceptance_current(run, data, st):
            st["status"] = "revalidation"
            st.pop("needs_compression", None)
            st.pop("length_unmet", None)
        if st["status"] in ("accepted", "failed"):
            print(f"{seat}：{'通过' if st['status'] == 'accepted' else '未完成（已登记）'}")
            continue
        path = run / st["out"]
        issues = validate_answer(path, end_marker(data, seat, n), required)
        if issues:
            if preserve_compression_original(run, data, n, seat, st, "；".join(issues)):
                continue
            st["problems"] = issues
            left = "可以 --retry 重派一次" if st["attempt"] < 2 else "已重试过，请用 failed 登记"
            print(f"{seat}：不合格：{'；'.join(issues)}。{left}")
            continue
        text = path.read_text(encoding="utf-8")
        rows = length_rows(run, data, n, seat)
        st["length"] = rows
        st["answer_count"] = {"version":length.VERSION,"metric":"mixed","count":length.count_text(sections_of(path).get("完整回答", ""))}
        hard = [r for r in rows if r["kind"] == "hard" and not r["met"] and (r["when"] == "each_round" or n == data["rounds"])]
        if hard:
            if st["attempt"] < 2:
                st.update(needs_compression=True, problems=["完整回答违反硬上限：" + length.feedback(sections_of(path).get("完整回答", ""), constraints_of(data))])
                print(f"{seat}：不合格：{st['problems'][0]}；使用本席本轮唯一重试压缩")
                continue
            if preserve_compression_original(run, data, n, seat, st, "仍超过硬上限"):
                continue
            st["length_unmet"] = True  # Shared format retry already spent; retain substantive answer.
        restored = (st.get("compression_failure") and st.get("compression_original")
                    and (run / st["compression_original"]).is_file()
                    and path.read_bytes() == (run / st["compression_original"]).read_bytes())
        if st.get("compression_original") and not restored:
            review = st.get("compression_review", {})
            original = run / st["compression_original"]
            valid_review = (review.get("candidate_hash") == hashlib.sha256(path.read_bytes()).hexdigest()
                            and original.is_file()
                            and review.get("original_hash") == hashlib.sha256(original.read_bytes()).hexdigest())
            if not valid_review or not sections_of(path).get("压缩声明"):
                st["problems"] = ["需作者压缩声明及主持对照结论、关键条件和关键来源；运行 review-compression"]
                print(f"{seat}：待检查压缩实质变化；不追加调用，主持运行 review-compression")
                continue
            old_sections, new_sections = sections_of(original), sections_of(path)
            protected_changed = [h for h in ("结论", "关键依据", "不确定与前提")
                                 if re.sub(r"\s+", "", length.visible_text(old_sections.get(h, ""))) != re.sub(r"\s+", "", length.visible_text(new_sections.get(h, "")))]
            st["protected_sections_changed"] = protected_changed
            st["substantive_change"] = review["changed"] or bool(protected_changed)
            st["unreviewed_final_edit"] = st["substantive_change"] and n == data["rounds"]
        st.update(status="accepted", accepted_at=now_utc(), chars=len(text),
                  sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(), problems=[])
        st["acceptance_basis"] = acceptance_basis(run, data, st)
        names = vendor_mentions(text, question)
        note = f"（警告：正文提到 {'、'.join(names)}，可能暴露身份；不阻塞）" if names else ""
        print(f"{seat}：通过{note}" + ("（篇幅未达标，保留实质答案）" if st.get("length_unmet") else ""))
    save_run(run, data)
    if not closed(rs):
        sys.exit(EXIT_PENDING)
    accepted = [s for s, st in rs.items() if st["status"] == "accepted"]
    if n < data["rounds"] and len(active_seats(data, n + 1)) >= 2:
        print(f"第{n}轮已收齐（通过 {len(accepted)} 席）。下一步：round {run_rel(run)} {n + 1}")
    else:
        print(f"第{n}轮已收齐（通过 {len(accepted)} 席）。下一步：digest {run_rel(run)}")


def cmd_failed(a) -> None:
    run = run_path(a.run)
    data = load_run(run)
    seat = a.seat.strip().upper()
    st = round_state(data, a.n).get(seat) or die(f"第{a.n}轮没有 {seat} 的任务")
    if st["status"] == "accepted":
        die(f"第{a.n}轮 {seat} 已通过，不能登记失败")
    if preserve_compression_original(run, data, a.n, seat, st, a.reason):
        save_run(run, data)
        return
    st.update(status="failed", reason=a.reason, failed_at=now_utc())
    save_run(run, data)
    print(f"已登记：第{a.n}轮 {seat} 未完成（{a.reason}），之后不再参加。")


def digest_skeleton(count: int) -> str:
    agreed = ("（待填：每条一两句，注明「第1轮独立作答已一致」或「第k轮后一致：谁因为什么改变」；"
              "都靠同一个来源或同一个未核实前提得出的，加注「同源」；没有写\"无\"）")
    split = "（待填：每条一两句：各方观点和理由；靠什么解决：可查证的事实，还是你的偏好；没有写\"无\"）"
    if count >= 4:
        consensus = (
            f"### 全体一致（{count} 方）\n\n{agreed}\n\n"
            "### 多数一致\n\n（待填：每条一两句：多数方是谁、观点；少数方是谁、主要理由；没有写\"无\"）\n\n"
            f"### 仍有分歧\n\n{split}"
        )
    elif count == 3:
        consensus = (
            f"### 三方一致\n\n{agreed}\n\n"
            "### 两方一致\n\n（待填：每条一两句：多数方的观点；少数方是谁、主要理由；没有写\"无\"）\n\n"
            f"### 仍有分歧\n\n{split}"
        )
    elif count == 2:
        consensus = f"### 双方一致\n\n{agreed}\n\n### 仍有分歧\n\n{split}"
    else:
        consensus = "（只有一份有效答案，没有共识可比。）"
    return (
        "## 主持摘要\n\n（待填：2–3 句。几份终稿的主要结论是否一致、最关键的分歧在哪；这不是另一份答案）\n\n"
        f"## 共识与分歧\n\n{consensus}\n\n"
        "## 讨论中的关键变化\n\n（待填：每位一行：改了什么、因为什么；改口没写具体依据的标「未给出可核验的改口依据」；没改的写维持什么）\n\n"
        "## 需要注意\n\n（待填：几方都依赖却都标「未核实」的前提；最后一轮新提出、对方终稿也没有修正的意见；"
        "没有写\"无\"）\n"
    )


def final_basis(run: Path, data: dict) -> str:
    material = {s: {"round":n, "sha256":hashlib.sha256((run/f"r{n}"/f"{s}.md").read_bytes()).hexdigest()}
                for s,n in latest_answers(data).items()}
    return hashlib.sha256(json.dumps(material,sort_keys=True).encode()).hexdigest()


def cmd_digest(a) -> None:
    run = run_path(a.run)
    data = load_run(run)
    require_current_acceptances(run, data)
    latest = latest_answers(data)
    if not latest:
        die("还没有任何通过验收的答案")
    lines = [f"# 整理材料 · {data['id']}", "", "首轮独立作答仅表示未互看，不证明来源独立、统计独立或结论正确。",
             "计数约定：" + length.DESCRIPTION, "约束配置状态：" + data.get("constraints_status", "历史未配置"), "约束：" + json.dumps(constraints_of(data), ensure_ascii=False)]
    lines.append(f"完成 {done_rounds(data)}/{data['rounds']} 轮。席位：{lineup(data['seats'], sep='，')}")
    lines.append("本文件由脚本从各席答案中摘出；需要上下文时打开 r1/、r2/… 里的原文。")
    lines += ["", "## 各席结论的变化"]
    for seat in data["seats"]:
        lines += ["", f"### 答案 {seat}（{short(data['seats'][seat])}，{role_name(seat)}）"]
        for n in range(1, data["rounds"] + 1):
            st = round_state(data, n).get(seat)
            if not st:
                continue
            if st["status"] != "accepted":
                lines += ["", f"**第{n}轮**：未完成（{st.get('reason') or st['status']}）"]
                continue
            sec = sections_of(run / st["out"])
            lines += ["", f"**第{n}轮结论**", "", sec.get("结论", "（缺）"), "", f"完整回答计数 v{length.VERSION} mixed：{length.count_text(sec.get('完整回答', ''))}"]
            if n > 1:
                lines += ["", f"**第{n}轮修改记录**", "", sec.get("修改记录", "（缺）")]
            if n == latest.get(seat) and "仍存在的分歧" in sec:
                lines += ["", f"**第{n}轮仍存在的分歧**", "", sec["仍存在的分歧"]]
    final_round = max(latest.values())
    if final_round > 1:
        lines += ["", f"## 第{final_round}轮提出的意见（针对第{final_round - 1}轮的版本，对方没有机会再回应；"
                      "有些可能已在对方终稿里自行修正，先对照终稿）"]
        for seat, n in latest.items():
            if n == final_round:
                sec = sections_of(run / f"r{n}" / f"{seat}.md")
                lines += ["", f"### 答案 {seat} 的意见", "", sec.get("对其他答案的意见", "（缺）")]
    lines += ["", "## 终稿依据里标为「未核实」的条目"]
    for seat, n in latest.items():
        sec = sections_of(run / f"r{n}" / f"{seat}.md")
        flagged = [ln.strip() for ln in sec.get("关键依据", "").splitlines() if "未核实" in ln]
        lines += ["", f"- 答案 {seat}：" + ("；".join(flagged) if flagged else "无")]
    lines += ["", "## 缺席、重试与模型回退", ""]
    lines += [f"- {x}" for x in incidents(data)] or ["- 无"]
    (run / "digest-input.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    digest = run / "digest.md"
    basis = final_basis(run, data)
    if digest.exists() and data.get("digest_basis") and data["digest_basis"] != basis:
        digest.replace(run / "digest.previous.md")
    if not digest.exists():
        digest.write_text(digest_skeleton(len(latest)), encoding="utf-8")
    data["digest_basis"] = basis
    save_run(run, data)
    print(f"整理材料：{run / 'digest-input.md'}")
    print(f"请填写：{digest}（把所有「（待填」占位换成内容），然后运行 finish {run_rel(run)}")


def cmd_finish(a) -> None:
    run = run_path(a.run)
    data = load_run(run)
    require_current_acceptances(run, data)
    digest_path = run / "digest.md"
    if not digest_path.exists():
        die("还没有 digest.md，先运行 digest")
    digest = digest_path.read_text(encoding="utf-8").strip()
    if PLACEHOLDER in digest:
        die("digest.md 还有待填项")
    missing = [h for h in ("主持摘要", "共识与分歧", "讨论中的关键变化", "需要注意") if h not in split_sections(digest)]
    if missing:
        die(f"digest.md 缺少这些小节：{missing}")
    if any(not closed(rs) for rs in data["state"].values()):
        die("仍有待验收任务；先 check/failed，不得用旧稿共识掩盖待验收压缩稿")
    if data.get("digest_basis") and data["digest_basis"] != final_basis(run, data):
        die("终稿已变化，旧摘要共识不可复用；重新 digest 并核对当前稿")
    latest = latest_answers(data)
    question = (run / "question.md").read_text(encoding="utf-8").strip()
    done = done_rounds(data)
    team = lineup(data["seats"])
    answers = {s: demote(answer_body((run / f"r{n}" / f"{s}.md").read_text(encoding="utf-8")))
               for s, n in latest.items()}
    heads = {s: f"答案 {s} · {short(data['seats'][s])} · {role_name(s)}（第{n}轮终稿）" for s, n in latest.items()}
    title = "三份最终答案" if len(latest) == 3 else f"{len(latest)} 份最终答案"

    final = [f"# Roundtable Plus · {data['id']}", "", f"阵容：{team}；完成 {done}/{data['rounds']} 轮。", ""]
    final += [demote(question), "", digest, "", f"## {title}"]
    for seat in latest:
        final += ["", f"### {heads[seat]}", "", demote(answers[seat])]
    final += ["", "## 运行情况", ""]
    for seat, model in data["seats"].items():
        actual = {round_state(data, n).get(seat, {}).get("resolved") for n in range(1, data["rounds"] + 1)} - {None}
        final.append(f"- 答案 {seat}：请求 {model}；实际 {('、'.join(sorted(actual)) or '未记录')}")
    final += [f"- {x}" for x in incidents(data)] or ["- 无异常"]
    final.append(f"- 记录目录：{run}")
    (run / "final.md").write_text("\n".join(final).rstrip() + "\n", encoding="utf-8")

    reply = [f"**Roundtable Plus**：{team}，完成 {done}/{data['rounds']} 轮", "", digest, "", f"## {title}"]
    for seat in ([] if getattr(a, "summary_only", False) else latest):
        reply += ["", "<details>", f"<summary>{heads[seat]}</summary>", "", answers[seat], "", "</details>"]
    notes = incidents(data)
    reply += ["", "运行情况：" + ("；".join(notes) if notes else "各席均完成，没有重试、缺席或模型回退"),
              "", f"完整记录：`{run_rel(run)}/final.md`"]
    reply_text = "\n".join(reply).rstrip() + "\n"
    if getattr(a, "summary_only", False):
        reply_text = "\n".join(reply[:1] + ["", digest, "", f"{'三份' if len(latest) == 3 else str(len(latest)) + '份'}全文见附件 final.md。"] + (["", "运行情况：" + "；".join(notes)] if notes else [])) + "\n"
    checks = length.measure(digest, constraints_of(data), "digest") + length.measure(reply_text, constraints_of(data), "final_reply")
    data["delivery_length"] = checks
    failed = [r for r in checks if r["kind"] == "hard" and not r["met"]]
    if failed:
        save_run(run, data)
        die("摘要/最终整条回复未满足硬上限：" + json.dumps(failed, ensure_ascii=False) + "；主持缩短摘要，必要时 finish --summary-only（全文附件），不重派作者")
    (run / "reply.md").write_text(reply_text, encoding="utf-8")
    data["finished_at"] = now_utc()
    save_run(run, data)
    print(f"终稿：{run / 'final.md'}")
    print(f"回复：{run / 'reply.md'}（原样作为最终回复发出，末尾单独一行 MEDIA:{run / 'final.md'}）")


def cmd_cancel(a) -> None:
    """放弃本场：不再派发、验收和整理；已有文件保留。"""
    run = run_path(a.run)
    data = load_run(run)
    if data.get("finished_at"):
        die("本场已经结束")
    data.update(status="cancelled", finished_at=now_utc(), cancel_reason=a.reason)
    save_run(run, data)
    print("已取消。还在跑的席位要另外停止，它们之后交来的内容不再使用。")


def cmd_status(a) -> None:
    if not a.run:
        rows = []
        for f in sorted(RUNS.glob("*/run.json")) if RUNS.exists() else []:
            data = json.loads(f.read_text(encoding="utf-8"))
            if not data.get("finished_at"):
                rows.append(f"- {run_rel(f.parent)}：{next_step(f.parent, data)}")
        print("\n".join(rows) if rows else "没有未完成的场次。")
        return
    run = run_path(a.run)
    data = load_run(run)
    print(f"{data['id']}：{lineup(data['seats'], full=True, sep='，')}；共 {data['rounds']} 轮")
    for n in range(1, data["rounds"] + 1):
        rs = round_state(data, n)
        if rs:
            print(f"- 第{n}轮：" + "，".join(
                f"{s} {STATUS_ZH.get(st['status'], st['status'])}（第{st['attempt']}次）" for s, st in rs.items()))
    print(f"下一步：{next_step(run, data)}")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="rt.py", description="Roundtable Plus 的记账与任务渲染")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("new", help="建场次目录、run.json 和 question.md 模板")
    s.add_argument("run")
    s.add_argument("--rounds", type=int, help="本场轮数（默认取 settings.json）")
    s.add_argument("--session-key", help="读取当前话题下拉框设置，仅冻结到本场")
    s.add_argument("--seats", help="只用部分席位，例如 A,B")
    s.add_argument("--model", action="append", help="本场换模型：席位=provider/model，可重复")
    s.add_argument("--delivery", choices=("file", "text"), default="file",
                   help="file：席位自己写文件（默认）；text：席位只回正文，由执行脚本存文件")
    s.set_defaults(func=cmd_new)

    s = sub.add_parser("constraints", help="首轮前填写结构化约束 JSON 文件（[]为无）")
    s.add_argument("run")
    s.add_argument("--file", required=True)
    s.set_defaults(func=cmd_constraints)

    s = sub.add_parser("review-compression", help="主持对照压缩前后结论、条件和来源；零模型调用")
    s.add_argument("run")
    s.add_argument("n", type=int)
    s.add_argument("seat")
    s.add_argument("--changed", required=True, choices=["yes", "no"])
    s.add_argument("--note", required=True)
    s.set_defaults(func=cmd_review_compression)

    s = sub.add_parser("round", help="渲染第 n 轮任务并打印派发参数")
    s.add_argument("run")
    s.add_argument("n", type=int)
    s.add_argument("--retry", help="只重派这一席（每席每轮最多一次）")
    s.set_defaults(func=cmd_round)

    s = sub.add_parser("dispatched", help="登记派发回执：席位,resolvedModel,runId")
    s.add_argument("run")
    s.add_argument("n", type=int)
    s.add_argument("items", nargs="+")
    s.set_defaults(func=cmd_dispatched)

    s = sub.add_parser("check", help="验收第 n 轮（未收齐时退出码 3）")
    s.add_argument("run")
    s.add_argument("n", type=int)
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("failed", help="登记某席本轮未完成（之后不再参加）")
    s.add_argument("run")
    s.add_argument("n", type=int)
    s.add_argument("seat")
    s.add_argument("--reason", required=True)
    s.set_defaults(func=cmd_failed)

    s = sub.add_parser("digest", help="生成整理材料和 digest.md 模板")
    s.add_argument("run")
    s.set_defaults(func=cmd_digest)

    s = sub.add_parser("finish", help="拼装 final.md 和 reply.md")
    s.add_argument("run")
    s.add_argument("--summary-only", action="store_true", help="短正文+完整终稿附件，用于最终回复总长约束")
    s.set_defaults(func=cmd_finish)

    s = sub.add_parser("status", help="不带参数：列出未完成场次；带场次：显示详情和下一步")
    s.add_argument("run", nargs="?")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("cancel", help="放弃本场，不再派发和整理；已有文件保留")
    s.add_argument("run")
    s.add_argument("--reason", default="用户取消")
    s.set_defaults(func=cmd_cancel)

    args = p.parse_args(argv)
    if args.cmd not in ("new", "status", "cancel") and load_run(run_path(args.run)).get("status") == "cancelled":
        die("本场已取消")
    args.func(args)


if __name__ == "__main__":
    main()
