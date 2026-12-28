#!/usr/bin/env python3
"""Roundtable Pro 运行工具（v10）。在辩论工作区根目录执行：

  python3 -I skills/roundtable/engines/pro/scripts/debate.py <命令> …

场次：init  max-rounds  stage  note  problem-version  status  cancel
任务：task  dispatched  accept  failed  freeze
核验：quotes
裁决：judge-input  verdict  fix  reveal
交付：audit  check
维护：release  verify-release

每个命令加 -h 查看参数。规则见 SKILL.md，文件格式见 references/formats.md。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mad import check, common, judge, quotes, release, tasks  # noqa: E402


def _sets(items):
    out = {}
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep:
            raise common.UsageError(f"--set 要写成 KEY=VALUE：{item}")
        out[key.strip().upper()] = value
    return out


def main(argv=None):
    p = argparse.ArgumentParser(prog="debate.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("init", help="建场次目录、run.json、问题包与台账模板、log.md")
    a.add_argument("run")
    a.add_argument("--type", required=True, help="事实核查/决策/技术设计/预测")
    a.add_argument("--deliverable", required=True, choices=["是", "否"], help="产出型：是/否")
    a.add_argument("--seats", help="席位，默认按 team-settings.json，例如 A,B")
    a.add_argument("--max-rounds", type=int, help="本场辩论轮数上限（用户本次指定时用；缺省按设置）")
    a.add_argument("--rounds", type=int, help="本场固定总轮数 1–5，含 R0 独立作答，不含裁判/复查")
    a.add_argument("--model", action="append", help="本场模型覆盖，席位=provider/model")
    a.add_argument("--session-key", help="读取本话题下拉框选择，冻结到本场")
    a.add_argument("--judge", help="本场裁判模型 provider/model（覆盖话题选择与默认设置）")
    a.add_argument("--review", help="本场终稿复查模型 provider/model（覆盖话题选择与默认设置）")
    a.add_argument("--force", action="store_true")

    a = sub.add_parser("material-scope", help="派发前登记必要事实的资料范围")
    a.add_argument("run")
    a.add_argument("scope", choices=tasks.MATERIAL_SCOPES)
    a.add_argument("--reason", required=True)
    a.add_argument("--gaps", default="")

    a = sub.add_parser("max-rounds", help="修改本场辩论轮数上限（用户中途改要求时）")
    a.add_argument("run")
    a.add_argument("n", type=int)
    a.add_argument("--reason", required=True, help="为什么改，会写进日志")

    a = sub.add_parser("task", help="渲染任务包并登记一次尝试，输出 sessions_spawn 参数")
    a.add_argument("run")
    a.add_argument("task_id", help="HELPER-B / R0-A / R1-A / FINAL-A / VERIFY-1 / JUDGE / REVIEW")
    a.add_argument("--retry", action="store_true", help="上次中断或不合格时重试一次")
    a.add_argument("--set", action="append", help="模板变量，如 DIRECTION=… QUESTION=… MATERIALS=… MODEL=… LAST=1 NEW_MATERIALS=1")
    a.add_argument("--host", action="store_true", help="主持代裁（只用于 JUDGE，裁判失败后）")
    a.add_argument("--return", dest="judge_return", action="store_true", help="退回核验后的重新裁决（只用于 JUDGE）")
    a.add_argument("--redo", action="store_true", help="替换已验收的结果（如复查“不可交付”后重新复查），开新的一代")
    a.add_argument("--reason", default="", help="--redo 的原因，会写进日志")
    a.add_argument("--force", action="store_true")

    a = sub.add_parser("dispatched", help="记录派发回执")
    a.add_argument("run")
    a.add_argument("task_id")
    a.add_argument("--resolved", required=True, help="回执里的 resolvedModel")
    a.add_argument("--run-id", required=True, help="回执里的 runId")
    a.add_argument("--requested")

    a = sub.add_parser("accept", help="验收最近一次尝试；通过则定为正式稿（退出码 3 表示未通过）")
    a.add_argument("run")
    a.add_argument("task_id")
    a.add_argument("--attempt", type=int)

    a = sub.add_parser("failed", help="登记失败（额度、鉴权、配置、取消、中断等）")
    a.add_argument("run")
    a.add_argument("task_id")
    a.add_argument("--kind", required=True, choices=list(tasks.FAIL_KINDS))
    a.add_argument("--reason", required=True)

    a = sub.add_parser("cancel", help="取消本场后续派发和验收；在途成员需由宿主停止")
    a.add_argument("run")
    a.add_argument("--reason", default="用户取消")

    a = sub.add_parser("freeze", help="冻结第 n 轮辩论的输入（--cancel 撤销还没派发的一轮）")
    a.add_argument("run")
    a.add_argument("n", type=int)
    a.add_argument("--disputes", help="争议清单文件，缺省为 <场次>/disputes-r<n>.md")
    a.add_argument("--lite", default="", help="收精简台账的席位，如 C")
    a.add_argument("--pack", action="store_true", help="附上已验收的 packs/r<n>.md")
    a.add_argument("--cancel", action="store_true", help="撤销这一轮的冻结（决定不开这一轮时）")
    a.add_argument("--force", action="store_true")

    a = sub.add_parser("stage", help="记录阶段")
    a.add_argument("run")
    a.add_argument("name")
    a.add_argument("status", choices=list(common.STAGE_STATUSES))
    a.add_argument("--note", default="")
    a.add_argument("--novelty", type=int)
    a.add_argument("--contrib", type=int)

    a = sub.add_parser("note", help="在事件记录里追加说明")
    a.add_argument("run")
    a.add_argument("text")

    a = sub.add_parser("problem-version", help="切换到 problem-v<n>.md")
    a.add_argument("run")
    a.add_argument("version", type=int)

    a = sub.add_parser("status", help="列出场次与未结束的成员；给出场次目录时显示该场详情")
    a.add_argument("path", nargs="?", help="场次目录（显示详情）或存放场次的目录，缺省为工作区 debates/")
    a.add_argument("--root", help="同 path，兼容旧写法")

    a = sub.add_parser("quotes", help="批量机械核对逐字摘录（--round N 核对该轮全部已验收的证据文件）")
    a.add_argument("run")
    a.add_argument("files", nargs="*", help="证据文件 .evidence.jsonl（相对路径按场次目录解析；旧格式席位稿 .md 也可以）")
    a.add_argument("--round", dest="round_n", type=int, help="核对第 N 轮全部已验收的证据文件，报告缺省写 verify/rN.md")
    a.add_argument("--out", help="报告路径，缺省 verify/rN.md 或 verify/quotes-<文件名>.md")
    a.add_argument("--allow-host", action="append", default=[], help="显式放行的内网主机或 IP")
    a.add_argument("--allow-root", action="append", default=[], help="额外授权的本机资料目录")
    a.add_argument("--base", action="append", default=[], help="旧格式相对路径的根目录")

    a = sub.add_parser("judge-input", help="生成匿名裁判材料并预检")
    a.add_argument("run")
    a.add_argument("--sources", default="", help="附来源快照的台账证据编号，如 E3,E7；主持补充的写成 E8=<链接或路径>")
    a.add_argument("--reshuffle", action="store_true", help="重新随机分配方案甲乙丙（按席位数，最多到己）")
    a.add_argument("--redact", action="append", default=[], help="从裁判材料里删除这段文字（换成［已删除］），可写多次")
    a.add_argument("--allow-root", action="append", default=[], help="来源快照额外授权的本机资料目录")
    a.add_argument("--allow-host", action="append", default=[], help="来源快照显式放行的内网主机")

    a = sub.add_parser("verdict", help="按判定表计算档位，写 verify/verdict.json")
    a.add_argument("run")

    a = sub.add_parser("fix", help="记录必须修正项的处理")
    a.add_argument("run")
    a.add_argument("mid")
    a.add_argument("status", choices=["done", "rejected"])
    a.add_argument("--reason", default="")

    a = sub.add_parser("reveal", help="裁决结束后把匿名映射写入 log.md")
    a.add_argument("run")

    a = sub.add_parser("audit", help="生成审计附录（--write 写入 final.md）")
    a.add_argument("run")
    a.add_argument("--write", action="store_true")

    a = sub.add_parser("check", help="整场自检（有 FAIL 时退出码 1）")
    a.add_argument("run")
    a.add_argument("--judge-input-only", action="store_true")

    a = sub.add_parser("release", help="测试、打包唯一版本、写 RELEASE.json、旧包移入回收站")
    a.add_argument("--out-dir")
    a.add_argument("--force", action="store_true")
    a.add_argument("--skip-tests", action="store_true")

    sub.add_parser("verify-release", help="核对当前文件与 RELEASE.json 是否一致")

    args = p.parse_args(argv)
    try:
        c = args.cmd
        if c == "init":
            seats = [x.strip() for x in args.seats.split(",")] if args.seats else None
            print(tasks.cmd_init(args.run, args.type, args.deliverable == "是", seats, args.force, args.max_rounds,
                                 models=args.model, session_key=args.session_key, rounds=args.rounds,
                                 judge=args.judge, review=args.review))
        elif c == "material-scope":
            print(tasks.cmd_material_scope(args.run, args.scope, args.reason, args.gaps))
        elif c == "max-rounds":
            print(tasks.cmd_max_rounds(args.run, args.n, args.reason))
        elif c == "task":
            print(tasks.cmd_task(args.run, args.task_id, _sets(args.set), args.retry, args.force, args.host, args.judge_return,
                                 args.redo, args.reason))
        elif c == "dispatched":
            print(tasks.cmd_dispatched(args.run, args.task_id, args.resolved, args.run_id, args.requested))
        elif c == "accept":
            code, msg = tasks.cmd_accept(args.run, args.task_id, args.attempt)
            print(msg)
            return code
        elif c == "failed":
            print(tasks.cmd_failed(args.run, args.task_id, args.kind, args.reason))
        elif c == "cancel":
            print(tasks.cmd_cancel(args.run, args.reason))
        elif c == "freeze":
            lite = [x.strip() for x in args.lite.split(",") if x.strip()]
            print(tasks.cmd_freeze(args.run, args.n, args.disputes, lite, args.pack, args.force, args.cancel))
        elif c == "stage":
            print(tasks.cmd_stage(args.run, args.name, args.status, args.note, args.novelty, args.contrib))
        elif c == "note":
            print(tasks.cmd_note(args.run, args.text))
        elif c == "problem-version":
            print(tasks.cmd_problem_version(args.run, args.version))
        elif c == "status":
            print(tasks.cmd_status(args.path or args.root))
        elif c == "quotes":
            text, counts, errors = quotes.run(args.run, args.files, args.out, args.allow_host, args.allow_root, args.base,
                                              args.round_n)
            print(text)
        elif c == "judge-input":
            code, msg = judge.cmd_judge_input(args.run, [x for x in args.sources.split(",") if x.strip()], args.reshuffle,
                                              redact=args.redact, allow_roots=args.allow_root, allow_hosts=args.allow_host)
            print(msg)
            return code
        elif c == "verdict":
            print(judge.cmd_verdict(args.run))
        elif c == "fix":
            print(judge.cmd_fix(args.run, args.mid, args.status, args.reason))
        elif c == "reveal":
            print(judge.cmd_reveal(args.run))
        elif c == "audit":
            print(check.cmd_audit(args.run, args.write))
        elif c == "check":
            code, msg, _ = check.run_check(args.run, args.judge_input_only)
            print(msg)
            return code
        elif c == "release":
            print(release.cmd_release(args.out_dir, args.force, args.skip_tests))
        elif c == "verify-release":
            code, msg = release.cmd_verify_release()
            print(msg)
            return code
    except common.UsageError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
