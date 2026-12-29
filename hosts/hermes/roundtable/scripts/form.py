#!/usr/bin/env python3
"""生成聊天里的开场表单：选模式、轮数和每个席位的型号。只读本机型号列表，不调用模型。

python3 -I form.py --question-file <问题文件> [--material <材料文件>]… [--mode 模式] --dir <当前会话的工作目录>
打印一行 ::preview{…}，原样放进回复即可显示。用户点「开始讨论」后，会收到一条以「圆桌开始」开头的消息。
"""
import argparse
import json
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "skills/roundtable/scripts"))
import discuss  # noqa: E402


def suggestion(groups):
    """没有保存过设置时：前三家可用的，各出第一个型号。"""
    first = [g["models"][0]["id"] for g in groups if g["models"]]
    return {"mode": "plus", "rounds": 2, "seats": dict(zip("ABC", first)), "roles": {}}


def build(question_file, groups, items=(), mode=None):
    """items 是材料文件，mode 是用户已经指定的模式。"""
    question = " ".join(question_file.read_text(encoding="utf-8").split())
    last = discuss.saved_config() or suggestion(groups)
    data = {"question": question[:120] + ("…" if len(question) > 120 else ""), "groups": groups, "last": {**last, "mode": mode or last["mode"]},
            "roles": {m: {r["seat"]: r["name"] for r in rows} for m, rows in (("plus", discuss.roles()), ("pro", discuss.pro.seat_roles()))},
            "args": shlex.join(["--question-file", str(question_file), *(x for f in items for x in ("--material", str(f)))])}
    # 题目里可能有 </script>，不能让它提前结束脚本。
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return (HERE.parent / "assets/form.html").read_text(encoding="utf-8").replace("/*DATA*/null", blob)


def main():
    p = argparse.ArgumentParser(description="生成圆桌开场表单")
    p.add_argument("--question-file", required=True, type=Path)
    p.add_argument("--material", action="append", default=[], type=Path, help="用户给的材料；可以写多次")
    p.add_argument("--mode", choices=tuple(discuss.NAMES), help="用户已经指定的模式")
    p.add_argument("--dir", required=True, type=Path, help="当前会话的工作目录；放在别处不会直接显示")
    a = p.parse_args()
    folder = a.dir.expanduser().resolve() / ".roundtable-forms"
    folder.mkdir(exist_ok=True)
    (folder / ".gitignore").write_text("*\n", encoding="utf-8")
    out = folder / f"{a.question_file.stem}.html"
    out.write_text(build(a.question_file.expanduser().resolve(), discuss.seats.catalog(), [f.expanduser().resolve() for f in a.material], a.mode), encoding="utf-8")
    print(f'::preview{{file="{out}"}}')


if __name__ == "__main__":
    main()
