"""公共工具：路径、设置、run.json、日志与文本分节。"""
import datetime as _dt
import fcntl
from contextlib import contextmanager
import hashlib
import json
import os
import re
import sys
import tempfile

SKILL_VERSION = "10.8"
SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_DIR = os.path.dirname(SCRIPTS_DIR)
REF_DIR = os.path.join(SKILL_DIR, "references")
TEMPLATE_DIR = os.path.join(REF_DIR, "templates")
ROUNDTABLE_DIR = os.path.dirname(os.path.dirname(SKILL_DIR))  # skills/roundtable
SHARED_DIR = os.path.join(ROUNDTABLE_DIR, "scripts")           # 三种模式共用的话题设置
if SHARED_DIR not in sys.path:
    sys.path.insert(1, SHARED_DIR)
from markdown_fences import fenced_lines  # noqa: E402

WORKSPACE = os.path.dirname(os.path.dirname(ROUNDTABLE_DIR))   # 智能体工作区根目录（话题设置、相对路径、成员 cwd）
DATA_DIR = os.path.join(WORKSPACE, "pro")                      # Pro 模式的设置与记录
HOST_DIR = os.path.join(DATA_DIR, ".host")  # 运行时按属性读取，测试可以替换

STATUSES = ["无法形成可靠结论", "只能条件式推荐", "可推荐"]  # 下标即档位高低
OPTION_NAMES = ["甲", "乙", "丙", "丁", "戊", "己"]
STAGE_STATUSES = ("完成", "跳过", "降级", "失败", "进行中", "准备")
TERMINAL_STAGES = ("完成", "跳过", "降级", "失败")
SOURCE_TYPES = ("一手数据", "官方文档", "论文", "二手报道", "从业者经验", "统计", "观点")
EVIDENCE_TYPES = SOURCE_TYPES + ("计算-推导", "计算-数学", "实测", "假设", "无来源推理")
EID_RE = r"(?:[A-Z]|V\d+)-E\d+[a-z]?"
ATTEMPT_RE = re.compile(r"\.a\d+(?=\.(?:md|jsonl)$)")
HINT_LINE_RE = re.compile(r"^\s*[（(].*[）)]\s*$")

DEFAULT_SETTINGS = {
    "language": "zh-CN",
    "lead_model": None,
    "discussion": {
        "seats": {"A": None, "B": None, "C": None},
        "judge": None,
        "review_model": None,
        "max_debate_rounds": 2,
        "max_judge_returns": 1,
        "retrieval_limits": {**{s: {"R0": 15, "debate": 8} for s in ("A", "B", "C")},
                             **{s: {"R0": 10, "debate": 6} for s in ("D", "E", "F")}},
        "time_limits": {"hang_guard_seconds": 1800},
        "search": {"native": {}, "helper_model": None},
    },
}
VENDOR_PREFIX = {"anthropic": "anthropic", "claude-cli": "anthropic", "openai": "openai",
                 "self_gpt_all": "openai", "self_gpt_onlybiz": "openai", "openai-codex": "openai",
                 "deepseek": "deepseek", "google": "google", "gemini": "google", "google-gemini-cli": "google"}

# 全角字母数字和几种连字符折成半角，匿名替换和预检用同一套规则
FOLD = {cp: cp - 0xFEE0 for cp in [*range(0xFF21, 0xFF3B), *range(0xFF41, 0xFF5B), *range(0xFF10, 0xFF1A)]}
FOLD.update({0xFF0D: ord("-"), 0x2010: ord("-"), 0x2011: ord("-"), 0x2212: ord("-")})


class UsageError(Exception):
    """命令用法或前置条件不满足；CLI 打印后以退出码 2 结束。"""


def now():
    return _dt.datetime.now(_dt.timezone.utc)


def now_iso():
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")


def now_human():
    return now().strftime("%Y-%m-%d %H:%M UTC")


def read(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return default


def write_atomic(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_or_none(path):
    return sha256_file(path) if os.path.isfile(path) else None


def fingerprint_dir(path, files=None):
    """目录指纹：对相对路径和内容一起取哈希。写了 files 就只算这些文件。"""
    if files is None:
        files = []
        for root, dirs, names in os.walk(path):
            dirs.sort()
            files += [os.path.join(root, n) for n in sorted(names)]
    h = hashlib.sha256()
    for full in files:
        h.update(os.path.relpath(full, path).replace(os.sep, "/").encode() + b"\0")
        with open(full, "rb") as f:
            h.update(hashlib.sha256(f.read()).digest())
    return h.hexdigest()


def settings():
    import topic_selection
    data = topic_selection.read_settings(os.path.join(DATA_DIR, "team-settings.json"))
    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    merged.update({k: v for k, v in data.items() if k != "discussion"})
    disc = data.get("discussion", {})
    for key, value in disc.items():
        if isinstance(value, dict) and isinstance(merged["discussion"].get(key), dict):
            merged["discussion"][key].update(value)
        else:
            merged["discussion"][key] = value
    return merged


def vendor(model):
    if not model:
        return "unknown"
    prefix, _, _ = model.partition("/")
    if prefix == "hermes":  # hermes/<provider>/<model>；经 openrouter 这类中转的，后面还有一段厂商名
        return vendor("/".join(model.split("/")[1:][-2:]))
    if prefix in VENDOR_PREFIX:
        return VENDOR_PREFIX[prefix]
    low = model.lower()
    for key, ven in (("claude", "anthropic"), ("sonnet", "anthropic"), ("opus", "anthropic"),
                     ("gpt", "openai"), ("codex", "openai"), ("deepseek", "deepseek"), ("gemini", "google"), ("grok", "xai")):
        if key in low:
            return ven
    return prefix or low


def served(attempt):
    """这一次实际作答的型号；宿主说不出来（写了“未报告”）时，按请求的算。"""
    a = attempt or {}
    return a.get("resolved") if a.get("resolved") not in (None, "", "未报告") else a.get("requested")


def run_paths(run_dir):
    run_dir = os.path.abspath(run_dir.rstrip("/"))
    return run_dir, os.path.basename(run_dir)


def load_run(run_dir):
    data = read(os.path.join(run_dir, "run.json"))
    if data is None:
        raise UsageError(f"{run_dir} 没有 run.json；先运行 debate.py init")
    return json.loads(data)


@contextmanager
def run_lock(run_dir):
    """同一场的命令排队执行：每条命令都整份读出 run.json，改完再整份写回。"""
    with open(os.path.join(run_dir, "run.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save_run(run_dir, run):
    run["updated_at"] = now_iso()
    write_atomic(os.path.join(run_dir, "run.json"), json.dumps(run, ensure_ascii=False, indent=1) + "\n")


def problem_path(run_dir, run):
    return os.path.join(run_dir, (run or {}).get("problem", {}).get("path", "problem.md"))


def attempt_rel(rel, n):
    base, ext = os.path.splitext(rel)
    return f"{base}.a{n}{ext}"


def is_attempt_file(name):
    return bool(ATTEMPT_RE.search(name))


def fold_ids(text):
    return (text or "").translate(FOLD)


# ---------- 文本 ----------

def heading_name(line):
    """二级标题的名字：去掉编号、加粗、括注和问号等尾巴。"""
    s = line[3:] if line.startswith("## ") else line
    s = s.strip().strip("*_` ")
    s = re.sub(r"^(?:\d+|[一二三四五六七八九十]+)\s*[.、．)）]\s*", "", s)
    s = s.strip("*_` ")
    return re.split(r"[（(：:\s？?！!]", s, maxsplit=1)[0].strip("*_`")


def _heading_spans(text):
    """[(标题名, 标题行起点, 正文起点, 本节终点)]，只看代码块外的二级标题。"""
    heads, pos = [], 0
    for line, (_, fenced) in zip(text.splitlines(keepends=True), fenced_lines(text)):
        if not fenced and line.startswith("## "):
            heads.append((heading_name(line.rstrip("\r\n")), pos, pos + len(line)))
        pos += len(line)
    return [(*head, end) for head, end in zip(heads, [h[1] for h in heads[1:]] + [pos])]


def sections(text):
    """返回 {标题名: 正文}（同名取第一个）。"""
    text = text or ""
    out = {}
    for name, _, b0, end in _heading_spans(text):
        out.setdefault(name, text[b0:end])
    return out


def section(text, name):
    return sections(text).get(name)


def remove_section(text, name):
    for nm, h0, _, end in reversed(_heading_spans(text)):
        if nm == name:
            text = text[:h0] + text[end:]
    return text


def replace_section(text, name, new_body):
    for nm, _, b0, end in _heading_spans(text):
        if nm == name:
            tail = text[end:]
            return text[:b0] + new_body.rstrip() + "\n" + ("\n" if tail else "") + tail
    return text.rstrip() + f"\n\n## {name}\n{new_body.rstrip()}\n"


def hint_lines(text):
    """模板里整行括注的提示语；成员原样留着提示语、没写内容时，那一节算空。"""
    return {l.strip() for l in (text or "").splitlines() if HINT_LINE_RE.match(l)}


def nonempty_section(text, name, hints=()):
    body = section(text, name)
    if body is None:
        return False
    hints = set(hints)
    return any(l.strip() and l.strip() not in hints for l in body.splitlines())


def strip_md(text):
    return re.sub(r"[*_`~]", "", text or "")


def marker_norm(s):
    """结束标记比较前去掉反引号、加粗和行尾标点。"""
    s = (s or "").strip()
    for _ in range(2):
        s = s.strip("`*_ \t")
        s = re.sub(r"[。．.，,；;！!、]+$", "", s).strip()
    return re.sub(r"\s+", " ", s)


def is_end_line(s):
    return marker_norm(s).startswith("END-OF-ANSWER")


def last_nonempty(text):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return lines[-1] if lines else ""


def body_without_end(text):
    lines = (text or "").rstrip().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and is_end_line(lines[-1]):
        lines.pop()
    return "\n".join(lines)


def end_marker(run_id, role, stage):
    return f"END-OF-ANSWER {run_id} {role} {stage}"


def status_rank(status):
    return STATUSES.index(status) if status in STATUSES else -1


def find_status(text):
    """在一段文字里找最先出现的三档状态之一。"""
    text = strip_md(text or "")
    best = None
    for word in STATUSES:
        i = text.find(word)
        if i >= 0 and (best is None or i < best[0]):
            best = (i, word)
    return best[1] if best else None


# ---------- 日志 ----------

LOG_TEMPLATE = """# 运行日志 · {run_id}

## 配置
{config}

## 匿名映射
（交付前由 debate.py reveal 写入；此前存放在工作区 .host/ 下，不放进场次目录。）

## 事件记录
"""


def append_event(run_dir, line):
    path = os.path.join(run_dir, "log.md")
    text = read(path)
    if text is None:
        raise UsageError(f"{run_dir} 没有 log.md；先运行 debate.py init")
    if not text.endswith("\n"):
        text += "\n"
    write_atomic(path, text + line.rstrip() + "\n")
