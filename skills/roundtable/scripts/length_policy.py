r"""Deterministic length policy v1.1 (stdlib only; self-contained package copy).

Rendered-text subset: headings/lists/emphasis/fences/backticks and HTML tags are
syntax; link/image labels count, destinations do not. Code content and math
content count literally (math delimiters removed). Supported math: paired
$...$ and \(...\) on one line; $$...$$ and \[...\] may span lines.
Code takes precedence; math never spans a protected code region. Single-dollar
math has non-space inner edges and no digit immediately after its closing $;
unmatched/escaped dollars remain literal (ordinary currency is not a delimiter).
Math is literal source, not TeX evaluation; entities are decoded outside literals.
Mixed: each CJK character, punctuation/symbol or emoji base is one; each Latin
word (internal apostrophe allowed) / continuous number is one. Combining marks,
variation selectors and ZWJ do not add units; joined emoji bases each count.
Characters = non-whitespace visible Unicode codepoints, including combining
marks. Words = ASCII English words / continuous numbers (internal apostrophes allowed).
Bytes = raw source UTF-8 bytes, including whitespace and markup, not rendered text. This is an
explicit reproducible convention, not a full Markdown renderer/platform metric.
"""
import html
import re
import unicodedata

VERSION = "1.1"
METRICS = {"mixed", "characters", "words", "bytes"}
SCOPES = {"answer", "digest", "final_reply"}
DESCRIPTION = "计数 v1.1：渲染正文；汉字/可见标点各1，英文单词/连续数字各1；链接只计显示文字，代码/公式按可见内容，组合emoji按各基字符。"


def visible_text(text):
    out, fenced, literals = [], None, []
    prefix = "\ue000"
    while prefix in text:
        prefix += "\ue000"
    def protect(value):
        token = prefix + str(len(literals)) + "\ue001"
        literals.append(value)
        return token

    # Protect all code first, including fenced lines, before multiline math.
    for line in text.splitlines():
        fence = re.match(r"^\s{0,3}(`{3,}|~{3,})(.*)$", line)
        if fenced:
            if fence and fence[1][0] == fenced[0] and len(fence[1]) >= len(fenced) and not fence[2].strip():
                fenced = None
            else:
                out.append(protect(line))
            continue
        if fence:
            fenced = fence[1]
            continue
        line = re.sub(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", lambda m: protect(m[2]), line)
        out.append(line)
    text = "\n".join(out)
    # Exclude literal tokens from math bodies: delimiters cannot cross code.
    atom = r"(?:(?!(?:" + re.escape(prefix) + r"))[\s\S])"
    inline = r"(?:(?!(?:" + re.escape(prefix) + r"))[^\n])"
    dollar_inline = r"(?:(?!(?:" + re.escape(prefix) + r"))(?:\\\$|[^$\n]))"
    patterns = (
        r"(?<![\\$])\$\$(?!\$)(" + atom + r"+?)(?<!\\)\$\$(?!\$)",
        r"(?<!\\)\\\[(" + atom + r"+?)(?<!\\)\\\]",
        r"(?<!\\)\\\((" + inline + r"+?)(?<!\\)\\\)",
        r"(?<![\\$])\$(?![\s$])(" + dollar_inline + r"+?)(?<![\s\\])\$(?![\d$])",
    )
    for pattern in patterns:
        text = re.sub(pattern, lambda m: protect(m[1]), text)
    out = []
    for line in text.splitlines():
        line = re.sub(r"<(https?://[^<>\s]+|[^<>\s@]+@[^<>\s@]+)>", lambda m: protect(m[1]), line)
        line = re.sub(r"!?(\[([^\]]*)\])\([^\n]*?\)", lambda m: m[2], line)
        line = re.sub(r"</?(?:details|summary|p|div|br|li|h[1-6])(?:\s[^>]*)?>", "\n", line, flags=re.I)
        line = re.sub(r"<[^>]+>", "", line)
        line = re.sub(r"^\s{0,3}(?:#{1,6}\s+|>\s*|[-+*]\s+|\d+[.)]\s+)", "", line)
        line = re.sub(r"^\s*[-*_]{3,}\s*$", "", line)
        line = re.sub(r"(?<!\\)[*~`]", "", line)
        line = re.sub(r"(?<!\w)_{1,2}|_{1,2}(?!\w)", "", line)
        line = re.sub(r"\\([\\`*_{}\[\]()#+.!$>~-])", r"\1", line)
        # Table separators and pipes are layout, not displayed content.
        if re.fullmatch(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*", line):
            continue
        line = line.replace("|", " ") if line.strip().startswith("|") and line.strip().endswith("|") else line
        line = html.unescape(line)
        out.append(line)
    text = "\n".join(out)
    for i, literal in enumerate(literals):
        text = text.replace(prefix + str(i) + "\ue001", literal)
    return text


def count_text(text, metric="mixed"):
    if metric not in METRICS:
        raise ValueError("unknown length metric")
    if metric == "bytes":
        return len(text.encode("utf-8"))
    text = visible_text(text)
    if metric == "characters":
        return sum(not c.isspace() for c in text)
    if metric == "words":
        return len(re.findall(r"[A-Za-z]+(?:['’][A-Za-z]+)*|[0-9]+", text))
    tokens = re.findall(r"[A-Za-z]+(?:['’][A-Za-z]+)*|[0-9]+|[^\s]", text)
    return sum(not (len(t) == 1 and (unicodedata.combining(t) or t in "\u200d\ufe0e\ufe0f")) for t in tokens)


def normalize_constraints(raw):
    items = raw if isinstance(raw, list) else [raw]
    result = []
    for c in items:
        if not isinstance(c, dict) or c.get("kind") not in {"hard", "soft"} or c.get("scope") not in SCOPES or c.get("metric") not in METRICS or c.get("when") not in {"final", "each_round"}:
            raise ValueError("constraint requires kind=hard/soft, scope=answer/digest/final_reply, metric=mixed/characters/words/bytes, when=final/each_round")
        if type(c.get("limit")) is not int or c["limit"] < 1:
            raise ValueError("constraint limit must be a positive integer")
        if c["scope"] != "answer" and c["when"] != "final":
            raise ValueError("digest/final_reply constraints use when=final")
        result.append({k: c[k] for k in ("kind", "limit", "scope", "metric", "when")})
    return result


def extract_constraint(question, *, require_per_seat=False):
    """Only a single standalone unquoted constraint line; never guess a scope."""
    candidates = []
    candidate_lines = []
    for line in question.splitlines():
        line = line.strip()
        m = re.fullmatch(r"(?:每位(?:的)?(?:完整)?回答)?(?:请)?(?:不超过\s*(\d+)\s*(字|字符|英文词)|(?:控制在\s*)?(\d+)\s*(字|字符|英文词)以内)[。.!！]?", line)
        if m:
            candidate_lines.append(line)
            n, unit = (m[1], m[2]) if m[1] else (m[3], m[4])
            candidates.append({"kind": "hard", "limit": int(n), "scope": "answer", "metric": {"字": "mixed", "字符": "characters", "英文词": "words"}[unit], "when": "final"})
    # Other numerical bounds/quotes mean scope or context may be ambiguous.
    limits = re.findall(r"\d+\s*(?:字|字符|英文词)", question)
    if len(candidates) != 1 or len(limits) != 1 or re.search(r"[\"“”‘’`]|^\s*>|^\s*```", question, re.M):
        return []
    # Bare bounds inherit surrounding scope. Decline non-answer scopes and
    # example/quotation contexts rather than silently applying them per seat.
    if re.search(r"示例|例子|举例|引用|引文|原文|例如|example|quoted?", question, re.I):
        return []
    if not candidate_lines[0].startswith("每位") and (require_per_seat or re.search(
            r"摘要|总结|整条|总共|总计|合计|全文|整份|整篇|每段|第[一二三四五六七八九十0-9]+段|段落|章节|小节|部分|summary|section|total|whole", question, re.I)):
        return []
    return candidates if candidates[0]["limit"] > 0 else []


def measure(text, constraints, scope="answer"):
    rows = []
    for c in constraints:
        if c["scope"] == scope:
            count = count_text(text, c["metric"])
            rows.append({**c, "count": count, "met": count <= c["limit"], "version": VERSION})
    return rows


def answer_stats(text, constraints):
    rows = measure(text, constraints)
    count = next((r["count"] for r in rows if r["metric"] == "mixed"), None)
    return {"answer_count": {"version": VERSION, "metric": "mixed", "count": count if count is not None else count_text(text)},
            "length": rows}


def feedback(rows):
    return "；".join(f"{r['kind']} {r['scope']}/{r['when']} {r['metric']}：{r['count']}/{r['limit']}（{'满足' if r['met'] else '未满足'}）" for r in rows)
