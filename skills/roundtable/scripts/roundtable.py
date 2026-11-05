#!/usr/bin/env python3
"""Roundtable 统一入口：决定本话题用哪种模式（Lite / Plus / Pro），汇总三种模式的场次，统一测试与发布。

在智能体工作区根目录运行：python3 -I skills/roundtable/scripts/roundtable.py <命令>
  route --session-key KEY [--mode lite|plus|pro]  本话题的模式、阵容和下一步要读的流程文件（JSON）
  status [--session-key KEY]                    三种模式的场次，最近的在前
  test                                          共用模块和三种模式的全部测试
  release [--force] [--skip-tests]              测试通过后把唯一版本打包到 exports/
  verify-release                                核对当前文件与发布记录是否一致
"""
import argparse
import json
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve()
SKILL_DIR = SCRIPT.parents[1]   # skills/roundtable
WORKSPACE = SCRIPT.parents[3]   # 智能体工作区根目录
sys.path.insert(0, str(SCRIPT.parent))
import topic_selection as topic  # noqa: E402

MODE_FILES = {m: f"skills/roundtable/engines/{m}/MODE.md" for m in topic.MODES}
RUN_ROOTS = {"lite": "lite/runs", "plus": "plus/runs", "pro": "pro/debates"}
LITE_START = "python3 -I skills/roundtable/engines/lite/scripts/rtl.py start --session-key {key}"


def mode_defaults(mode):
    """各模式自己的默认阵容与轮数；Pro 另有裁判与终稿复查。"""
    if mode == "pro":
        d = json.loads((WORKSPACE / "pro" / "team-settings.json").read_text(encoding="utf-8"))["discussion"]
        return {"seats": d["seats"], "rounds": min(topic.MAX_ROUNDS, d.get("max_debate_rounds", 2) + 1),
                "roles": {"judge": d.get("judge"), "review": d.get("review_model") or d.get("judge")}}
    data = json.loads((WORKSPACE / mode / "settings.json").read_text(encoding="utf-8"))
    return {"seats": data["seats"], "rounds": data["rounds"], "roles": {}}


def runs(session_key=None):
    """三种模式的场次（目录名以 YYYYMMDD-HHMM 开头，按名倒序即最近在前）。"""
    out = []
    for mode, rel in RUN_ROOTS.items():
        root = WORKSPACE / rel
        if not root.is_dir():
            continue
        for d in root.iterdir():
            f = d / "run.json"
            if not f.is_file():
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if session_key and data.get("session_key") != session_key:
                continue
            if mode == "lite":
                finished = data.get("status") not in ("created", "pending", "running")
            elif mode == "plus":
                finished = bool(data.get("finished_at"))
            else:
                finished = (d / "final.md").is_file()
            out.append({"mode": mode, "path": f"{rel}/{d.name}", "finished": finished})
    return sorted(out, key=lambda r: r["path"].rsplit("/", 1)[1], reverse=True)


def cmd_route(a):
    try:
        selection = topic.load_selection(WORKSPACE, topic.AGENT_ID, a.session_key)
        mode = topic.resolve_mode(topic.default_mode(WORKSPACE), selection, a.mode)
        base = mode_defaults(mode)
        seats, rounds = topic.resolve(base, selection)
        roles = topic.resolve_roles(base["roles"], selection) if mode == "pro" else {}
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    mine = runs(a.session_key)
    out = {
        "mode": mode, "mode_name": topic.MODE_NAMES[mode],
        "mode_source": "text" if a.mode else ("topic" if selection and selection.get("mode") else "default"),
        "seats": seats, "rounds": rounds, "rounds_source": "topic" if selection else "default", "roles": roles,
        "read": MODE_FILES[mode],
        "latest_run": mine[0] if mine else None,
        "unfinished_runs": [r for r in mine if not r["finished"]],
    }
    if mode == "lite":
        out["command"] = LITE_START.format(key=a.session_key)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def cmd_status(a):
    rows = runs(a.session_key)
    if not rows:
        print("没有场次记录")
        return 0
    for r in rows[:40]:
        print(f"{topic.MODE_NAMES[r['mode']]:<4}  {'已结束' if r['finished'] else '未结束'}  {r['path']}")
    return 0


def _release():
    sys.path.insert(0, str(SKILL_DIR / "engines" / "pro" / "scripts"))
    from mad import release  # noqa: E402
    return release


def cmd_test(a):
    code, tail = _release().run_tests()
    print(tail)
    return code


def cmd_release(a):
    busy = [r["path"] for r in runs() if r["mode"] == "lite" and not r["finished"]]
    if busy and not a.force:
        print("Lite 还有未结束的场次，先等它们结束再发布（或加 --force）：" + "、".join(busy))
        return 2
    rel = _release()
    try:
        print(rel.cmd_release(force=a.force, skip_tests=a.skip_tests))
    except rel.UsageError as exc:
        print(exc)
        return 2
    return 0


def cmd_verify(a):
    code, text = _release().cmd_verify_release()
    print(text)
    return code


def main(argv=None):
    p = argparse.ArgumentParser(description="Roundtable 统一入口")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("route")
    s.add_argument("--session-key", required=True)
    s.add_argument("--mode", choices=topic.MODES)
    s.set_defaults(func=cmd_route)
    s = sub.add_parser("status")
    s.add_argument("--session-key")
    s.set_defaults(func=cmd_status)
    sub.add_parser("test").set_defaults(func=cmd_test)
    s = sub.add_parser("release")
    s.add_argument("--force", action="store_true")
    s.add_argument("--skip-tests", action="store_true")
    s.set_defaults(func=cmd_release)
    sub.add_parser("verify-release").set_defaults(func=cmd_verify)
    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
