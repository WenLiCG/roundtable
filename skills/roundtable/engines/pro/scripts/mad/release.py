"""发布：把整个 Roundtable 技能（Lite / Plus / Pro 三种模式）打包成唯一版本，写入版本与文件哈希；核对已部署文件是否与发布记录一致。"""
import json
import os
import re
import shutil
import urllib.parse
import uuid
import subprocess
import sys
import zipfile

from . import common, tasks
from .common import UsageError

MANIFEST = [".gitignore", "README.md", "AGENTS.md", "SOUL.md", "USER.md", "IDENTITY.md", "settings.json",
            "lite/settings.json", "plus/settings.json", "pro/team-settings.json", "skills/roundtable"]
SKIP_PARTS = ("__pycache__", ".pytest_cache")
RELEASE_FILE = "skills/roundtable/RELEASE.json"
ZIP_PREFIX = "roundtable-openclaw-"
ARC_ROOT = "roundtable-openclaw/workspace/"
SUITES = (("共用", ("scripts", "tests"), None),
          ("Lite", ("engines", "lite", "scripts"), "test_*.py"),
          ("Plus", ("engines", "plus", "scripts"), "test_*.py"),
          ("Pro", ("engines", "pro", "scripts", "tests"), None))


def package_version():
    return (common.read(os.path.join(common.ROUNDTABLE_DIR, "VERSION"), "") or "0").strip()


def engine_versions():
    out = {m: (common.read(os.path.join(common.ROUNDTABLE_DIR, "engines", m, "VERSION"), "") or "").strip() for m in ("lite", "plus")}
    out["pro"] = common.SKILL_VERSION
    return out


def collect(workspace=None):
    ws = workspace or common.WORKSPACE
    files = []
    for item in MANIFEST:
        path = os.path.join(ws, item)
        if os.path.isfile(path):
            files.append(item)
        elif os.path.isdir(path):
            for root, dirs, names in os.walk(path):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_PARTS)
                for n in sorted(names):
                    if n.endswith((".pyc", ".pyo")):
                        continue
                    rel = os.path.relpath(os.path.join(root, n), ws).replace(os.sep, "/")
                    if rel != RELEASE_FILE:
                        files.append(rel)
    return files


def run_tests():
    """依次跑共用模块和三种模式的全部测试；任何一组失败都不发布。"""
    code, out = 0, []
    for label, parts, pattern in SUITES:
        path = os.path.join(common.ROUNDTABLE_DIR, *parts)
        cmd = [sys.executable, "-I", "-m", "unittest", "discover", "-s", path] + (["-p", pattern] if pattern else [])
        proc = subprocess.run(cmd, cwd=path if pattern else os.path.dirname(path), capture_output=True, text=True, timeout=900)
        code = code or proc.returncode
        out.append(f"[{label}] " + (proc.stdout + proc.stderr).strip()[-1500:])
    return code, "\n".join(out)[-6000:]


def has_maintenance_banner(text):
    head = "\n".join((text or "").splitlines()[:12])
    return bool(re.search(r"(?m)^>\s*\*\*维护中", head))


def trash_package(path):
    """Freedesktop Trash: preserve obsolete packages and their original locations."""
    root = os.path.join(os.path.expanduser("~"), ".local", "share", "Trash")
    files, info = os.path.join(root, "files"), os.path.join(root, "info")
    os.makedirs(files, exist_ok=True)
    os.makedirs(info, exist_ok=True)
    name = os.path.basename(path) + "." + uuid.uuid4().hex
    meta = os.path.join(info, name + ".trashinfo")
    common.write_atomic(meta, "[Trash Info]\nPath=" + urllib.parse.quote(os.path.abspath(path), safe="/")
                        + "\nDeletionDate=" + common.now().strftime("%Y-%m-%dT%H:%M:%S") + "\n")
    shutil.move(path, os.path.join(files, name))


def cmd_release(out_dir=None, force=False, skip_tests=False):
    ws = common.WORKSPACE
    active = tasks.active_runs()
    if active and not force:
        raise UsageError("有场次的成员还在运行，先等它们结束再发布：" + "；".join(f"{r}（{'、'.join(p)}）" for r, p in active))
    if has_maintenance_banner(common.read(os.path.join(ws, "AGENTS.md"), "")) and not force:
        raise UsageError("AGENTS.md 开头还有“维护中”提示：维护完成后先删掉它再发布")
    stale = [n for n in ("check_quotes.py", "check_run.py") if os.path.exists(os.path.join(common.SCRIPTS_DIR, n))]
    if stale:
        raise UsageError(f"scripts/ 里还有 v9 的旧脚本 {'、'.join(stale)}：删除后再发布")
    if not skip_tests:
        code, tail = run_tests()
        if code:
            raise UsageError("测试没通过，不发布：\n" + tail)
    files = collect(ws)
    hashes = {rel: common.sha256_file(os.path.join(ws, rel)) for rel in files}
    stamp = common.now().strftime("%Y%m%dT%H%M%S%fZ")
    version = package_version()
    record = {"name": "roundtable", "version": version, "engines": engine_versions(), "built_at": common.now_iso(),
              "source": ws, "files": hashes}
    common.write_atomic(os.path.join(ws, RELEASE_FILE), json.dumps(record, ensure_ascii=False, indent=1) + "\n")
    out_dir = out_dir or os.path.join(ws, "exports")
    os.makedirs(out_dir, exist_ok=True)
    name = f"{ZIP_PREFIX}v{version}-{stamp}.zip"
    out = os.path.join(out_dir, name)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in files + [RELEASE_FILE]:
            z.write(os.path.join(ws, rel), ARC_ROOT + rel)
    with zipfile.ZipFile(out) as z:
        bad = z.testzip()
    if bad:
        raise UsageError(f"压缩包校验失败：{bad}")
    removed = []
    for old in os.listdir(out_dir):
        if old.startswith(ZIP_PREFIX) and old.endswith(".zip") and old != name:
            trash_package(os.path.join(out_dir, old))
            removed.append(old)
    return (f"已发布 Roundtable v{version}：{out}（{len(files) + 1} 个文件，sha256 {common.sha256_file(out)[:16]}）"
            + (f"\n旧包已移入回收站：{'、'.join(removed)}" if removed else ""))


def cmd_verify_release():
    ws = common.WORKSPACE
    data = common.read(os.path.join(ws, RELEASE_FILE))
    if not data:
        raise UsageError("没有 RELEASE.json：先运行 roundtable.py release")
    record = json.loads(data)
    now_files = set(collect(ws))
    changed = [r for r, h in record["files"].items() if r in now_files and common.sha256_file(os.path.join(ws, r)) != h]
    missing = [r for r in record["files"] if r not in now_files]
    added = sorted(now_files - set(record["files"]))
    lines = [f"发布记录 v{record['version']}（{record['built_at']}）"]
    if not (changed or missing or added):
        lines.append("所有文件与发布记录一致")
        return 0, "\n".join(lines)
    lines += [f"已改动：{r}" for r in changed] + [f"已删除：{r}" for r in missing] + [f"新增：{r}" for r in added]
    return 1, "\n".join(lines)
