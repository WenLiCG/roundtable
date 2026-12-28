#!/usr/bin/env python3
"""生成聊天里的开场表单：选模式、轮数和每个席位的型号。只读本机型号列表，不调用模型。

python3 -I form.py --question-file <问题文件> --dir <当前会话的工作目录>
打印一行 ::preview{…}，原样放进回复即可显示。用户点「开始讨论」后，会收到一条以「圆桌开始」开头的消息。
"""
import argparse
import json
import secrets
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[3] / "skills/roundtable"
sys.path.insert(0, str(CORE / "scripts"))
import discuss  # noqa: E402
import seats  # noqa: E402
import topic_selection as topic  # noqa: E402

DEFAULT_ROUTES = ("codex", "claude", "agy")  # 没有可沿用的选择时，每个可用入口各出一个默认型号


def last_choice(groups):
    """先用保存的设置，其次沿用最近一场；型号已不可用的席位不带。"""
    ready = {g["route"]: [m["id"] for m in g["models"]] for g in groups if g["models"]}

    def earlier():
        try:
            saved = discuss.saved_config()
        except ValueError:  # 保存的设置坏了，正好用表单重选
            saved = None
        if saved:
            yield saved
        for run in discuss.all_runs():
            data = discuss.load(run)
            yield {"mode": discuss.mode_of(run), "rounds": data["rounds"], "seats": data["seats"]}

    for choice in earlier():
        picked = {s: m for s, m in choice["seats"].items() if m.partition("/")[0] in ready}
        if len(picked) >= topic.MIN_SEATS:
            return {**choice, "seats": picked}
    first = [ready[r][0] for r in DEFAULT_ROUTES if r in ready] + [ms[0] for r, ms in ready.items() if r not in DEFAULT_ROUTES]
    return {"mode": "plus", "rounds": 2, "seats": dict(zip(topic.SEAT_LETTERS, first[:3]))}


def build(question_file, groups):
    question = " ".join(question_file.read_text(encoding="utf-8").split())
    data = {"question": question[:120] + ("…" if len(question) > 120 else ""), "file": str(question_file),
            "roles": [(r["seat"], r["name"]) for r in discuss.roles()], "groups": groups, "last": last_choice(groups)}
    # 题目里可能有 </script>，不能让它提前结束脚本。
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return (HERE.parent / "assets/form.html").read_text(encoding="utf-8").replace("/*DATA*/null", blob)


def main():
    p = argparse.ArgumentParser(description="生成圆桌开场表单")
    p.add_argument("--question-file", required=True, type=Path)
    p.add_argument("--dir", required=True, type=Path, help="当前会话的工作目录；放在别处不会直接显示")
    a = p.parse_args()
    question_file = a.question_file.expanduser().resolve()
    if not question_file.is_file() or not question_file.read_text(encoding="utf-8").strip():
        sys.exit("错误：问题文件不存在或是空的")
    if any(c.isspace() for c in str(question_file)):
        sys.exit("错误：问题文件的路径不能有空格")
    groups = seats.catalog()
    if sum(len(g["models"]) for g in groups) < topic.MIN_SEATS:
        sys.exit("错误：可用的型号不足 2 个。" + "；".join(f"{g['label']}：{g['unavailable']}" for g in groups if g["unavailable"]))
    folder = a.dir.expanduser().resolve() / ".roundtable-forms"
    folder.mkdir(exist_ok=True)
    (folder / ".gitignore").write_text("*\n", encoding="utf-8")
    for old in folder.glob("*.html"):  # 表单用过就没用了，只留最近一天的
        if time.time() - old.stat().st_mtime > 86_400:
            old.unlink()
    out = folder / f"{secrets.token_hex(4)}.html"
    out.write_text(build(question_file, groups), encoding="utf-8")
    print(f'::preview{{file="{out}"}}')


if __name__ == "__main__":
    main()
