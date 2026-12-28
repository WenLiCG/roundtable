"""Pro 验收不能解除待核对的故障，也不能越过取消发布正式稿。"""
import json
from pathlib import Path
from unittest.mock import patch

from test_debate import Base
from mad import common, judge, tasks


def _run_files(run):
    return {p: p.read_bytes() for p in Path(run).rglob("*") if p.is_file()}


class AcceptGuard(Base):
    def test_cancelled_judge_cannot_be_reassigned_without_confirmation(self):
        run = self.new_run()
        self.prep(run)
        judge.cmd_judge_input(run, sources=["E1"])
        tasks.cmd_task(run, "JUDGE", {})
        tasks.cmd_failed(run, "JUDGE", "cancelled", "取消代裁")
        with self.assertRaises(common.UsageError):
            tasks.cmd_task(run, "JUDGE", {}, host=True)

    def test_accept_preserves_cancellation_even_with_complete_files(self):
        for complete in (False, True):
            with self.subTest(complete=complete):
                run = self.new_run(name=f"cancelled-{complete}")
                self.do_seat(run, "A", accept=False)
                if not complete:
                    Path(run, self.attempt(run, "R0-A")["files"]["r0/A.md"]).unlink()
                tasks.cmd_failed(run, "R0-A", "cancelled", "用户停止")
                before = self.run_json(run)
                with self.assertRaises(common.UsageError):
                    tasks.cmd_accept(run, "R0-A")
                with self.assertRaises(common.UsageError):
                    tasks.cmd_task(run, "R0-A", {}, retry=True)
                self.assertEqual(self.run_json(run), before)
                self.assertFalse(Path(run, "r0/A.md").exists())
                tasks.cmd_failed(run, "R0-A", "interrupted", "登记有误，实际是中断")
                tasks.cmd_task(run, "R0-A", {}, retry=True)

    def test_late_complete_file_is_accepted_after_unknown_receipt(self):
        run = self.new_run()
        self.do_seat(run, "A", accept=False)
        tasks.cmd_failed(run, "R0-A", "unknown", "没有收到回执")
        self.assertEqual(tasks.cmd_accept(run, "R0-A")[0], 0)
        self.assertTrue(Path(run, "r0/A.md").exists())

    def test_stale_dispatch_cannot_erase_another_seats_failure(self):
        for kind in ("unknown", "cancelled"):
            with self.subTest(kind=kind), patch.object(common, "now_iso", return_value="2026-01-01T00:00:00Z"):
                run = self.new_run(name=kind)
                self.do_seat(run, "A", accept=False)
                self.do_seat(run, "C", accept=False)
                old_id = self.attempt(run, "R0-C")["child_run_id"]
                save = common.save_run
                persisted = {}

                def record_failure_then_save(where, data):
                    with patch.object(common, "save_run", save):
                        tasks.cmd_failed(where, "R0-A", kind, "等待核对")
                    persisted.update(self.run_json(where))
                    return save(where, data)

                with patch.object(common, "save_run", record_failure_then_save):
                    with self.assertRaises(common.UsageError):
                        tasks.cmd_dispatched(run, "R0-C", "p/c", "new-id")
                self.assertEqual(self.run_json(run), persisted)
                self.assertEqual(self.attempt(run, "R0-A")["failure"], kind)
                self.assertEqual(self.attempt(run, "R0-C")["child_run_id"], old_id)
                self.assertNotIn("new-id", common.read(Path(run, "log.md")))
                self.assertIn("等待核对", common.read(Path(run, "log.md")))
                if kind == "cancelled":
                    with self.assertRaises(common.UsageError):
                        tasks.cmd_accept(run, "R0-A")
                tasks.cmd_dispatched(run, "R0-C", "p/c", "new-id")
                self.assertEqual(self.attempt(run, "R0-C")["child_run_id"], "new-id")
                self.assertEqual(self.attempt(run, "R0-A")["failure"], kind)

    def test_legacy_run_accept_and_force_init_invalidate_stale_saves(self):
        run = self.new_run()
        self.do_seat(run, "A", accept=False)
        legacy = self.run_json(run)
        legacy.pop("revision", None)
        self.write(Path(run, "run.json"), json.dumps(legacy))
        stale = common.load_run(run)
        self.assertEqual(tasks.cmd_accept(run, "R0-A")[0], 0)
        accepted = self.run_json(run)
        with self.assertRaises(common.UsageError):
            common.save_run(run, stale)
        self.assertEqual(self.run_json(run), accepted)
        tasks.cmd_init(run, "预测", False, force=True)
        with self.assertRaises(common.UsageError):
            common.save_run(run, accepted)
        fresh = self.run_json(run)
        self.assertEqual(fresh["type"], "预测")
        self.assertFalse(fresh["tasks"])
        for n in (1, 2):
            fresh["returns_used"] = n
            common.save_run(run, fresh)
            self.assertEqual(self.run_json(run), fresh)

    def test_force_init_rejects_terminal_runs_before_setup(self):
        for name, fields in (("final.md", {}), ("finished_at", {"finished_at": common.now_iso()}),
                             ("done", {"status": "done"}), ("failed", {"status": "failed"})):
            with self.subTest(name=name):
                run = self.new_run(name=name)
                if name == "final.md":
                    self.write(Path(run, "final.md"), "原场次已发布")
                else:
                    common.save_run(run, {**self.run_json(run), **fields})
                Path(run, "problem.md").unlink()
                before = _run_files(run)
                with patch.object(common, "settings", wraps=common.settings) as settings:
                    with self.assertRaises(common.UsageError):
                        tasks.cmd_init(run, "预测", False, force=True)
                settings.assert_not_called()
                self.assertEqual(_run_files(run), before)

    def test_init_rejects_final_without_run_json(self):
        for force in (False, True):
            with self.subTest(force=force):
                run = str(Path(self.tmp, f"orphan-{force}"))
                self.write(Path(run, "final.md"), "原场次已发布")
                self.write(Path(run, "log.md"), "旧场次的审计日志")
                before = _run_files(run)
                with self.assertRaises(common.UsageError):
                    tasks.cmd_init(run, "预测", False, force=force)
                self.assertEqual(_run_files(run), before)

    def test_force_init_rechecks_final_under_lock(self):
        run = self.new_run()
        lock = common.run_lock
        published = {}

        def publish_then_lock(where):
            # 仅发布终稿，不改 run.json，不能只靠比较场次快照识别。
            self.write(Path(where, "final.md"), "准备配置期间发布的终稿")
            published.update(_run_files(where))
            return lock(where)

        with patch.object(common, "write_atomic", wraps=common.write_atomic) as write:
            with patch.object(common, "run_lock", publish_then_lock), self.assertRaises(common.UsageError):
                tasks.cmd_init(run, "预测", False, force=True)
        write.assert_not_called()
        self.assertEqual(_run_files(run), published)

    def test_force_init_after_reveal_makes_no_writes(self):
        run = self.new_run()
        self.prep(run)
        self.judge_and_verdict(run)
        judge.cmd_reveal(run)
        Path(run, "problem.md").unlink()  # 即使模板缺失也不能重建
        before = {p: p.read_bytes() for p in Path(run).rglob("*") if p.is_file()}
        with patch.object(common, "write_atomic", wraps=common.write_atomic) as write:
            with self.assertRaises(common.UsageError):
                tasks.cmd_init(run, "决策", False, force=True)
        self.assertEqual(Path(run, "log.md").read_bytes(), before[Path(run, "log.md")])
        self.assertEqual({p: p.read_bytes() for p in Path(run).rglob("*") if p.is_file()}, before)
        write.assert_not_called()

    def test_force_init_rechecks_reveal_before_writing(self):
        run = self.new_run()
        self.prep(run)
        self.judge_and_verdict(run)
        settings = common.settings()
        revealed = {}

        def reveal_during_setup():
            judge.cmd_reveal(run)
            for name in ("run.json", "log.md"):
                revealed[name] = Path(run, name).read_bytes()
            return settings

        with patch.object(common, "settings", reveal_during_setup):
            with self.assertRaises(common.UsageError):
                tasks.cmd_init(run, "决策", False, force=True)
        for name in ("run.json", "log.md"):
            self.assertEqual(Path(run, name).read_bytes(), revealed[name])

    def test_accept_publishes_exact_validated_bytes_and_hashes(self):
        run = self.new_run(deliverable=True)
        self.do_seat(run, "A", accept=False)
        files = self.attempt(run, "R0-A")["files"]
        self.assertEqual(set(files), {"r0/A.md", "r0/A.evidence.jsonl", "r0/A-draft.md"})
        validated = {}
        for rel, src in files.items():
            path = Path(run, src)
            validated[rel] = path.read_bytes().replace(b"\n", b"\r\n")
            path.write_bytes(validated[rel])
        check = tasks.check_attempt_files

        def swap_after_check(*args, **kwargs):
            result = check(*args, **kwargs)
            self.assertEqual(result[0], "ok")
            for src in files.values():
                Path(run, src).write_bytes(b"unvalidated replacement")
            return result

        with patch.object(tasks, "check_attempt_files", swap_after_check):
            self.assertEqual(tasks.cmd_accept(run, "R0-A")[0], 0)
        for rel, src in files.items():
            self.assertEqual(Path(run, src).read_bytes(), b"unvalidated replacement")
            self.assertEqual(Path(run, rel).read_bytes(), validated[rel])
        self.assertEqual(self.attempt(run, "R0-A")["hashes"],
                         {rel: common.sha256_bytes(data) for rel, data in validated.items()})

    def test_unreadable_evidence_is_not_empty_or_overwritten(self):
        run = self.new_run()
        self.do_seat(run, "A", accept=False)
        files = self.attempt(run, "R0-A")["files"]
        src = Path(run, files["r0/A.evidence.jsonl"])
        src.write_bytes(b"\xff")
        self.assertEqual(tasks.cmd_accept(run, "R0-A")[0], 3)
        self.assertEqual(src.read_bytes(), b"\xff")
        for rel in files:
            self.assertFalse(Path(run, rel).exists())

    def test_cancel_after_validation_prevents_publication(self):
        run = self.new_run()
        self.do_seat(run, "A", accept=False)
        main = Path(run, "r0/A.md")
        main.write_text("旧稿", encoding="utf-8")
        check = tasks.check_attempt_files

        def cancel_after_check(*args):
            result = check(*args)
            self.assertEqual(result[0], "ok")
            tasks.cmd_cancel(run)
            return result

        with patch.object(tasks, "check_attempt_files", cancel_after_check):
            with self.assertRaises(common.UsageError):
                tasks.cmd_accept(run, "R0-A")
        self.assertEqual(self.run_json(run)["status"], "cancelled")
        self.assertEqual(main.read_text(encoding="utf-8"), "旧稿")
        self.assertFalse(Path(run, "r0/A.evidence.jsonl").exists())
