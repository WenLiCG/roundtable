"""整场自检（check）与审计附录（audit）。

FAIL = 阻断：不能宣称裁决有效或已交付，只能交“未完成”报告；
WARN = 降级或需要说明：final.md 的“流程完整度”要写明；
NOTE = 提示：人工确认即可。
"""
import glob
import json
import os
import re

from . import common, judge, tasks

PROBLEM_HEADINGS = ["原始问题", "问题类型", "交付要求", "硬约束", "已知事实与日期", "用户偏好", "参考资料",
                    "什么算证据", "预先登记", "运行设置"]
LEGACY_PROBLEM_HEADINGS = PROBLEM_HEADINGS[:-1] + ["预算"]
FINAL_HEADINGS = ["直接回答", "状态", "流程完整度", "结论与理由", "关键依据", "重要分歧与少数意见", "改判条件",
                  "设计选择清单", "审计附录"]
FINAL_CONTENT = ["直接回答", "状态", "流程完整度", "结论与理由", "关键依据", "改判条件"]
LEGACY_FINAL_HEADINGS = ["状态", "结论与理由", "关键依据", "一致类型与独立性等级", "重要分歧与少数意见", "改判条件",
                         "设计选择清单", "运行信息"]
LOG_HEADINGS = ["配置", "匿名映射", "事件记录"]
ID_IN_TEXT_RE = re.compile(r"(?<![A-Za-z0-9])[EK]\d+[a-z]?(?![0-9A-Za-z])")
HARD_STAGES = ("P0", "R0 验收", "裁决", "交付")


class Findings:
    def __init__(self):
        self.items = []
        self.degrade = []

    def fail(self, msg):
        self.items.append(("FAIL", msg))

    def warn(self, msg, degrade=False):
        self.items.append(("WARN", msg))
        if degrade:
            self.degrade.append(msg)

    def note(self, msg):
        self.items.append(("NOTE", msg))

    def add(self, level, msg):
        {"FAIL": self.fail, "WARN": self.warn, "NOTE": self.note}[level](msg)

    def count(self, level):
        return sum(1 for lvl, _ in self.items if lvl == level)


def claude_memory_dir(workspace=None):
    ws = os.path.abspath(workspace or common.WORKSPACE)
    return os.path.join(os.path.expanduser("~/.claude/projects"), re.sub(r"[/.]", "-", ws), "memory")


def _integrity(final):
    body = re.sub(r"^[\s\-*>#：:]+", "", common.strip_md(common.section(final, "流程完整度") or ""))
    for word in ("未完成", "降级", "完整"):
        if body.startswith(word):
            return word
    return None


def _cjk_len(text):
    return len(re.findall(r"[一-鿿]", text or "")) + len(re.findall(r"[A-Za-z0-9]+", text or ""))


def _check_final(f, final, status_max, qtype, legacy=False):
    heads = common.sections(final)
    need = LEGACY_FINAL_HEADINGS if legacy else FINAL_HEADINGS
    missing = [h for h in need if h not in heads]
    if missing:
        (f.warn if legacy else f.fail)(f"final.md 缺少标题：{'、'.join(missing)}")
    status = common.find_status(heads.get("状态", ""))
    if not status:
        f.fail("final.md 的“状态”一节没写三档状态之一")
    elif status_max and common.status_rank(status) > common.status_rank(status_max):
        f.fail(f"final.md 写的“{status}”高于允许的上限“{status_max}”")
    if legacy:
        return status
    empty = [h for h in FINAL_CONTENT if h in heads and not common.nonempty_section(final, h)]
    if empty:
        f.fail(f"final.md 这些节是空的：{'、'.join(empty)}")
    if re.search(r"决策|技术设计", qtype or "") and "自测方案" not in heads:
        f.warn("决策/设计题没有“自测方案”：没有证据空缺时在结论里说明")
    direct = heads.get("直接回答", "")
    if _cjk_len(direct) > 150:
        f.warn(f"“直接回答”约 {_cjk_len(direct)} 字，规则是不超过 150 字")
    if ID_IN_TEXT_RE.search(direct):
        f.warn("“直接回答”里出现了 K#/E# 编号：用户读不懂，改成白话")
    return status


def _evidence_outputs(run):
    """所有已验收尝试里的证据文件（相对路径）。"""
    out = []
    for tid, t in run["tasks"].items():
        a = tasks.accepted_attempt(t)
        if a:
            out += [o["rel"] for o in a["outputs"] if o.get("evidence_prefix")]
    return sorted(set(out))


def _nonempty_lines(path):
    return sum(1 for l in (common.read(path, "") or "").splitlines() if l.strip())


def check_v10(run_dir, run, f):
    if warning := tasks.fixed_round_warning(run):
        f.warn(warning, degrade=True)
    s, deliverable = run["settings"], run["deliverable"]
    absp = lambda rel: os.path.join(run_dir, rel)
    T = run["tasks"]
    acc = lambda tid: tasks.accepted_attempt(T.get(tid))
    # 问题包与日志
    prob = common.read(common.problem_path(run_dir, run))
    if not prob:
        f.fail("缺少问题包")
        prob = ""
    missing = [h for h in PROBLEM_HEADINGS if h not in common.sections(prob)]
    if missing:
        f.fail(f"问题包缺少标题：{'、'.join(missing)}")
    qtype = common.strip_md(common.section(prob, "问题类型") or "")
    flag = re.search(r"产出型\s*[:：]\s*(是|否)", qtype)
    if not flag:
        f.fail("问题包“问题类型”一节没写“产出型：是/否”")
    elif (flag.group(1) == "是") != deliverable:
        f.fail("run.json 与 problem.md 对“产出型”的记录不一致")
    log = common.read(absp("log.md"), "") or ""
    lmiss = [h for h in LOG_HEADINGS if h not in common.sections(log)]
    if lmiss:
        f.fail(f"log.md 缺少标题：{'、'.join(lmiss)}")
    # 每个任务的尝试
    judge_gens = set()
    for tid, t in T.items():
        for a in t["attempts"]:
            if a["status"] == "dispatched":
                f.fail(f"{tid} 第{a['n']}次派发后既没验收也没登记故障（成员可能还在运行）")
            elif a["status"] == "rendered":
                f.note(f"{tid} 第{a['n']}次只渲染、没有派发")
        a = tasks.accepted_attempt(t)
        if not a:
            continue
        for rel, h in a.get("hashes", {}).items():
            if not os.path.exists(absp(rel)):
                f.fail(f"{rel} 验收后被删除")
            elif common.sha256_file(absp(rel)) != h:
                f.fail(f"{rel} 在验收后被改动（已验收稿不能覆盖）")
        for problem in tasks.verify_inputs(run_dir, a):
            f.fail(f"{tid}：{problem}")
        if not a.get("host"):
            if not a.get("resolved") or not a.get("child_run_id"):
                f.warn(f"{tid} 的派发记录缺回执模型或 runId", degrade=True)
            elif a.get("requested") and a["resolved"] != a["requested"]:
                f.warn(f"{tid}：实际模型 {a['resolved']} 与请求 {a['requested']} 不同", degrade=True)
        if tid == "JUDGE":
            judge_gens = {x["gen"] for x in t["attempts"] if x["status"] in ("accepted", "superseded")}
            redo = [x for x in t["attempts"] if x.get("redo") and x["status"] in ("accepted", "superseded")]
            if redo:
                f.warn(f"裁决重做过 {len(redo)} 次（{'；'.join(x.get('reason', '') for x in redo)}）", degrade=True)
    # 席位与轮次
    seats = list(s["seats"])
    present = []
    for seat in seats:
        if f"R0-{seat}" not in T:
            f.fail(f"没有派发 R0-{seat}")
        elif not acc(f"R0-{seat}"):
            f.warn(f"R0-{seat} 没有通过验收（缺席）", degrade=True)
        else:
            present.append(seat)
        model = s["seats"][seat]
        if tasks.retrieval_required(run) and not s["native_search"].get(model) and not acc(f"HELPER-{seat}"):
            f.warn(f"席位 {seat} 不能搜索，也没有检索员资料包：它的检索渠道只有已知网址", degrade=True)
    if len(present) < 2:
        f.warn("R0 有效席位不足两席：报告应称“单路分析 + 核验”，不称辩论", degrade=True)
    rounds = sorted(int(k) for k, r in run["rounds"].items() if not r.get("cancelled"))
    for n in rounds:
        rnd = run["rounds"][str(n)]
        inp = absp(f"r{n}-input")
        if not os.path.isdir(inp) or common.fingerprint_dir(inp) != rnd["fingerprint"]:
            f.fail(f"第 {n} 轮的冻结输入在冻结后被改动")
        for seat in rnd["seats"]:
            tid = f"R{n}-{seat}"
            if tid not in T:
                f.fail(f"第 {n} 轮名单里有席位 {seat}，但没有派发 {tid}（不开这一轮请用 freeze --cancel 撤销）")
            elif not acc(tid):
                f.warn(f"{tid} 没有通过验收（缺席）", degrade=True)
    for tid, t in T.items():
        if tid.startswith("HELPER-") and not tasks.accepted_attempt(t):
            f.warn(f"{tid} 没有交出合格资料包", degrade=True)
    # 阶段
    latest = {}
    for st in run["stages"]:
        latest[st["name"]] = st
    required = ["P0", "R0 验收", "V 核验", "分诊"]
    for n in rounds:
        required += [f"R{n} 验收", f"R{n} 核验"]
    required += ["裁决"] + (["合并", "终稿复查"] if deliverable else []) + ["交付"]
    for name in required:
        st = latest.get(name)
        if not st:
            f.fail(f"阶段记录缺少：{name}（跳过的也要记一行）")
        elif st["status"] not in common.TERMINAL_STAGES:
            f.fail(f"阶段“{name}”停在“{st['status']}”，不是终态")
        elif st["status"] == "失败":
            (f.fail if name in HARD_STAGES else lambda m: f.warn(m, degrade=True))(f"阶段“{name}”失败：{st.get('note')}")
        elif st["status"] in ("跳过", "降级"):
            f.warn(f"阶段“{name}”{st['status']}：{st.get('note')}", degrade=True)
    for name, st in latest.items():
        if name not in required and st["status"] == "降级":
            f.warn(f"阶段“{name}”降级：{st.get('note')}", degrade=True)
    # 摘录核对是否覆盖了全部已验收的证据文件
    covered = {}
    for out_rel, rec in (run.get("quotes") or {}).items():
        for rel, info in rec.get("files", {}).items():
            covered.setdefault(rel, set()).add(info.get("sha256"))
    ev_files = _evidence_outputs(run)
    for rel in ev_files:
        if common.sha256_or_none(absp(rel)) not in covered.get(rel, set()):
            f.fail(f"摘录核对没有覆盖 {rel}（或核对后文件被改动）：运行 debate.py quotes <场次> --round N")
    # 台账
    ledger = common.read(absp("ledger.md"), "") or ""
    ids = judge.ledger_ids(ledger)
    if not ids["K"]:
        f.fail("ledger.md 里没有任何 K# 主张行")
    if not ids["E"] and any(_nonempty_lines(absp(r)) for r in ev_files):
        f.fail("成员交了证据，但 ledger.md 里没有任何 E# 证据行")
    # 裁判材料
    ji = run.get("judge_input")
    if not ji:
        f.fail("没有生成裁判材料（debate.py judge-input）")
    else:
        if not os.path.isdir(absp("judge-input")) or common.fingerprint_dir(absp("judge-input")) != ji["fingerprint"]:
            f.fail("judge-input/ 在最后一次预检后被改动")
        if ji.get("fail"):
            f.fail("裁判材料的最后一次预检有 FAIL")
        if not os.path.exists(absp("verify/judge-input-check.txt")):
            f.fail("缺少 verify/judge-input-check.txt（派发前预检记录）")
        if judge.seat_states(run_dir, run) != ji.get("seats"):
            f.fail("裁判材料不是按各席最新的已验收稿生成的（生成之后又有稿件通过验收）：重新生成材料并重新裁决")
        expected = len(ji.get("seats", {})) if deliverable else None
        for lvl, msg in judge.scan_judge_input(run_dir, run, deliverable, expected):
            f.add(lvl, msg)
    # 裁决
    status_max, ja = None, acc("JUDGE")
    if not ja:
        f.fail("没有通过验收的裁决（包括主持代裁）")
    else:
        if ji and ja.get("judge_fp") != ji["fingerprint"]:
            f.fail("有效裁决读到的材料与最终预检的材料不同：需要按新材料重新裁决")
        if ja.get("host"):
            f.warn("主持代裁：档位最高“只能条件式推荐”", degrade=True)
        try:
            v = judge.compute_verdict(run_dir, run)
        except common.UsageError as e:
            f.fail(f"无法按判定表重算档位：{e}")
            v = None
        stored = json.loads(common.read(absp("verify/verdict.json"), "null") or "null")
        if v:
            status_max = v["status_max"]
            keys = ("judge_sha256", "chosen", "status_computed", "status_max", "caps")
            if not stored:
                f.fail("没有运行 debate.py verdict（档位计算）")
            elif any(stored.get(k) != v[k] for k in keys):
                f.fail("verify/verdict.json 与按当前 judge.md 重算的结果不一致（文件被改动或过期）：重新运行 verdict")
            for cap in v["caps"]:
                if not cap.startswith("主持代裁"):
                    f.warn(f"档位封顶：{cap}", degrade=True)
            if v["need_return"]:
                f.fail("台账异议涉及必要事实、需要退回核验，但还没退回重判")
            elif v["blocking_objections"]:
                f.warn("有涉及必要事实的台账异议没能退回（次数用完）：final.md 要写明", degrade=True)
            if v["record_only_objections"]:
                f.note(f"有 {len(v['record_only_objections'])} 条只涉及台账记法的异议（裁判判定不受影响），审计附录已列出")
            if v["label_mismatches"]:
                f.note(f"裁判自评标签与判定表计算不一致 {len(v['label_mismatches'])} 处（以计算为准）")
            unknown = [k for k in v["claim_ids"] if k not in ids["K"]]
            if unknown:
                f.fail(f"裁决里的主张 {'、'.join(unknown[:6])} 不在台账里：确认裁判没有自造主张")
    if not run.get("mapping_revealed"):
        f.warn("匿名映射还没写入 log.md（交付前运行 debate.py reveal）")
    elif os.path.exists(judge.host_map_path(run["run_id"])):
        f.note("映射已公开，但 .host/ 下的映射副本还在")
    for name in os.listdir(run_dir):
        if judge.MAPPING_FILE_RE.search(name):
            f.fail(f"场次目录里有 {name}：映射或状态副本不能放在成员能读到的场次目录")
    # 产出型
    if deliverable:
        ddir = absp("deliverable")
        files = [x for x in (os.listdir(ddir) if os.path.isdir(ddir) else []) if os.path.isfile(os.path.join(ddir, x))]
        if not files:
            f.fail("产出型缺少 deliverable/ 交付物")
        for x in files:
            if os.path.getsize(os.path.join(ddir, x)) == 0:
                f.fail(f"交付物 deliverable/{x} 是空文件")
            if x in ("review.md", "merge-notes.md"):
                f.fail(f"deliverable/{x} 放错位置：deliverable/ 只放交付物，{x} 放场次根目录")
        if not os.path.exists(absp("merge-notes.md")):
            f.fail("缺少 merge-notes.md（合并说明）")
        ra = acc("REVIEW")
        if not ra:
            f.fail("终稿复查没有通过验收")
        else:
            concl = tasks.review_conclusion(common.read(absp("review.md"), ""))
            changed = ra.get("inputs", {}).get("review_fp") != tasks.deliverable_fingerprint(run_dir)
            fixed = latest.get("复查修改", {}).get("status") == "完成"
            if concl == "不可交付":
                f.fail("复查结论是“不可交付”：改完后用 task REVIEW --redo 重新复查")
            elif concl == "修改后可交付" and not fixed:
                f.fail("复查结论是“修改后可交付”：改完后记录阶段“复查修改 完成”（引入新事实时重新复查）")
            elif concl == "可交付" and changed:
                f.fail("交付物或合并说明在复查之后被改动：改动后要重新复查（task REVIEW --redo）")
        for mid, fx in (run.get("fixes") or {}).items():
            if fx.get("status") == "pending":
                f.fail(f"必须修正项 {mid} 还没处理（debate.py fix）")
            elif fx.get("status") == "rejected" and fx.get("kind") == "事实":
                left = run["returns_used"] < s["max_judge_returns"]
                f.warn(f"事实类修正项 {mid} 未采纳：{fx.get('reason')}（final.md 要披露"
                       + ("；涉及推荐或硬约束的应先退回裁判一次" if left else "") + "）", degrade=True)
    mem = claude_memory_dir()
    if os.path.isdir(mem):
        extra = [x for x in os.listdir(mem) if x != "MEMORY.md"]
        if extra:
            f.warn(f"Claude 自动记忆目录里出现了文件：{'、'.join(extra[:5])}（成员可能写入了记忆，删除后再交付）")
        if os.access(mem, os.W_OK):
            f.note("Claude 自动记忆目录可写；建议保持只读（见 references/runtime.md）")
    # final.md
    final = common.read(absp("final.md"))
    if not final:
        f.fail("缺少 final.md")
        return
    _check_final(f, final, status_max, run.get("type"))
    integ = _integrity(final)
    blocking = f.count("FAIL")
    if not integ:
        f.fail("“流程完整度”一节要以“完整”“降级”或“未完成”开头")
    elif blocking and integ != "未完成":
        f.fail(f"有 {blocking} 项阻断，“流程完整度”必须写“未完成”并说明原因")
    elif f.degrade and integ == "完整":
        f.fail("有降级项，但“流程完整度”写了“完整”：" + "；".join(f.degrade[:3]))


def check_legacy(run_dir, f):
    f.note("旧格式场次（没有 run.json）：作为历史样本检查；派发前预检等时序项只能标“历史未验证”")
    run_id = os.path.basename(run_dir)
    for name in os.listdir(run_dir):
        if judge.MAPPING_FILE_RE.search(name):
            f.fail(f"场次目录里有 {name}：映射或状态副本放在成员能读到的场次目录")
    prob = common.read(os.path.join(run_dir, "problem.md"), "") or ""
    missing = [h for h in LEGACY_PROBLEM_HEADINGS if h not in common.sections(prob)]
    if missing:
        f.fail(f"问题包缺少标题：{'、'.join(missing)}")
    qtype = common.strip_md(common.section(prob, "问题类型") or "")
    deliverable = bool(re.search(r"产出型\s*[:：]\s*是", qtype))
    rounds = sorted((d for d in os.listdir(run_dir) if re.fullmatch(r"r\d+", d) and os.path.isdir(os.path.join(run_dir, d))),
                    key=lambda d: int(d[1:]))
    last_seats = []
    for rd in rounds:
        seats = sorted(x[:-3] for x in os.listdir(os.path.join(run_dir, rd)) if re.fullmatch(r"[A-Z]\.md", x))
        if not seats:
            f.warn(f"{rd}/ 里没有席位稿（空轮次目录）")
            continue
        last_seats = seats
        n = int(rd[1:])
        need = tasks.R0_SECTIONS if n == 0 else tasks.RN_SECTIONS
        for seat in seats:
            text = common.read(os.path.join(run_dir, rd, f"{seat}.md"), "") or ""
            last = common.last_nonempty(text)
            expect = common.end_marker(run_id, seat, f"R{n}")
            if not common.is_end_line(last):
                f.fail(f"{rd}/{seat}.md 没有结束标记")
            elif common.marker_norm(last) != expect:
                f.note(f"{rd}/{seat}.md 的结束标记与 v10 格式不同：{last[:60]}")
            empty = [h for h in need if not common.nonempty_section(text, h)]
            if empty:
                f.warn(f"{rd}/{seat}.md 缺少或空着：{'、'.join(empty)}")
    expected = len(last_seats) if deliverable else None
    d = common.settings()["discussion"]
    pseudo = {"settings": {"seats": {k: v for k, v in d["seats"].items() if v} or {k: None for k in "ABC"},
                           "judge": d.get("judge"), "review": None, "helper": None, "host": None}}
    for lvl, msg in judge.scan_judge_input(run_dir, pseudo, deliverable, expected):
        f.add(lvl, msg)
    if not os.path.exists(os.path.join(run_dir, "verify", "judge-input-check.txt")):
        f.note("历史未验证：没有派发前的裁判材料预检记录")
    jtext = common.read(os.path.join(run_dir, "judge.md"), "") or ""
    if not jtext.strip():
        f.fail("缺少 judge.md")
    elif not common.is_end_line(common.last_nonempty(jtext)):
        f.fail("judge.md 没有结束标记")
    jstatus = common.find_status(common.section(jtext, "状态") or jtext[:600])
    if deliverable:
        if os.path.exists(os.path.join(run_dir, "deliverable", "review.md")):
            f.fail("复查意见放在 deliverable/ 里")
        rtext = common.read(os.path.join(run_dir, "review.md"), "")
        if not rtext:
            f.fail("缺少 review.md")
        elif "不可交付" in rtext and "修改后可交付" not in rtext:
            f.fail("复查结论为“不可交付”")
    final = common.read(os.path.join(run_dir, "final.md"))
    if not final:
        f.fail("缺少 final.md")
        return
    _check_final(f, final, jstatus, qtype, legacy=True)


def run_check(run_dir, judge_input_only=False):
    run_dir, run_id = common.run_paths(run_dir)
    f = Findings()
    run = common.load_run(run_dir, required=False)
    if judge_input_only and run and (warning := tasks.fixed_round_warning(run)):
        f.warn(warning, degrade=True)
    if judge_input_only:
        if not run:
            raise common.UsageError("--judge-input-only 只用于 v10 场次；生成材料请用 debate.py judge-input（会自动预检）")
        expected = len(judge.seat_states(run_dir, run)) if run["deliverable"] else None
        for lvl, msg in judge.scan_judge_input(run_dir, run, run["deliverable"], expected):
            f.add(lvl, msg)
        kind = "仅裁判材料预检"
    elif run:
        check_v10(run_dir, run, f)
        kind = "v10" + ("·产出型" if run["deliverable"] else "")
    else:
        check_legacy(run_dir, f)
        kind = "旧格式"
    lines = [f"{lvl}  {msg}" for lvl, msg in f.items]
    lines.append(f"\n{run_id}（{kind}）：FAIL {f.count('FAIL')} 项，WARN {f.count('WARN')} 项，NOTE {f.count('NOTE')} 项")
    return (1 if f.count("FAIL") else 0), "\n".join(lines), f


def _task_order(tid):
    m = tasks.TASK_RE.match(tid)
    if not m:
        return (9, tid)
    if m.group("hfor"):
        return (0, tid)
    if m.group("seat"):
        return (1, int(m.group("round")), m.group("seat"))
    if m.group("fseat"):
        return (2, tid)
    if m.group("vk"):
        return (3, tid)
    return (4, tid) if m.group("judge") else (5, tid)


def cmd_audit(run_dir, write=False):
    run_dir, run_id = common.run_paths(run_dir)
    run = common.load_run(run_dir)
    s = run["settings"]
    out = ["## 审计附录", "", "### 角色与实际模型", "", "| 任务 | 请求模型 | 实际模型 | 尝试 | 结果 |", "|---|---|---|---|---|"]
    for tid in sorted(run["tasks"], key=_task_order):
        t = run["tasks"][tid]
        shown = tasks.accepted_attempt(t) or t["attempts"][-1]
        result = "主持代裁" if shown.get("host") else {"accepted": "通过", "failed": f"失败（{shown.get('failure')}）",
                                                         "incomplete": "未写完", "invalid": "格式不合格"}.get(shown["status"], shown["status"])
        out.append(f"| {tid} | {shown.get('requested') or ''} | {shown.get('resolved') or ''} | {len(t['attempts'])} | {result} |")
    out += ["", "### 检索方式（实际）", ""]
    for seat, model in s["seats"].items():
        if not tasks.retrieval_required(run):
            how = "本机完整材料独立阅读（有依据的不需要外部检索）"
        elif s["native_search"].get(model):
            how = "原生搜索"
        elif tasks.accepted_attempt(run["tasks"].get(f"HELPER-{seat}")):
            how = f"检索员资料包（{s.get('helper')}）"
        else:
            how = "只能打开已知网址（没有资料包）"
        out.append(f"- 席位 {seat}（{model}）：{how}")
    out += ["", "### 轮次与新颖度", ""]
    nov = [st for st in run["stages"] if st.get("novelty") is not None]
    for st in nov:
        out.append(f"- {st['name']}：新颖度 {st['novelty']}（贡献 {st.get('contributions')}）{('；' + st['note']) if st.get('note') else ''}")
    if not nov:
        live = [k for k, r in run["rounds"].items() if not r.get("cancelled")]
        out.append("- 没有开辩论轮" if not live else "- （未记录新颖度）")
    out += ["", "### 摘录核对", ""]
    for rel, rec in sorted((run.get("quotes") or {}).items()):
        c = rec.get("counts", {})
        out.append(f"- {rel}：✓ {c.get('✓', 0)} ≈ {c.get('≈', 0)} ✗ {c.get('✗', 0)} ! {c.get('!', 0)} — {c.get('—', 0)}；"
                   f"格式错误 {rec.get('errors', 0)}")
    v = json.loads(common.read(os.path.join(run_dir, "verify", "verdict.json"), "null") or "null")
    out += ["", "### 裁决", ""]
    if v:
        who = f"主持代裁（{s.get('host')}）" if v.get("host_adjudicated") else s.get("judge")
        out.append(f"- 裁决者：{who}（厂商 {v.get('judge_vendor')}）")
        out.append(f"- 按判定表计算：{v['status_computed']}；交付上限：{v['status_max']}")
        out += [f"- 封顶：{c}" for c in v.get("caps", [])]
        out += [f"- 标签修正：{x}" for x in v.get("label_mismatches", [])]
        out.append(f"- 退回重判：{run.get('returns_used', 0)} 次")
        for x in v.get("objections", []):
            kind = "仅记录" if x.get("impact") == "仅记录" else "改变判定"
            out.append(f"- 台账异议（{kind}）{x.get('target')}：{x.get('issue')}")
    if run.get("mapping_revealed"):
        out.append("- 匿名映射：" + "；".join(f"方案{o}=席位{x}" for x, o in
                                         sorted(run["mapping"].items(), key=lambda i: common.OPTION_NAMES.index(i[1]))))
    if run.get("fixes"):
        out += ["", "### 必须修正项", ""]
        for k, x in run["fixes"].items():
            state = {"done": "已落实", "rejected": "不采纳：" + (x.get("reason") or "")}.get(x.get("status"), "未处理")
            out.append(f"- {k}（{x.get('kind')}）：{state}")
    path = os.path.join(run_dir, "final.md")
    if write:
        final = common.read(path)
        if final is None:
            raise common.UsageError("先写 final.md 再生成审计附录")
        common.write_atomic(path, common.replace_section(final, "审计附录", "\n".join(out[1:])))
    code, report, f = run_check(run_dir)  # 附录写入后再自检，避免把“缺审计附录”算进去
    out += ["", "### 自检", "", f"- debate.py check：FAIL {f.count('FAIL')} / WARN {f.count('WARN')} / NOTE {f.count('NOTE')}"]
    out += [f"- {lvl} {msg}" for lvl, msg in f.items if lvl != "NOTE"][:20]
    if write:
        common.write_atomic(path, common.replace_section(common.read(path), "审计附录", "\n".join(out[1:])))
    return "\n".join(out) + "\n"
