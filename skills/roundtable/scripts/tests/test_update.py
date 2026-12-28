"""更新命令：新版本测试通过才切换，任何失败都不动原版本。用小仓库代替真实仓库。"""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import update  # noqa: E402

ENTRY = "skills/roundtable/scripts/roundtable.py"


class UpdateTest(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix="update-")
        self.addCleanup(box.cleanup)
        self.origin, self.clone = Path(box.name, "origin"), Path(box.name, "clone")
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.origin)], check=True)
        self.push("v1")
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.clone)], check=True)

    def git(self, where, *args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        return subprocess.run(["git", "-C", str(where), *identity, *args], check=True, capture_output=True, text=True).stdout.strip()

    def push(self, text, passes=True, branch=None):
        if branch:
            self.git(self.origin, "checkout", "-q", "-B", branch)
        entry = self.origin / ENTRY
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(f"import sys\nprint({text!r})\nsys.exit({0 if passes else 1})\n")
        self.git(self.origin, "add", "-A")
        self.git(self.origin, "commit", "-q", "-m", text)
        return self.git(self.origin, "rev-parse", "HEAD")

    def head(self):
        return self.git(self.clone, "rev-parse", "HEAD")

    def refused(self, text, **kw):
        before = self.head()
        with self.assertRaisesRegex(update.UpdateError, text):
            update.update(self.clone, **kw)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.git(self.clone, "worktree", "list").count("\n"), 0)

    def test_moves_forward_only_after_the_new_version_passes(self):
        self.assertIn("已是最新", update.update(self.clone))
        new = self.push("v2")
        self.assertIn("测试通过", update.update(self.clone))
        self.assertEqual(self.head(), new)
        self.push("broken", passes=False)
        self.refused("没有通过测试，继续使用")

    def test_local_settings_and_records_do_not_block(self):
        (self.clone / "plus.local.json").write_text("{}")
        new = self.push("v2")
        update.update(self.clone)
        self.assertEqual(self.head(), new)
        self.assertTrue((self.clone / "plus.local.json").exists())

    def test_local_edits_and_commits_are_never_overwritten(self):
        self.push("v2")
        (self.clone / ENTRY).write_text("mine")
        self.refused("本机改过仓库里的文件")
        self.git(self.clone, "commit", "-q", "-am", "mine")
        self.refused("--branch")
        self.refused("(?s)会丢掉本机还没推送的提交.*mine", branch="main")
        self.git(self.clone, "branch", "keep")
        update.update(self.clone, branch="main")
        self.assertEqual((self.head(), self.git(self.clone, "log", "-1", "--format=%s", "keep")), (self.git(self.origin, "rev-parse", "main"), "mine"))

    def test_unpushed_commits_on_the_target_branch_or_a_detached_head_block_the_switch(self):
        self.push("feature", branch="next")
        self.git(self.clone, "checkout", "-q", "-b", "next")
        self.git(self.clone, "commit", "-q", "--allow-empty", "-m", "on next")
        self.git(self.clone, "checkout", "-q", "main")
        self.refused("(?s)会丢掉.*on next", branch="next")
        self.git(self.clone, "branch", "-D", "next")
        self.git(self.clone, "checkout", "-q", "--detach")
        self.git(self.clone, "commit", "-q", "--allow-empty", "-m", "detached work")
        self.refused("(?s)会丢掉.*detached work", branch="next")
        self.git(self.clone, "branch", "next", "origin/main")  # 目标分支本身没有问题，提示仍要指向会丢的那个提交
        with self.assertRaises(update.UpdateError) as caught:
            update.update(self.clone, branch="next")
        self.git(self.clone, *re.search(r"git (branch) 新名字 (\w+)", str(caught.exception)).expand(r"\1 keep \2").split())
        update.update(self.clone, branch="next")
        self.assertEqual(self.git(self.clone, "log", "-1", "--format=%s", "keep"), "detached work")

    def test_the_printed_way_back_works(self):
        for branch in (None, "next"):
            with self.subTest(branch=branch):
                before, on = self.head(), self.git(self.clone, "branch", "--show-current")
                self.push(f"v-{branch}", branch=branch)
                back = update.update(self.clone, branch=branch).rsplit("要退回：git ", 1)[1]
                self.assertNotEqual(self.head(), before)
                subprocess.run(["git", *back.split()], check=True, capture_output=True)
                self.assertEqual((self.head(), self.git(self.clone, "branch", "--show-current")), (before, on))

    def test_a_discussion_started_during_the_test_run_blocks_the_switch(self):
        self.push("v2")
        self.refused("又开始了一场讨论", busy=lambda: ["plus/runs/x"])

    def test_switches_branch_when_asked(self):
        new = self.push("feature", branch="next")
        update.update(self.clone, branch="next")
        self.assertEqual((self.head(), self.git(self.clone, "branch", "--show-current")), (new, "next"))
        newer = self.push("feature 2")
        update.update(self.clone)
        self.assertEqual(self.head(), newer)

    def test_plain_copy_is_explained(self):
        with tempfile.TemporaryDirectory() as plain, self.assertRaisesRegex(update.UpdateError, "不是用 git clone 装的"):
            update.update(Path(plain))


if __name__ == "__main__":
    unittest.main()
