#!/usr/bin/env python3
"""通用执行脚本：不依赖宿主，跑完一场 Lite 或 Plus。

在任意目录运行：python3 -I <仓库>/skills/roundtable/scripts/discuss.py <命令>

  models  本机可选的型号
  config  查看或保存默认的模式、轮数和阵容；new 没写明的就用它
  new     建一场（只检查参数，不调用模型）
  run     跑完一场；中断后再运行一次就是续跑，已通过的答案不重跑
  stop    停止正在跑的一场，并打印接下来能用的命令；Lite 停下后不能续跑
  close   不再等剩下的席位，按已有答案整理
  cancel  放弃一场；正在跑就先停止
  status  查看进度

run、close、cancel 要写场次目录，new 和 stop 会打印写全的命令。
run 会一直运行到结束，宿主负责把它放到后台、结束时唤醒主持。
派发、互审、验收和重试的规则都在 rt.py（Plus）和 rtl.py（Lite）里；这里只调用席位、存文件、推进下一步。
席位怎么调用见 seats/。Pro 要逐条核验证据，暂不支持。
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import fcntl
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPT = Path(__file__).resolve()
SKILL_DIR, WORKSPACE = SCRIPT.parents[1], SCRIPT.parents[3]
RT = SKILL_DIR / "engines/plus/scripts/rt.py"
sys.path[:0] = [str(SCRIPT.parent), str(SKILL_DIR / "engines/lite/scripts")]
import rtl  # noqa: E402
import seats  # noqa: E402
import topic_selection as topic  # noqa: E402
from markdown_fences import fenced_lines  # noqa: E402
from run_state import runner_pid  # noqa: E402

R1_TITLES = ("结论", "完整回答", "关键依据", "不确定与前提")
TITLES = ("对其他答案的意见", "修改记录", *R1_TITLES, "仍存在的分歧")
RETRY_PAUSE = 20  # 限流这类临时错误，隔一会儿再试才有用
NAMES = {"plus": "Plus", "lite": "Lite"}


class Stopped(Exception):
    """用户要求停止；已收到的答案都已保存。"""


def die(msg: str):
    print(f"错误：{msg}", file=sys.stderr)
    sys.exit(2)


def say(msg: str) -> None:
    print(msg, flush=True)


def load(run: Path) -> dict:
    return json.loads((run / "run.json").read_text(encoding="utf-8"))


def mode_of(run: Path) -> str:
    mode = run.parent.parent.name
    if mode not in NAMES or not (run / "run.json").is_file():
        die(f"{run} 不是 Lite 或 Plus 的场次目录")
    return mode


def native(run: Path) -> bool:
    """由 OpenClaw 会话主持的场次；本脚本不碰它们。"""
    data = load(run)
    return bool(data.get("session_key")) or (run.parent.parent.name == "plus" and data.get("delivery") != "text")


def all_runs() -> list[Path]:
    found = [f.parent for m in NAMES for f in (WORKSPACE / m / "runs").glob("*/run.json") if not native(f.parent)]
    return sorted(found, key=lambda r: r.name, reverse=True)


def pick(arg: str | None) -> Path:
    """没写目录时取正在跑的那一场。只有 stop 可以不写：其他命令猜错场次，会丢掉另一场讨论。"""
    if arg is not None:
        path = Path(arg)
        run = (path if path.is_absolute() else WORKSPACE / path).resolve()
        if mode_of(run) and native(run):
            die("这一场由 OpenClaw 会话主持，请回到那个对话里操作")
        return run
    found = [r for r in all_runs() if runner_pid(r)]
    if len(found) != 1:
        die(f"正在跑的有 {len(found)} 场，请写明场次目录" if found else "没有正在跑的场次")
    return found[0]


def options(run: Path) -> str:
    """没有在跑时还能做什么。命令写全场次目录，照抄就不会动到别的场次。"""
    data = load(run)
    status, unfinished = data.get("status"), not data.get("finished_at")
    rows = [st for rs in data["state"].values() for st in rs.values()]
    lost = bool(rows) and all(st.get("status") == "failed" for st in rows)  # Plus 第 1 轮全员失败，每席都重试过了
    answered = any(st.get("ok") or st.get("status") == "accepted" or
                   st.get("status") == "dispatched" and (run / st["out"]).exists() for st in rows)  # 调用失败的也会登记成 dispatched
    stopped_lite = status == "cancelled" and mode_of(run) == "lite"
    choices = (("继续", "run", unfinished and not lost or status == "failed"),
               ("按已有答案整理", "close", answered and (unfinished or stopped_lite)), ("放弃", "cancel", unfinished))
    return "\n".join(f"{what}：python3 -I {SCRIPT} {cmd} {run}" for what, cmd, possible in choices if possible)


# ---------- Plus：按 rt.py 的状态一步步推进 ----------

def rt(*args, ok=(0,)) -> str:
    proc = subprocess.run([sys.executable, "-I", str(RT), *map(str, args)], capture_output=True, text=True, cwd=WORKSPACE)
    if proc.returncode not in ok:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip())
    return proc.stdout


def tidy(text: str, end: str, n: int) -> str:
    """只修形式、不动内容：去掉包住整篇的代码围栏，认出写法不同的小节标题，补上结束标记。"""
    text = text.strip()
    whole = re.fullmatch(r"(`{3,}|~{3,})\w*\n(.*)\n\1", text, re.S)
    if whole and re.search(r"(?m)^#+\s*结论", whole[2]):
        text = whole[2]
    lines = list(fenced_lines(text))
    for title in TITLES if n > 1 else R1_TITLES:  # 第 1 轮没有互审小节，正文里同名的标题不能动
        if any(not fenced and re.match(rf"##\s*{title}\s*[:：]?\s*$", line) for line, fenced in lines):
            continue  # 已有规范标题；正文里同名的小标题不动
        loose = re.compile(rf"\s*(?:#{{1,6}}\s*)?(?:\*\*)?{title}(?:\*\*)?\s*[:：]?\s*(?:\*\*)?\s*$")
        for i, (line, fenced) in enumerate(lines):
            if not fenced and loose.match(line):
                lines[i] = (f"## {title}", False)
                break
    return "\n".join(line for line, _ in lines).rstrip() + f"\n\n{end}\n"


def call_seats(run: Path, n: int, errors: dict) -> None:
    """并行调用本轮已渲染的席位；谁先回来就先存谁，中断时不丢已收到的答案。"""
    data = load(run)
    todo = {s: st for s, st in data["state"][str(n)].items() if st["status"] == "rendered"}
    if not todo:
        return
    guard = threading.Lock()  # rt.py 每次整份读写 run.json，登记必须排队
    limit = int(data["hang_guard_seconds"]) or 172_800

    def one(seat: str) -> None:
        st = todo[seat]
        prompt = (WORKSPACE / st["task"]).read_text(encoding="utf-8")
        got = seats.ask(data["seats"][seat], prompt, limit)
        if seats.stopped() and not got["ok"]:
            return
        with guard:
            if got["ok"]:
                (run / st["out"]).write_text(tidy(got["text"], f"<<<END {data['id']} {seat} R{n}>>>", n), encoding="utf-8")
            errors[seat] = got["error"]
            rt("dispatched", run, n, f"{seat},{got['model'] or ''},")
            say(f"第{n}轮 {seat}：{'已收到' if got['ok'] else '失败，' + str(got['error'])}（{got['seconds']} 秒）")

    with cf.ThreadPoolExecutor(len(todo)) as pool:
        for future in cf.as_completed([pool.submit(one, s) for s in todo]):
            future.result()
    if seats.stopped():
        raise Stopped


def play_plus(run: Path) -> None:
    data = load(run)
    for n in range(1, data["rounds"] + 1):
        state = load(run)["state"]
        if str(n) not in state:
            if n > 1 and sum(st["status"] == "accepted" for st in state[str(n - 1)].values()) < 2:
                say("只剩一席，不再互看")
                break
            rt("round", run, n)
        errors: dict = {}
        while True:
            call_seats(run, n, errors)
            rt("check", run, n, ok=(0, 3))
            open_seats = {s: st for s, st in load(run)["state"][str(n)].items() if st["status"] not in ("accepted", "failed")}
            if not open_seats:
                break
            again = False
            for seat, st in open_seats.items():
                why = errors.get(seat) or "；".join(st.get("problems") or ["没有完成"])
                if st["attempt"] < 2:
                    say(f"第{n}轮 {seat}：{why}，重试一次")
                    rt("round", run, n, "--retry", seat)
                    again = True
                else:
                    rt("failed", run, n, seat, "--reason", why)
            if again:
                pause()
    rt("digest", run)


def pause() -> None:
    until = time.monotonic() + RETRY_PAUSE
    while time.monotonic() < until and not seats.stopped():
        time.sleep(0.2)
    if seats.stopped():
        raise Stopped


def plus_next(run: Path) -> str:
    return (f"整理材料：{run / 'digest-input.md'}\n各席终稿：{run}/r<最后一轮>/<席位>.md\n"
            f"请填写：{run / 'digest.md'}\n"
            f"填完运行：python3 -I {RT} finish {run} --summary-only\n"
            f"然后把 {run / 'reply.md'} 原样发给用户，并附上 {run / 'final.md'}")


# ---------- Lite：rtl.py 自己会跑完 ----------

def lite_summary(run: Path) -> str:
    report = rtl.build_report(run, rtl.load_run(run))
    (run / "summary.md").write_text(f"{report['summary']}\n\n{report['footer']}\n", encoding="utf-8")
    return f"请把 {run / 'summary.md'} 原样发给用户，并附上 {run / 'final.md'}"


# ---------- 保存的设置：各宿主的设置页和 new 都读这一份 ----------

def roles() -> list[dict]:
    """Plus 的六种分工，按席位排列；brief 就是写进任务里的原话。"""
    lines = (SKILL_DIR / "engines/plus/templates/focus.md").read_text(encoding="utf-8").splitlines()
    rows = [(seat, *text.split("：", 1)) for seat, sep, text in (line.partition("｜") for line in lines) if sep and seat in topic.SEAT_LETTERS]
    return [{"seat": seat, "name": name, "brief": brief} for seat, name, brief in rows]


def saved_config() -> dict | None:
    """用户保存的 {mode, rounds, seats}；没保存过时返回 None。"""
    value = topic.read_settings(WORKSPACE / "settings.json").get("discuss")
    if value is None:
        return None
    try:
        if value["mode"] not in NAMES:
            raise ValueError("模式只能是 plus 或 lite")
        return {"mode": value["mode"], "rounds": value["rounds"], "seats": topic.validate(value["seats"], value["rounds"])}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"保存的阵容无效，请重新保存：{exc}") from None


def save_config(value: dict) -> None:
    path = WORKSPACE / "settings.local.json"
    data = topic.read_settings(path)  # 保留文件里的其他设置；文件损坏时报错，不覆盖
    tmp = path.with_name(f"settings.{os.getpid()}.local.json")
    tmp.write_text(json.dumps({**data, "discuss": value}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def wanted(a) -> dict:
    """命令行写明的优先，没写的用保存的。--seat 只要写了，就是完整阵容。"""
    base = {} if a.mode and a.rounds is not None and a.seat else saved_config()
    if base is None:
        die("还没有保存阵容，这次要写全 --mode、--rounds 和每个 --seat")
    seats, rounds = topic.resolve({"seats": {}}, models=a.seat or [f"{s}={m}" for s, m in base["seats"].items()],
                                  rounds=base["rounds"] if a.rounds is None else a.rounds)
    return {"mode": a.mode or base["mode"], "rounds": rounds, "seats": seats}


# ---------- 命令 ----------

def cmd_models(a) -> None:
    groups = seats.catalog()
    if a.json:
        print(json.dumps(groups, ensure_ascii=False, indent=1))
        return
    for g in groups:
        print(f"{g['label']}" + (f"：不可用（{g['unavailable']}）" if g["unavailable"] else ""))
        for m in g["models"]:
            print(f"  {m['id']}  {m['note']}")


def cmd_config(a) -> None:
    if a.mode or a.seat or a.rounds is not None:
        save_config(wanted(a))
    try:
        saved, problem = saved_config(), None
    except ValueError as exc:
        saved, problem = None, str(exc)
    if a.json:
        print(json.dumps({"saved": saved, "problem": problem, "roles": roles(), "min_seats": topic.MIN_SEATS,
                          "max_rounds": topic.MAX_ROUNDS}, ensure_ascii=False, indent=1))
    elif saved:
        names = {r["seat"]: f" {r['name']}" for r in roles()} if saved["mode"] == "plus" else {}
        say(f"{NAMES[saved['mode']]}，{saved['rounds']} 轮\n" + "\n".join(f"{s}{names.get(s, '')}：{m}" for s, m in saved["seats"].items()))
    else:
        say(problem or "还没有保存阵容。")


def cmd_new(a) -> None:
    question = Path(a.question_file).read_text(encoding="utf-8").strip()
    want = wanted(a)
    mode, rounds, chosen = want["mode"], want["rounds"], want["seats"]
    if not question:
        die("问题是空的")
    for model in chosen.values():
        cli = model.partition("/")[0] if seats.handles(model) else "openclaw"
        if not shutil.which(cli):
            die(f"{model} 用不了：本机没有 {cli} 命令。型号写成「入口/型号」，可选的用 models 查看")
    settings = {**rtl.DEFAULTS, **topic.read_settings(WORKSPACE / mode / "settings.json"), "seats": chosen}
    if mode == "lite":
        run = rtl.new_run(question, settings, rounds)
    else:
        now = datetime.now(ZoneInfo(settings["timezone"]))  # 和 Lite 用同一时区命名，场次才能按名字排先后
        run = WORKSPACE / "plus/runs" / f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        rt("new", run, "--delivery", "text", "--rounds", rounds, "--seats", ",".join(chosen),
           *[x for s, m in chosen.items() for x in ("--model", f"{s}={m}")])
        (run / "question.md").write_text(f"# 问题\n\n{question}\n\n提问日期：{now:%Y-%m-%d}\n", encoding="utf-8")
    calls = len(chosen) * rounds + (len(chosen) if mode == "lite" and settings["stance_check"] else 0)
    say(f"已建 {NAMES[mode]} 场次：{'，'.join(f'{s} {m}' for s, m in chosen.items())}；{rounds} 轮，预计调用 {calls} 次（失败重试另计）\n"
        f"场次目录：{run}\n开始：python3 -I {SCRIPT} run {run}")


def cmd_run(a) -> None:
    run = pick(a.run)
    mode = mode_of(run)
    data = load(run)
    if data.get("status") == "cancelled":
        say(f"本场已停止或取消，不能续跑。\n{options(run)}".rstrip())
        return
    ended = data.get("finished_at") and data.get("status") != "failed"  # Lite 全员失败（例如断网）后可以再跑一次
    if ended or (mode == "plus" and (run / "digest.md").exists()):
        say("讨论已经跑完。\n" + (plus_next(run) if mode == "plus" else lite_summary(run)))
        return
    with (run / "runner.lock").open("a+", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            die("这一场正在跑")
        lock.truncate(0)
        lock.write(str(os.getpid()))
        lock.flush()

        def on_stop(signum, frame):
            rtl._stop_requested = True
            seats.stop_all()

        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, on_stop)
        started = time.monotonic()
        try:
            if mode == "plus":
                play_plus(run)
                after = plus_next(run)
            else:
                status = rtl.run_all(run)["status"]
                if status == "cancelled":
                    raise Stopped
                if status != "done":
                    die("这一场正由另一个进程执行")
                after = lite_summary(run)
        except Stopped:
            say(f"已停止。{'Lite 停下后不能续跑。' if mode == 'lite' else ''}\n{options(run)}")
            sys.exit(130)
        except RuntimeError as exc:
            die(f"没能完成：{exc}\n{options(run)}")
        finally:
            lock.truncate(0)  # 只在持锁期间写着进程号，以后不会认错
        say(f"完成，用时约 {max(1, round((time.monotonic() - started) / 60))} 分钟。\n{after}")


def halt(run: Path) -> bool:
    """停掉正在跑的进程并等它退出；没有在跑时返回 False。"""
    pid = runner_pid(run)
    if not pid:
        return False
    os.kill(pid, signal.SIGTERM)
    for _ in range(100):
        if not runner_pid(run):
            return True
        time.sleep(0.2)
    die("已发出停止请求，但进程还没退出；稍后再看 status")


def cmd_stop(a) -> None:
    run = pick(a.run)
    if not halt(run):
        die("这一场没有在跑")
    say(f"已停止：{run}\n{options(run)}")


def cmd_cancel(a) -> None:
    run = pick(a.run)
    mode = mode_of(run)
    halt(run)
    if not load(run).get("finished_at"):
        if mode == "lite":
            rtl._cancel_run(run)
        else:
            rt("cancel", run)
    say(f"已取消，不再继续；记录保留在 {run}")


def cmd_close(a) -> None:
    run = pick(a.run)
    mode = mode_of(run)
    if runner_pid(run):
        die("这一场正在跑，先 stop")
    if mode == "lite":
        if not rtl.final_rounds(rtl.load_run(run)):
            die("还没有任何完成的答案，没法整理")
        rtl._cancel_run(run)  # 进程被强行结束时，状态还停在“进行中”；不改掉，报告会漏写缺席的席位
        say(lite_summary(run))
        return
    if load(run).get("finished_at"):
        die("这一场已经结束")
    for n in load(run)["state"]:
        rt("check", run, n, ok=(0, 3))  # 已收到、还没验收的答案先验收
    state = load(run)["state"]
    if not any(st["status"] == "accepted" for rows in state.values() for st in rows.values()):
        die(f"还没有任何合格的答案，没法整理\n{options(run)}")  # 这时不登记失败，之后还能续跑
    for n, rows in state.items():
        for seat, st in rows.items():
            if st["status"] not in ("accepted", "failed"):
                rt("failed", run, n, seat, "--reason", "提前结束，没有等它完成")
    rt("digest", run)
    say(plus_next(run))


def describe(run: Path) -> str:
    data, mode, running = load(run), mode_of(run), runner_pid(run)
    waiting = "进行中" if running else "没收到"
    lines = [f"{NAMES[mode]} {run}：{'，'.join(f'{s} {m}' for s, m in data['seats'].items())}；共 {data['rounds']} 轮"]
    for n in sorted(data["state"], key=int):
        marks = []
        for seat, st in data["state"][n].items():
            if mode == "lite":
                done = "通过" if st.get("ok") else "未完成" if st.get("finished_at") else waiting
            else:
                done = {"accepted": "通过", "failed": "未完成", "rendered": waiting}.get(st["status"], "待验收")
            marks.append(f"{seat} {done}")
        lines.append(f"  第{n}轮：" + "，".join(marks))
    if data.get("stance"):
        lines.append("  互相表态：" + "，".join(f"{s} {'完成' if st.get('done') else waiting}" for s, st in data["stance"].items()))
    if running:
        lines.append("  正在跑")
    elif mode == "plus" and not data.get("finished_at") and (run / "digest.md").exists():
        lines.append("  讨论已完成，等主持整理\n" + plus_next(run))
    else:
        how = {"cancelled": "停止或取消", "failed": "没能完成"}.get(data.get("status"), "已完成")
        lines.append(f"  {f'已结束（{how}）' if data.get('finished_at') else '没有在跑'}\n{options(run)}".rstrip())
    return "\n".join(lines)


def cmd_status(a) -> None:
    if a.run:
        say(describe(pick(a.run)))
        return
    found = [r for r in all_runs() if runner_pid(r) or not load(r).get("finished_at")]
    say("\n".join(describe(r) for r in found) if found else "没有未完成的场次。")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="discuss.py", description="跑完一场 Roundtable Lite 或 Plus")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("models", help="本机可选的型号")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_models)
    for name, func, text in (("config", cmd_config, "查看或保存默认的模式、轮数和阵容"), ("new", cmd_new, "建一场；不调用模型")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--mode", choices=tuple(NAMES))
        s.add_argument("--rounds", type=int)
        s.add_argument("--seat", action="append", metavar="A=入口/型号", help="写了就是完整阵容，每位讨论者写一次")
        s.set_defaults(func=func)
        if name == "new":
            s.add_argument("--question-file", required=True)
        else:
            s.add_argument("--json", action="store_true")
    for name, func, text in (("run", cmd_run, "跑完或续跑一场"), ("stop", cmd_stop, "停止正在跑的一场"),
                             ("close", cmd_close, "按已有答案整理"), ("cancel", cmd_cancel, "放弃一场"),
                             ("status", cmd_status, "查看进度")):
        s = sub.add_parser(name, help=text)
        s.add_argument("run", nargs="?" if name in ("stop", "status") else None, help="场次目录")
        s.set_defaults(func=func)
    a = p.parse_args(argv)
    try:
        a.func(a)
    except (OSError, RuntimeError, ValueError) as exc:
        die(str(exc))


if __name__ == "__main__":
    main()
