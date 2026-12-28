"""Lite 和 Plus 共用的顶层 Markdown 围栏与标题处理。"""
from __future__ import annotations

import re
from collections.abc import Iterator

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")
_H2 = re.compile(r"^##(?!#)\s*(.+?)\s*[:：]?\s*$")


def fenced_lines(text: str) -> Iterator[tuple[str, bool]]:
    """逐行返回原文和是否属于代码块；包括围栏行，未闭合时保护到文末。"""
    fence = None
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if fence is not None:
            if marker and marker[1].startswith(fence) and not marker[2].strip(" \t"):
                fence = None
            yield line, True
        else:
            # 反引号围栏的信息串不能含反引号，波浪线围栏没有这个限制。
            if marker and (marker[1][0] == "~" or "`" not in marker[2]):
                fence = marker[1]
            yield line, fence is not None


def split_sections(text: str, *, titles: tuple[str, ...] | None = None) -> dict[str, str]:
    """只按围栏外的二级标题切分；指定标题时，其他标题保留在当前正文中。"""
    sections: dict[str, list[str]] = {name: [] for name in titles or ()}
    current = None
    for line, fenced in fenced_lines(text):
        heading = None if fenced else _H2.match(line)
        if heading:
            name = heading[1].strip()
            if titles is None or name in titles:
                current = name
                sections.setdefault(name, [])
                continue
        # 只跳过开头的空行，不能抹掉首行缩进，否则再降级时会把缩进代码当成围栏。
        if current is not None and (sections[current] or line.strip()):
            sections[current].append(line)
    return {name: "\n".join(lines).rstrip() for name, lines in sections.items()}


def demote(text: str) -> str:
    """汇总时只把围栏外的一至五级标题降一级。"""
    out = []
    for line, fenced in fenced_lines(text):
        if not fenced and re.match(r"^#{1,5}\s", line):
            line = "#" + line
        out.append(line)
    return "\n".join(out)
