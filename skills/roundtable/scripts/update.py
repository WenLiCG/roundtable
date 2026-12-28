"""更新本机的 Roundtable：先在旁边测试新版本，通过才切换；不通过就继续用原版本。各宿主共用。"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path


class UpdateError(Exception):
    """没有更新；原版本未改动。"""


def update(workspace: Path, branch: str | None = None, busy=lambda: []) -> str:
    def git(*args, ok=True) -> str:
        proc = subprocess.run(["git", "-C", str(workspace), *args], capture_output=True, text=True)
        if ok and proc.returncode:
            raise UpdateError((proc.stderr or proc.stdout).strip()[-800:])
        return proc.stdout.strip() if proc.returncode == 0 else ""

    top = git("rev-parse", "--show-toplevel", ok=False)
    if not top or Path(top).resolve() != Path(workspace).resolve():
        raise UpdateError(f"{workspace} 不是用 git clone 装的，不能自动更新；改用克隆的方法见 README")
    changed = git("status", "--porcelain", "--untracked-files=no")
    if changed:
        raise UpdateError("本机改过仓库里的文件，先提交或还原再更新（设置请写到 *.local.json）：\n" + changed)
    current = git("branch", "--show-current")
    source = branch or current or "HEAD"
    git("fetch", "--quiet", "origin", source)
    old, new = git("rev-parse", "HEAD"), git("rev-parse", "FETCH_HEAD")
    if old == new and source in (current, "HEAD"):
        return f"已是最新：{source} {old[:7]}"
    if not branch and git("merge-base", old, new, ok=False) != old:
        raise UpdateError("本机有远端没有的提交，不能直接前进；要换成远端的版本，加 --branch 分支名")
    if branch:  # 切换会把本机的同名分支重置到远端版本；只存在于它（或游离的 HEAD）上的提交会丢，先拦下来
        for tip in (git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", ok=False), "" if current else old):
            lost = tip and git("log", "--oneline", "--no-decorate", tip, "--not", new, "--remotes", f"--exclude={branch}", "--branches")
            if lost:
                raise UpdateError(f"切换到 {branch} 会丢掉本机还没推送的提交。先推送，或用 git branch 新名字 {tip[:7]} 另存：\n{lost}")
    with tempfile.TemporaryDirectory(prefix="roundtable-update-") as tmp:
        trial = Path(tmp) / "new"
        git("worktree", "add", "--quiet", "--detach", str(trial), new)
        try:
            proc = subprocess.run([sys.executable, "-I", "skills/roundtable/scripts/roundtable.py", "test"], cwd=trial,
                                  capture_output=True, text=True)
        finally:
            git("worktree", "remove", "--force", str(trial), ok=False)
    if proc.returncode:
        raise UpdateError(f"新版本 {new[:7]} 没有通过测试，继续使用 {old[:7]}：\n" + (proc.stdout + proc.stderr).strip()[-1500:])
    if busy():  # 测试要跑一会儿，期间可能又开了一场；讨论进行到一半不能换代码
        raise UpdateError("测试期间又开始了一场讨论，等它结束再更新")
    if branch:
        git("checkout", "--quiet", "-B", branch, new)
        git("branch", "--quiet", f"--set-upstream-to=origin/{branch}", ok=False)
    else:
        git("merge", "--quiet", "--ff-only", new)
    log = git("log", "--oneline", "--no-decorate", "-10", f"{old}..{new}")
    back = f"reset --hard {old}" if source in (current, "HEAD") else f"checkout {current or old}"
    return f"已更新 {old[:7]} → {new[:7]}，新版本测试通过。\n{log}\n要退回：git -C {workspace} {back}"
