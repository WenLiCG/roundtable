"""Pro 的执行部分：把引擎渲染好的任务交给各家 CLI，把回复存成文件并验收。discuss.py 的 new、batch 等命令调用这里。

怎么判断、怎么写，见 engines/pro/MODE.md，由主持负责；规则、格式和档位由引擎（mad/）决定，这里只按它的状态推进。
席位没有读写文件的工具：要读的文件附在提示词里，要写的文件由它直接写在回复里，这里拆开保存。
拿不到网页原文的席位先搜索、列出链接，再由这里取回原文附给它。
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import shlex
import sys
from pathlib import Path

import materials
import seats
from markdown_fences import fenced_lines, promote, unwrap

SCRIPTS = Path(__file__).resolve().parent
DEBATE = SCRIPTS.parent / "engines/pro/scripts/debate.py"
sys.path.append(str(DEBATE.parent))
from mad import common, judge, quotes, tasks  # noqa: E402
from mad.common import UsageError  # noqa: E402

HOST = "当前对话的智能体，席位由 discuss.py 调用"  # 记进日志和报告
PAGES, PAGE_CHARS = 12, 120_000  # 最多附给一席几个网页；原文合计最多这么长
NEEDED = ("什么算证据", "预先登记")  # 派发后问题包就不能改了，没填先拦下
# 标记里多写的文件名、说明也认；照抄在标记后面的说明一并去掉，紧跟着的 JSON 留下
FILE_MARK = re.compile(r"(?mi)^[^\w\n]*<<<\s*FILE[\W_]*(\d+)[^>\n]*>>>[^\n{]*")
STRAY_MARK = re.compile(r"(?m)^[^\w\n]*<<<.*>>>[^\w\n]*$")  # 有的会自己加上收尾标记
# 证据标记下面，有一行这样开头、编号又没收进来，就是有证据没按格式写
NAMED = re.compile(r"(?m)^\W*(?:(?:第|条|证据|\d)\W*)*([A-Z]\d*-E\d+)")
LINK = re.compile(r"https?://(?:[^\s｜|<>()（）\[\]\"“”「」《》；，。、：！？]|\([^\s()]*\)|\[[^\s\[\]]*\](?!\())+")  # 网址自己成对的括号算在内
NO_PAGE = "（取不到原文："
OPTIONS = {"VERIFY": {"QUESTION", "MATERIALS", "MODEL"}, "HELPER": {"DIRECTION", "MODEL"}, "JUDGE": {"MODEL"}, "REVIEW": {"MODEL"},
           "FINAL": set()}  # 各种任务认得的 --set；其余是各轮作答，只认 LAST


def engine(command, run: Path, *args, **kw):
    """引擎的一条命令。几席同时登记时排队。"""
    with common.run_lock(str(run)):
        return command(str(run), *args, **kw)


def load(run: Path) -> dict:
    return common.load_run(str(run))


def latest(run: Path, tid: str) -> dict:
    """最近一次尝试；没派过时是空的。"""
    return (load(run)["tasks"].get(tid, {}).get("attempts") or [{}])[-1]


def why(attempt: dict) -> str:
    return attempt.get("reason") or "；".join(attempt.get("problems") or []) or "没有完成"


def command(name: str, *args, script: Path = SCRIPTS / "discuss.py") -> str:
    """写全路径的命令，主持可以直接照抄。"""
    return shlex.join(["python3", "-I", str(script), name, *map(str, args)])


# ---------- 建场 ----------

def seat_roles() -> list[dict]:
    """六个席位的分工；brief 就是写进任务里的职责。"""
    return [{"seat": seat, "name": name, "brief": tasks._seat_template_line(seat, "职责：")} for seat, name in tasks.SEAT_ROLES.items()]


def fill_roles(lineup: dict, roles: dict) -> dict:
    """没指定裁判时，优先选没参加讨论的厂商：同厂商的裁判选中自家方案，结论的档位会被压低。终稿复查缺省和裁判相同。"""
    chosen = roles.get("judge")
    if not chosen:
        present = {common.vendor(m) for m in lineup.values()}
        ready = [g["models"][0]["id"] for g in seats.catalog() if g["models"]]
        chosen = next((m for m in ready if common.vendor(m) not in present), next(iter(lineup.values())))
    return {"judge": chosen, "review": roles.get("review") or chosen}


def expected_calls(lineup: dict, rounds: int, fixed: bool, offline: bool) -> str:
    """不含终稿复查、补充核验和重试。证据够了就提前裁决，所以是一个范围。"""
    base = 1 + sum(not offline and not seats.opens_pages(m) for m in lineup.values())  # 裁判，加上要先找来源的
    low, high = base + len(lineup) * (rounds if fixed else 1), base + len(lineup) * rounds
    return str(high) if low == high else f"{low}–{high}"


def create(run: Path, question: str, want: dict, items: list, now, kind: str, deliverable: bool, fixed: bool, offline: bool) -> None:
    """want 是 {rounds, seats, roles}，两个角色都已选定；items 是材料 [(原名, 正文)]。"""
    lineup, rounds = want["seats"], want["rounds"]
    own = [s for s, m in lineup.items() if seats.opens_pages(m)]
    tasks.cmd_init(str(run), kind, deliverable, list(lineup), models=[f"{s}={m}" for s, m in lineup.items()], **want["roles"],
                   rounds=rounds if fixed else None, max_rounds=None if fixed else rounds - 1,
                   helper=lineup[own[0]] if own else next(iter(lineup.values())), native=own, host=HOST)  # 核验要打开原文，优先用能打开网页的
    tasks.cmd_material_scope(str(run), *(("local-complete", "只分析所给的材料") if offline else ("open-current", "需要上网查证")))
    listed = [f"- {path} （用户提供，原名：{name}）" for path, name in materials.save(run, items)]
    problem = run / "problem.md"
    text = problem.read_text(encoding="utf-8")
    for title, body in (("原始问题", "\n".join(f"> {line}".rstrip() for line in question.splitlines())),  # 引用格式：题目里的标题不会被当成小节
                        ("已知事实与日期", f"- 提问日期：{now:%Y-%m-%d}"), ("参考资料", "\n".join(listed) or "无")):
        text = common.replace_section(text, title, body)
    problem.write_text(text, encoding="utf-8")


def first_steps(run: Path) -> str:
    return (f"接下来：\n1. 填写 {run}/problem.md 的“{'”“'.join(NEEDED)}”；硬约束、用户偏好、交付要求有就写（MODE.md 3.1）\n"
            f"2. 开始：{command('batch', run, 'R0')}")


# ---------- 提示词：任务包、附件、网页原文、交稿方式 ----------

def mentioned(run: Path, file: Path, text: str) -> bool:
    """文字里写了这个文件，或写了它所在的目录。"""
    return any(re.search(re.escape(str(p)) + r"(?![A-Za-z0-9_/-]|\.[A-Za-z0-9])", text) for p in (file, *file.parents) if run in p.parents)


def block(label: str, name, text: str) -> str:
    return f"<<<{label}：{name}>>>\n{text.rstrip()}\n<<<{label}完>>>"


def attach(file: Path) -> str:
    try:
        text = file.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = "（不是文本文件，内容没有附上）"
    return block("附件", file, text)


def pages(run: Path, text: str) -> list[str]:
    """文中各个链接的网页原文；取不到的写明原因。合计超过上限时，截短最长的几篇。"""
    def get(url: str) -> str:
        try:
            return quotes.fetch_url(url, quotes.cache_dir_for(run.name)).text.strip()
        except quotes.FetchError as exc:
            return f"{NO_PAGE}{exc}。不能引用它。）"
    urls = list(dict.fromkeys(url.rstrip(".,;:*`'") for url in LINK.findall(text)))[:PAGES]
    with cf.ThreadPoolExecutor(8) as pool:
        bodies, left = dict(zip(urls, pool.map(get, urls))), PAGE_CHARS
    for i, url in enumerate(sorted(urls, key=lambda u: len(bodies[u]))):  # 从短到长分，短的用不完就留给长的
        size, room = len(bodies[url]), left // (len(urls) - i)
        left -= min(size, room)
        if size > room:
            bodies[url] = f"{bodies[url][:room]}\n（原文共 {size} 字，这里只附前 {room} 字）"
    return [block("网页", url, body) for url, body in bodies.items()]


def prompt_for(run: Path, kind: str, attempt: dict, web: bool) -> str:
    task = (run / attempt["task_file"]).read_text(encoding="utf-8")
    answering = is_round(kind) or kind == "VERIFY"  # 要查证、引用原文的
    given = run / materials.FOLDER
    shown = [f for f in sorted(run.rglob("*")) if f.is_file() and (mentioned(run, f, task) or given in f.parents and (answering or kind == "REVIEW"))]
    parts, own = [task, *map(attach, shown)], seats.opens_pages(attempt["requested"])
    if web and answering and not own:
        packs = [f.read_text(encoding="utf-8") for f in shown if f.parent.name == "packs" or f.name == "pack.md"]
        parts += pages(run, "\n".join([*packs, task if kind == "VERIFY" else ""]))  # 要核验哪个网页，链接写在问题里
    if not web:
        search = "这个任务不做检索，只看附件。"
    elif own or kind == "HELPER":
        search = "可以联网搜索和打开网页。"
    else:
        search = ("可以联网查找，但你的工具给不了网页原文。资料包里的网页，原文已附在前面，只有这些能逐字摘录，"
                  "摘录保持原文的语言，不翻译、不改写；搜索摘要和工具的转述都不能当摘录。")
    lines = []
    for i, o in enumerate(attempt["outputs"], 1):
        if o.get("evidence_prefix"):
            lines.append(f"<<<FILE {i}>>>　证据文件：每行一条 JSON，不加代码围栏；一条也没有时只写这个标记")
        else:
            what = "、".join(f"## {t}" for t in o["sections"])
            lines.append(f"<<<FILE {i}>>>　{Path(o['rel']).name}" + (f"：要有 {what}，节内的小标题用 ###" if what else "") + f"；最后一行写 {o['end']}")
    return "\n\n".join([*parts, "【交稿方式】与上面不一致的，以这里为准。\n"
                        "你没有读写文件和运行命令的工具。上面提到的文件都已附在前面，没附上的就是没有；不要写“实测”类证据。\n"
                        f"{search}\n不要先交骨架，也不要只回复“已完成”。把下面每个文件的完整内容直接写在这一条回复里，"
                        "每个文件之前单独一行写它的标记，标记之外不写别的话：\n" + "\n".join(lines)])


# ---------- 回复：拆成文件 ----------

def own_rows(text: str, prefix: str) -> tuple[str, str]:
    """（编号属于本席的 JSON，每行一条；其余文字）。看编号，不看写法：数组、分行、围栏都认，别的 JSON 不算。"""
    rows, rest, pos, decoder = "", "", 0, json.JSONDecoder(strict=False)
    while (start := text.find("{", pos)) >= 0:
        try:
            row, end = decoder.raw_decode(text, start)
        except ValueError:
            row = {}
        if str(row.get("id")).startswith(f"{prefix}-E"):
            rows, rest, pos = rows + json.dumps(row, ensure_ascii=False) + "\n", rest + text[pos:start], end
        else:
            rest, pos = rest + text[pos:start + 1], start + 1
    return rows, rest + text[pos:]


def evidence(text: str, prefix: str, reply: str, first: bool) -> str:
    """证据文件的内容：标记下面本席的 JSON；一条也没有，就到整篇回复里找。

    写成列表、表格或写坏了的原样留着，由验收退回，不能当成没有；首答只有链接也算。
    别的文字都是附注，不收：Claude 的搜索工具要求在回复末尾附一份 Sources 链接。"""
    rows, rest = own_rows(text, prefix)
    rows = rows or own_rows(reply, prefix)[0]
    missed = "{" in rest or any(f'"id": "{i}"' not in rows for i in NAMED.findall(rest)) or first and not rows and "://" in rest
    return rows + rest if missed else rows


def document(text: str, titles: list[str], end: str, task: str) -> str:
    """只修形式：去掉包住整篇的围栏，认出写法不同的小节标题，补上结束标记。

    任务包没有规定的二级标题，都是正文里的小标题，降一级：引擎按二级标题分节，不降的话上一节会在这里断开。"""
    text = re.sub("[\x0b\x0c\x1c-\x1e\x85\u2028\u2029]", " ", text)  # 按行处理时会被当成换行，裁决里的 JSON 就断开了
    text = "\n".join(line for line in unwrap(text, titles).splitlines() if not common.is_end_line(line))  # 后面又写了附注的，标记会留在中间
    if titles:
        have = common.sections(text)
        text = promote(text, [t for t in titles if t not in have])
        known = {*titles, *common.sections(task[task.find(f"## {titles[0]}"):])}
        text = "\n".join("#" + line if not fenced and line.startswith("## ") and common.heading_name(line) not in known else line
                         for line, fenced in fenced_lines(text))
    return f"{text.strip()}\n\n{end}\n"


def save(run: Path, attempt: dict, reply: str) -> None:
    """按标记拆成各个输出文件；缺了哪个由验收指出。主文件没写标记的，原文存成主文件，重试时附给它参考。"""
    outputs, found, cuts = attempt["outputs"], {}, FILE_MARK.split(reply)
    for number, body in zip(cuts[1::2], cuts[2::2]):
        found[int(number)] = max(found.get(int(number), ""), STRAY_MARK.sub("", body), key=len)  # 有的先列一遍清单，有的写完再标一次：取最长的
    if not found and len(outputs) == 1:
        found = {1: reply}
    task = (run / attempt["task_file"]).read_text(encoding="utf-8")
    for i, o in enumerate(outputs, 1):
        path, text, first = run / attempt["files"][o["rel"]], None, o["rel"].startswith("r0/")
        path.parent.mkdir(parents=True, exist_ok=True)
        if o.get("evidence_prefix"):
            text = evidence(found.get(i, ""), o["evidence_prefix"], reply, first)
            if not text and i not in found:  # 首答一定要交证据；后面几轮没写，就是没有新证据
                text = f"回复里没有 <<<FILE {i}>>> 这个标记\n" if first else None
        elif i in found:
            text = document(found[i], o["sections"], o["end"], task)
        elif i == 1:
            text = reply
        if text is not None:
            path.write_text(text, encoding="utf-8")


# ---------- 一批任务 ----------

def renewed(run: Path, data: dict, tid: str, last: dict) -> dict | None:
    """通过以后，裁判材料或交付物又改过：这次怎么派。没改过返回 None，不用重做。"""
    if tid == "JUDGE" and last["judge_fp"] != data["judge_input"]["fingerprint"]:
        back = (data["verdict"] or {}).get("need_return") or any(f["status"] == "rejected" for f in data["fixes"].values())
        return {"judge_return": True} if back and data["returns_used"] < data["settings"]["max_judge_returns"] else {"redo": True, "reason": "裁判材料已更新"}
    if tid == "REVIEW" and last["inputs"]["review_fp"] != tasks.deliverable_fingerprint(str(run)):
        return {"redo": True, "reason": "交付物已更新"}
    return None


def play(run: Path, tid: str, sets: dict, say) -> None:
    """做完一个任务。调用失败或格式不合格都只重试一次；已经通过的不重做。"""
    engine(tasks.drop_unsent, run, tid)  # 上次停下时还没回答的那次作废
    data, last = load(run), latest(run, tid)
    settings = data["settings"]
    how = {"force": True} if last else {}
    if last.get("status") == "accepted":
        how, model = renewed(run, data, tid, last), last["requested"]
        if not how and sets.get("MODEL", model) != model:
            raise UsageError(f"{tid} 已由 {model} 完成，不能换型号重做")
        if not how:
            return
    if tid.startswith("HELPER-") and tid[7:] in settings["seats"]:
        sets = {"MODEL": settings["seats"][tid[7:]], **sets}  # 各席用自己的型号找来源，检索才独立
    kind = tid.partition("-")[0]
    web = tasks.retrieval_required(data) and (is_round(kind) or kind in ("HELPER", "VERIFY"))
    for flags in (how, {"force": True}):
        engine(tasks.cmd_task, run, tid, sets, **flags)
        attempt = latest(run, tid)
        prompt = prompt_for(run, kind, attempt, web)
        missed = re.findall(rf"(?m)^<<<网页：(\S+)>>>\n{NO_PAGE}", prompt)
        got = seats.ask(attempt["requested"], prompt, settings["hang_guard_seconds"], web=web)
        if got["ok"]:
            save(run, attempt, got["text"])
        engine(tasks.cmd_dispatched, run, tid, got["model"] or "未报告", f"{tid}.a{attempt['n']}")
        if got["ok"]:
            engine(tasks.cmd_accept, run, tid)
        else:
            engine(tasks.cmd_failed, run, tid, "unknown", got["error"])
        last = latest(run, tid)
        passed = last["status"] == "accepted"
        say(f"{tid} 第 {attempt['n']} 次：{'通过' if passed else why(last)}（{got['model'] or attempt['requested']}，{got['seconds']} 秒）"
            + (f"；取不到原文的网页：{'、'.join(missed)}" if missed else ""))
        if passed:
            return


def is_round(kind: str) -> bool:
    return bool(re.fullmatch(r"R\d+", kind))


def team(data: dict, turn: str) -> list[str]:
    """这一轮有哪几席。"""
    return list(data["rounds"].get(turn[1:], {}).get("seats") or data["settings"]["seats"])


def expand(run: Path, names: list[str]) -> dict[str, str]:
    """R0、R1 这样的整轮展开成各席：{任务: 属于哪一项}。"""
    out = {}
    for name in names:
        turn = name.partition("-")[0]
        out.update({f"{name}-{s}": name for s in team(load(run), name)} if is_round(name) else {name: turn if is_round(turn) else name})
    return out


def read_sets(run: Path, names: list[str], items: list[str]) -> dict:
    """整理 --set。任务用不上的参数要报错，不然主持会以为它生效了。"""
    sets = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep:
            raise UsageError(f"--set 要写成 KEY=VALUE：{item}")
        sets[key.strip().upper()] = value.strip()
    if "MATERIALS" in sets and not any(mentioned(run, f, sets["MATERIALS"]) for f in run.rglob("*")):
        raise UsageError(f"MATERIALS 要写场次目录里的文件；不在里面的，先复制到 {run}/{materials.FOLDER}/")
    for name in names:
        extra = set(sets) - OPTIONS.get(name.partition("-")[0], {"LAST"})
        if extra:
            raise UsageError(f"{name} 用不上 {'、'.join(sorted(extra))}")
        last = latest(run, name)
        if last.get("status") == "accepted" and any(v not in (run / last["task_file"]).read_text(encoding="utf-8") for k, v in sets.items() if k != "MODEL"):
            raise UsageError(f"{name} 已经用来问过别的问题，换一个编号")
    return sets


def ready(run: Path) -> None:
    """派首答之前，问题包要填完；派出去以后它就不能再改了。"""
    data = load(run)
    text = common.read(common.problem_path(str(run), data), "")
    empty = [t for t in NEEDED if not common.nonempty_section(text, t, common.hint_lines(tasks.PROBLEM_TEMPLATE))]
    if empty:
        raise UsageError(f"问题包还没填完：{run}/problem.md 的 {'、'.join(empty)}")
    if not data["stages"]:
        engine(tasks.cmd_stage, run, "P0", "完成")


def batch(run: Path, names: list[str], items: list[str], say) -> bool:
    """跑一批任务，再做完不需要判断的收尾：登记验收、核对引用、计算档位。有任务通过就返回 True。"""
    names = [n.upper() for n in names]
    sets, todo, data = read_sets(run, names, items), expand(run, names), load(run)
    lineup, native = data["settings"]["seats"], data["settings"]["native_search"]
    if "R0" in todo.values():
        ready(run)

    def work(tid):
        seat = tid.removeprefix("R0-")
        if seat != tid and tasks.retrieval_required(data) and not native.get(lineup.get(seat)):
            play(run, f"HELPER-{seat}", sets, say)  # 拿不到网页原文的席位，先找来源
        play(run, tid, sets, say)

    with cf.ThreadPoolExecutor(len(todo)) as pool:
        list(pool.map(work, todo))
    for name in dict.fromkeys(todo.values()):
        (after_round if is_round(name) else after_task)(run, name, say)
    return any(latest(run, tid).get("status") == "accepted" for tid in todo)


def check_quotes(run: Path, **what) -> str:
    """核对引文。主持放进 materials/ 的文件也附给了各席，引用它们同样算数。"""
    return engine(quotes.run, run, allow_roots=[str(run / materials.FOLDER)], **what)[0].splitlines()[0]


def after_round(run: Path, turn: str, say) -> None:
    """登记验收、核对引文。没写进这一批、又还没通过的席位记为缺席，不然后面的步骤会一直等它。"""
    for seat in team(load(run), turn):
        for tid in (f"HELPER-{seat}", f"{turn}-{seat}"):
            if tid.startswith(turn) and not latest(run, tid):
                engine(tasks.cmd_task, run, tid, {})
            if latest(run, tid).get("status") in tasks.PENDING:
                engine(tasks.cmd_failed, run, tid, "cancelled", "没有等它")
    rows = {s: latest(run, f"{turn}-{s}") for s in team(load(run), turn)}
    lost = [f"{s} 缺席：{why(a)}" for s, a in rows.items() if a.get("status") != "accepted"]
    if len(lost) == len(rows):
        say("这一轮没有一席完成。把原因告诉用户，解决以后再运行同一条命令。")
        return
    engine(tasks.cmd_stage, run, f"{turn} 验收", "降级" if lost else "完成", "；".join(lost))
    say("\n".join([*lost, f"引用核对：{check_quotes(run, round_n=int(turn[1:]))}", f"核对报告：{run}/verify/{turn.lower()}.md"]) + "\n"
        + (f"接下来（MODE.md 3.3）：逐条核对证据，写 {run}/ledger.md（格式见 formats.md 第 5 节），记录“V 核验”，再分诊。" if turn == "R0" else
           f"接下来（MODE.md 3.4 第 4–6 步）：核验新贡献、更新台账，记录“{turn} 核验”，再决定开下一轮还是裁决。"))


def after_task(run: Path, name: str, say) -> None:
    if latest(run, name).get("status") != "accepted":
        say("裁判没有完成。把原因告诉用户，由用户决定：" f"换一个型号再跑（{command('batch', run, 'JUDGE', '--set', 'MODEL=型号')}），"
            f"或由你代裁（{command('task', run, 'JUDGE', '--host', script=DEBATE)}，结论最高只能写“只能条件式推荐”）。" if name == "JUDGE" else
            f"{name} 没有完成。把原因告诉用户，解决以后再运行同一条命令。")
    elif name == "JUDGE":
        say(f"{engine(judge.cmd_verdict, run)}\n裁决：{run}/judge.md\n接下来（MODE.md 3.5 第 5 步起）：要退回时，先核验、改台账、重新生成裁判材料，"
            "再运行同一条命令；不用退回就记录“裁决”，收尾交付。")
    elif name.startswith("VERIFY-"):
        found = f"verify/targeted-{name[7:]}"
        say(f"引用核对：{check_quotes(run, files=[f'{found}.evidence.jsonl'])}\n核验结论：{run}/{found}.md\n接下来：把结论写进台账。")
    elif name == "REVIEW":
        say(f"复查结论：{tasks.review_conclusion(common.read(str(run / 'review.md'), ''))}\n意见：{run}/review.md\n接下来：MODE.md 3.6 第 4 步。")


# ---------- 进度 ----------

def describe(data: dict) -> list[str]:
    s = data["settings"]
    rounds = f"固定 {s['discussion_rounds']} 轮" if s["round_policy"] == "fixed" else f"最多 {s['max_debate_rounds'] + 1} 轮"
    lines = [f"{'，'.join(f'{k} {m}' for k, m in s['seats'].items())}；裁判 {s['judge']}；{rounds}"]
    for tid, task in sorted(data["tasks"].items()):
        state = task["attempts"][-1]["status"]
        lines.append(f"{tid}：{'通过' if state == 'accepted' else '还没有' if state in tasks.PENDING else '没有完成'}")
    return lines + [f"最后完成的阶段：{st['name']}" for st in data["stages"][-1:]]
