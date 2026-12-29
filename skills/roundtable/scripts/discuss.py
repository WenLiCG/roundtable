#!/usr/bin/env python3
"""通用执行脚本：不依赖宿主，跑 Lite、Plus 和 Pro 的场次。

在任意目录运行：python3 -I <仓库>/skills/roundtable/scripts/discuss.py <命令>

  models  本机可选的型号
  config  查看或保存默认的模式、轮数和阵容；new 没写明的就用它
  new     建一场（只检查参数，不调用模型）
  run     跑完一场 Lite 或 Plus
  batch   Pro 用：跑一批任务。批与批之间要主持核验证据、写台账，流程见 engines/pro/MODE.md
  stop    停止正在跑的一场
  status  查看进度

run 和 batch 会一直运行到结束，宿主负责把它放到后台、结束时唤醒主持。
停下或中断以后，再运行同一条命令就接着做，已通过的答案不重做。
派发、互审、验收和重试的规则都在 rt.py（Plus）、rtl.py（Lite）和 mad/（Pro）里；这里只调用席位、存文件、推进下一步。
席位怎么调用见 seats/，Pro 的派发见 pro.py。
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import contextlib
import io
import json
import os
import secrets
import shutil
import signal
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPT = Path(__file__).resolve()
SKILL_DIR, WORKSPACE = SCRIPT.parents[1], SCRIPT.parents[3]
sys.path[:0] = [str(SCRIPT.parent), str(SKILL_DIR / "engines/lite/scripts"), str(SKILL_DIR / "engines/plus/scripts")]
import length_policy as length  # noqa: E402
import materials  # noqa: E402
import pro  # noqa: E402
import rt  # noqa: E402
import rtl  # noqa: E402
import runner  # noqa: E402
import seats  # noqa: E402
import topic_selection as topic  # noqa: E402
from markdown_fences import promote, unwrap  # noqa: E402

R1_TITLES = ("结论", "完整回答", "关键依据", "不确定与前提")
TITLES = ("对其他答案的意见", "修改记录", *R1_TITLES, "仍存在的分歧")
NAMES = topic.MODE_NAMES
RUNS = {"lite": "lite/runs", "plus": "plus/runs", "pro": "pro/debates"}


def die(msg: str):
    print(f"错误：{msg}", file=sys.stderr)
    sys.exit(2)


def say(msg: str) -> None:
    print(msg, flush=True)


def load(run: Path) -> dict:
    return json.loads((run / "run.json").read_text(encoding="utf-8"))


def mode_of(run: Path) -> str:
    return run.parent.parent.name


def all_runs() -> list[Path]:
    """所有场次，最近的在前。"""
    return sorted((f.parent for folder in RUNS.values() for f in (WORKSPACE / folder).glob("*/run.json")), key=lambda r: r.name, reverse=True)


def pick(arg: str | None) -> Path:
    """没写目录时取正在跑的那一场。"""
    if arg:
        run = (WORKSPACE / arg).resolve()
        if mode_of(run) not in NAMES or not (run / "run.json").is_file():
            die(f"{run} 不是场次目录")
        return run
    found = [r for r in all_runs() if runner.pid(r)]
    if len(found) != 1:
        die(f"正在跑的有 {len(found)} 场，请写明场次目录" if found else "没有正在跑的场次")
    return found[0]


def resume(run: Path) -> str:
    return ("再运行一次同一条 batch 命令；不记得做到哪一步，就从最后完成的阶段接着做（MODE.md 第 4 节）" if mode_of(run) == "pro"
            else f"python3 -I {SCRIPT} run {run}")


# ---------- Plus：按 rt.py 的状态一步步推进 ----------

def plus(*args) -> None:
    """rt.py 的一条命令。它打印的提示是写给 OpenClaw 主持的，这里不显示。"""
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            rt.main([str(a) for a in args])
        except SystemExit as exc:
            if exc.code != rt.EXIT_PENDING:  # check 用这个退出码表示还有没通过的，接下来就处理
                raise


def tidy(text: str, end: str, n: int) -> str:
    """只修形式、不动内容：去掉包住整篇的代码围栏，认出写法不同的小节标题，补上结束标记。"""
    titles = TITLES if n > 1 else R1_TITLES  # 第 1 轮没有互审小节，正文里同名的标题不能动
    return f"{promote(unwrap(text, titles), titles)}\n\n{end}\n"


def call_seats(run: Path, n: int) -> dict:
    """并行调用本轮还没回答的席位，谁先回来就先存谁。返回各席的错误。"""
    data, errors = load(run), {}
    todo = {s: st for s, st in data["state"][str(n)].items() if st["status"] == "rendered"}
    with cf.ThreadPoolExecutor(topic.MAX_SEATS) as pool:
        jobs = {pool.submit(seats.ask, data["seats"][s], (WORKSPACE / st["task"]).read_text(encoding="utf-8"), data["hang_guard_seconds"]): s
                for s, st in todo.items()}
        for job in cf.as_completed(jobs):
            seat, got = jobs[job], job.result()
            if got["ok"]:
                (run / todo[seat]["out"]).write_text(tidy(got["text"], rt.end_marker(data, seat, n), n), encoding="utf-8")
            errors[seat] = got["error"]
            plus("dispatched", run, n, f"{seat},{got['model'] or ''},")
            say(f"第{n}轮 {seat}：{'已收到' if got['ok'] else '失败，' + got['error']}（{got['seconds']} 秒）")
    return errors


def play_plus(run: Path) -> None:
    """调用失败或格式不合格都只重试一次；还不行就缺席，其他人继续。"""
    data = load(run)
    for n in range(1, data["rounds"] + 1):
        if str(n) not in data["state"]:
            if n > 1 and len(rt.active_seats(data, n)) < 2:
                say("只剩一席，不再互看")
                break
            plus("round", run, n)
        while True:
            errors = call_seats(run, n)
            plus("check", run, n)
            data = load(run)
            left = {s: st for s, st in data["state"][str(n)].items() if st["status"] not in ("accepted", "failed")}
            if not left:
                break
            for seat, st in left.items():
                why = errors.get(seat) or "；".join(st.get("problems") or ["没有完成"])
                if st["attempt"] < 2:
                    say(f"第{n}轮 {seat}：{why}，重试一次")
                    plus("round", run, n, "--retry", seat)
                else:
                    plus("failed", run, n, seat, "--reason", why)
    plus("digest", run)


def plus_next(run: Path) -> str:
    return (f"整理材料：{run / 'digest-input.md'}\n各席终稿：{run}/r<最后一轮>/<席位>.md\n"
            f"请填写：{run / 'digest.md'}\n"
            f"填完运行：python3 -I {rt.SCRIPT} finish {run} --summary-only\n"
            f"然后把 {run / 'reply.md'} 原样发给用户，并附上 {run / 'final.md'}")


# ---------- Lite：rtl.py 自己会跑完 ----------

def lite_next(run: Path) -> str:
    return f"请把 {run / 'summary.md'} 原样发给用户，并附上 {run / 'final.md'}"


# ---------- 保存的设置：各宿主的设置页和 new 都读这一份 ----------

def roles() -> list[dict]:
    """Plus 的六种分工；brief 就是写进任务里的原话。"""
    rows = [(s, *rt.seat_focus(s).split("：", 1)) for s in topic.SEAT_LETTERS]
    return [{"seat": seat, "name": name, "brief": brief} for seat, name, brief in rows]


def saved_config() -> dict | None:
    """用户保存的 {mode, rounds, seats, roles}；没保存过，或存的内容已经用不了，返回 None。roles 是 Pro 的裁判和终稿复查，没指定的不写。"""
    value = topic.read_settings(WORKSPACE / "settings.json").get("discuss")
    try:
        return {"mode": topic.validate_mode(value["mode"]), "rounds": value["rounds"], "seats": topic.validate(value["seats"], value["rounds"]),
                "roles": topic.validate_roles(value.get("roles"))}
    except (KeyError, TypeError, ValueError):
        return None


def save_config(value: dict) -> None:
    path = WORKSPACE / "settings.local.json"
    data = {**topic.read_settings(path), "discuss": value}  # 保留文件里的其他设置
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def wanted(a) -> dict:
    """命令行写明的优先，没写的用保存的。--seat 只要写了，就是完整阵容；--judge、--review 写成空的，就改回自动。"""
    base = saved_config() or {}
    mode, rounds = a.mode or base.get("mode"), base.get("rounds") if a.rounds is None else a.rounds
    models = a.seat or [f"{s}={m}" for s, m in base.get("seats", {}).items()]
    if not mode or rounds is None or not models:
        die("还没有保存阵容，这次要写全 --mode、--rounds 和每个 --seat")
    chosen, rounds = topic.resolve({"seats": {}}, models=models, rounds=rounds)
    given = {k: getattr(a, k) for k in topic.ROLE_LABELS if getattr(a, k) is not None}
    return {"mode": mode, "rounds": rounds, "seats": chosen, "roles": topic.validate_roles({**base.get("roles", {}), **given})}


# ---------- 命令 ----------

def cmd_models(a) -> None:
    groups = seats.catalog()
    if a.json:
        print(json.dumps(groups, ensure_ascii=False, indent=1))
        return
    for g in groups:
        print(g["label"] + (f"：不可用（{g['unavailable']}）" if g["unavailable"] else ""))
        for m in g["models"]:
            print(f"  {m['id']}  {m['note']}")


def cmd_config(a) -> None:
    if a.mode or a.seat or any(x is not None for x in (a.rounds, a.judge, a.review)):
        save_config(wanted(a))
    saved = saved_config()
    if a.json:
        print(json.dumps({"saved": saved, "roles": roles(), "pro_roles": pro.seat_roles(), "min_seats": topic.MIN_SEATS, "max_rounds": topic.MAX_ROUNDS},
                         ensure_ascii=False, indent=1))
    elif saved:
        mode, own = saved["mode"], saved["roles"]
        names = {r["seat"]: f" {r['name']}" for r in {"plus": roles, "pro": pro.seat_roles}.get(mode, list)()}
        say(f"{NAMES[mode]}，{'最多 ' if mode == 'pro' else ''}{saved['rounds']} 轮")
        say("\n".join(f"{s}{names.get(s, '')}：{m}" for s, m in saved["seats"].items()))
        say(f"Pro 的裁判：{own.get('judge') or '自动，优先选没参加讨论的厂商'}\nPro 的终稿复查：{own.get('review') or '和裁判相同'}")
    else:
        say("还没有保存阵容。")


def cmd_new(a) -> None:
    question = Path(a.question_file).read_text(encoding="utf-8").strip()
    if not question:
        die("问题是空的")
    items, want = materials.load(a.material or []), wanted(a)
    mode, rounds, chosen = want["mode"], want["rounds"], want["seats"]
    extra = want["roles"] = pro.fill_roles(chosen, want["roles"]) if mode == "pro" else {}
    for model in (*chosen.values(), *extra.values()):
        cli = model.partition("/")[0] if seats.handles(model) else "openclaw"
        if not shutil.which(cli):
            die(f"{model} 用不了：本机没有 {cli} 命令。型号写成「入口/型号」，可选的用 models 查看")
    settings = {**rtl.DEFAULTS, **topic.read_settings(WORKSPACE / mode / "settings.json"), "seats": chosen}
    now = datetime.now(ZoneInfo(settings["timezone"]))  # 三种模式用同一时区命名，场次才能按名字排先后
    run = WORKSPACE / RUNS[mode] / f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    if mode == "pro":
        pro.create(run, question, want, items, now, a.type, a.deliverable, a.fixed, a.offline)
        calls, after = pro.expected_calls(chosen, rounds, a.fixed, a.offline), pro.first_steps(run)
    else:
        if mode == "lite":
            run = rtl.new_run(question, settings, rounds)
        else:
            plus("new", run, "--delivery", "text", "--rounds", rounds, "--seats", ",".join(chosen),
                 *(x for s, m in chosen.items() for x in ("--model", f"{s}={m}")))
            (run / "question.md").write_text(f"# 问题\n\n{question}\n\n提问日期：{now:%Y-%m-%d}\n", encoding="utf-8")
            if limits := length.extract_constraint(question, require_per_seat=True):
                data = load(run)
                data.update(constraints=limits, constraints_status="question")
                rt.save_run(run, data)
        listed = "；".join(f"{path.stem} {name}" for path, name in materials.save(run, items))
        if listed:  # 这里只列名字，报告里会照抄；原文由引擎接在每份任务的问题后面
            with (run / "question.md").open("a", encoding="utf-8") as f:
                f.write(f"\n附带材料：{listed}\n")
        calls = len(chosen) * (rounds + (mode == "lite" and settings["stance_check"]))
        after = f"开始：python3 -I {SCRIPT} run {run}"
    say(f"已建 {NAMES[mode]} 场次：{'，'.join(f'{s} {m}' for s, m in chosen.items())}"
        + (f"；裁判 {extra['judge']}" if extra else "") + (f"；终稿复查 {extra['review']}" if extra and a.deliverable else "")
        + f"；{'最多 ' if extra and not a.fixed else ''}{rounds} 轮，预计调用 {calls} 次"
        + f"（{'补充核验、' if extra else ''}{'终稿整理与复查、' if extra and a.deliverable else ''}失败重试另计）\n场次目录：{run}\n{after}")


def cmd_run(a) -> None:
    run = pick(a.run)
    if mode_of(run) == "pro":
        die("Pro 要一批一批地跑，批与批之间由主持核验证据：用 batch，流程见 engines/pro/MODE.md")
    lite, started = mode_of(run) == "lite", time.monotonic()
    with runner.running(run):
        (rtl.run_all if lite else play_plus)(run)
        say(f"完成，用时约 {max(1, round((time.monotonic() - started) / 60))} 分钟。\n{(lite_next if lite else plus_next)(run)}")


def cmd_batch(a) -> None:
    run = pick(a.run)
    if mode_of(run) != "pro":
        die("batch 只用于 Pro；Lite 和 Plus 用 run")
    with runner.running(run):
        sys.exit(0 if pro.batch(run, a.tasks, a.set or [], say) else 1)


def cmd_stop(a) -> None:
    run = pick(a.run)
    pid = runner.pid(run)
    if not pid:
        die("这一场没有在跑")
    os.kill(pid, signal.SIGTERM)
    say(f"已停止，收到的答案都已保存：{run}\n要接着做：{resume(run)}")


def progress(run: Path, st: dict) -> str:
    """一席在这一轮做到哪了：Lite 记 ok 和 finished_at，Plus 记 status。"""
    if st.get("ok") or st.get("status") == "accepted":
        return "通过"
    if st.get("finished_at") or st.get("status") == "failed":
        return "缺席"
    return "已收到" if st.get("status") == "dispatched" and (run / st["out"]).is_file() else "还没有"


def describe(run: Path) -> str:
    data, mode, report = load(run), mode_of(run), run / "final.md"
    if mode == "pro":
        lines = pro.describe(data)
    else:
        lines = [f"{'，'.join(f'{s} {m}' for s, m in data['seats'].items())}；共 {data['rounds']} 轮"]
        for n, rows in sorted(data["state"].items()):
            lines.append(f"第{n}轮：" + "，".join(f"{s} {progress(run, st)}" for s, st in rows.items()))
    # Plus 里缺席的不再试，首轮全缺席就没有能接着做的；Lite 会重试
    nobody = mode == "plus" and {st["status"] for st in data["state"].get("1", {}).values()} == {"failed"}
    lines.append("正在跑" if runner.pid(run) else f"已结束，报告：{report}" if report.is_file() else
                 "已取消" if data.get("status") == "cancelled" else
                 "没有一席完成，要重新开一场" if nobody else f"没有在跑。要接着做：{resume(run)}")
    return f"{NAMES[mode]} {run}\n  " + "\n  ".join(lines)


def cmd_status(a) -> None:
    found = [pick(a.run)] if a.run else [r for i, r in enumerate(all_runs()) if i < 3 or runner.pid(r)]
    say("\n".join(map(describe, found)) or "还没有开过圆桌。")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="discuss.py", description="跑 Roundtable 的 Lite、Plus 和 Pro 场次")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("models", help="本机可选的型号")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_models)
    for name, func, text in (("config", cmd_config, "查看或保存默认的模式、轮数和阵容"), ("new", cmd_new, "建一场；不调用模型")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--mode", choices=tuple(NAMES))
        s.add_argument("--rounds", type=int, help="1–5。Pro 是上限，证据够了会提前裁决")
        s.add_argument("--seat", action="append", metavar="A=入口/型号", help="写了就是完整阵容，每位讨论者写一次")
        s.add_argument("--judge", metavar="入口/型号", help="Pro 的裁判；写成空的就是自动选")
        s.add_argument("--review", metavar="入口/型号", help="Pro 的终稿复查；写成空的就和裁判相同")
        s.set_defaults(func=func)
        if name == "new":
            s.add_argument("--question-file", required=True)
            s.add_argument("--material", action="append", metavar="文件", help="用户给的材料，文本文件；可以写多次")
            s.add_argument("--type", choices=pro.tasks.QTYPES, default="决策", help="Pro 的问题类型")
            s.add_argument("--deliverable", action="store_true", help="Pro：要交付一份成品，例如文稿或方案")
            s.add_argument("--fixed", action="store_true", help="Pro：跑满 --rounds 轮，不提前裁决")
            s.add_argument("--offline", action="store_true", help="Pro：只分析所给的材料，不上网查证")
        else:
            s.add_argument("--json", action="store_true")
    for name, func, text in (("run", cmd_run, "跑完一场 Lite 或 Plus"), ("batch", cmd_batch, "Pro：跑一批任务"),
                             ("stop", cmd_stop, "停止正在跑的一场"), ("status", cmd_status, "查看进度")):
        s = sub.add_parser(name, help=text)
        s.add_argument("run", nargs="?" if name in ("stop", "status") else None, help="场次目录")
        s.set_defaults(func=func)
        if name == "batch":
            s.add_argument("tasks", nargs="+", help="R0、R1…（整轮）、R0-B（一席）、HELPER-R1、VERIFY-1、FINAL-A、JUDGE、REVIEW")
            s.add_argument("--set", action="append", metavar="KEY=VALUE", help="QUESTION、MATERIALS、DIRECTION、MODEL、LAST，含义见 scripted.md")
    a = p.parse_args(argv)
    try:
        a.func(a)
    except (OSError, RuntimeError, ValueError, pro.common.UsageError) as exc:
        die(str(exc))


if __name__ == "__main__":
    main()
