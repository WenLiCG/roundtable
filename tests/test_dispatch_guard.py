"""Offline dispatch and journal regression tests for the shared core."""
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.controller import Controller, Round, job_binding, lock, read, save
from core.protocol import Receipt
from providers.subscriptions import ProviderError


SEATS = ['codex/gpt-test', 'claude/claude-a', 'claude/claude-b']
ANSWER = '## 结论\n甲\n## 完整回答\n理由'


def reply(task):
    return Receipt(task.run_id, task.task_id, task.model, task.task_id, ANSWER, task.attempt)


class DispatchGuardTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.api = Controller(self.root, 'offline')

    def plan(self, seats=SEATS, retries=0, mode='lite', rounds=1):
        return self.api.handle(dict(op='plan', mode=mode, question='测试', seats=seats,
                                    rounds=rounds, retries=retries))['run']

    def launch(self, plan, op='start'):
        return self.api.handle(dict(op=op, id=plan['id'], code=plan['code'], consent=True))

    def test_bad_receipt_blocks_queued_and_preflighting_vendors_but_drains_inflight(self):
        for fault in ('mismatch', 'uncertain', 'invalid'):
            with self.subTest(fault=fault):
                plan = self.plan(SEATS + ['agy/gemini-test'], retries=1)
                state = self.root / plan['id'] / 'state.json'
                calls = []
                ready = threading.Barrier(3, timeout=5)
                recorded = threading.Event()
                update = Round.update

                def observe(runner, **changes):
                    result = update(runner, **changes)
                    if read(state)['jobs'].get('R1-A', {}).get('status') in ('uncertain', 'invalid'):
                        recorded.set()
                    return result

                def preflight(vendor):
                    if vendor == 'agy':  # D is between initial input check and dispatch approval.
                        ready.wait()
                        self.assertTrue(recorded.wait(5))

                def execute(task, *, cancelled):
                    calls.append(task.task_id)
                    if task.task_id == 'R1-A':
                        ready.wait()
                        if fault == 'mismatch':
                            return Receipt('wrong', task.task_id, task.model, 'id', ANSWER)
                        raise ProviderError(fault)
                    if task.task_id == 'R1-B':  # C is waiting behind B at the same vendor.
                        ready.wait()
                        self.assertTrue(recorded.wait(5))
                        self.assertFalse(cancelled())
                    return reply(task)

                self.api.executor = execute
                with patch.object(Round, 'update', observe), patch('core.controller.check_lab', preflight):
                    result = self.launch(plan)
                self.assertFalse(ready.broken)
                self.assertTrue(recorded.is_set())
                self.assertEqual(sorted(calls), ['R1-A', 'R1-B'])
                self.assertEqual(result['answers'], [{'label': 'R1-B', 'text': ANSWER}])
                failed = 'invalid' if fault == 'invalid' else 'uncertain'
                self.assertEqual(result['run']['jobs'], {'R1-A': failed, 'R1-B': 'ok'})
                saved = read(state)
                self.assertEqual(saved['calls'], 2)
                self.assertEqual(saved['status'], 'failed' if fault == 'invalid' else 'uncertain')
                with self.assertRaises(ValueError):
                    self.launch(plan, 'resume')
                self.assertEqual(len(calls), 2)

    def test_lite_resume_checks_later_receipts_before_sending_first_seat(self):
        batch = Round.batch

        def successful_vendor_first(runner, tasks):
            # Let map collect B before observing A's busy lock in the initial run.
            return batch(runner, dict(reversed(tasks.items())))

        for field in ('input', 'text', 'model'):
            with self.subTest(field=field):
                calls = []

                def execute(task, *, cancelled):
                    calls.append(task.task_id)
                    return reply(task)

                self.api.executor = execute
                plan = self.plan(SEATS[:2])
                with lock(self.root / 'codex.lock'), patch.object(Round, 'batch', successful_vendor_first):
                    initial = self.launch(plan)['run']
                self.assertEqual((initial['status'], initial['jobs']), ('paused', {'R1-B': 'ok'}))
                state = self.root / plan['id'] / 'state.json'
                data = read(state)
                data['jobs']['R1-B'][field] = 'changed'
                save(state, data)
                result = self.launch(plan, 'resume')['run']
                self.assertEqual(calls, ['R1-B'])
                self.assertEqual((result['status'], result['calls']), ('failed', 1))

    def partial(self, **options):
        plan = self.plan(SEATS[:2], **options)
        calls = []

        def execute(task, *, cancelled):
            calls.append(task.task_id)
            return reply(task)

        self.api.executor = execute
        with lock(self.root / 'claude.lock'):
            run = self.launch(plan)['run']
        self.assertEqual((run['status'], run['jobs']), ('paused', {'R1-A': 'ok'}))
        return plan, self.root / plan['id'] / 'state.json', calls

    def test_resume_rejects_renamed_receipts_even_for_planned_later_tasks(self):
        for mode, key in (('lite', 'R1-C'), ('lite', 'R2-A'), ('lite', 'R1-A-fix'),
                          ('plus', 'R1-A-fix'), ('pro', 'verify'), ('pro', 'review')):
            with self.subTest(mode=mode, key=key):
                plan, state, calls = self.partial(mode=mode, rounds=2 if key == 'R2-A' else 1,
                                                  retries=int(key.endswith('-fix')))
                data = read(state)
                data['jobs'][key] = data['jobs'].pop('R1-A')
                save(state, data)
                with lock(self.root / 'claude.lock'), self.assertRaises(ValueError):
                    self.launch(plan, 'resume')
                self.assertEqual((calls, read(state)['calls']), (['R1-A'], 1))

    def test_resume_requires_complete_identity_and_consistent_retry_accounting(self):
        plan, state, calls = self.partial(retries=1)
        original = read(state)
        for key, value in (('run_id', None), ('run_id', 'other'), ('task_id', None),
                           ('task_id', 'R1-B'), ('binding', None), ('id', None), ('id', ''),
                           ('attempt', None), ('attempt', True),
                           ('attempt', 2), ('extra_used', True), ('status', 'quota')):
            with self.subTest(key=key, value=value):
                calls.clear()
                job = original['jobs']['R1-A'].copy()
                data = dict(original, jobs={'R1-A': job})
                if key == 'extra_used':
                    data[key] = value
                elif value is None:
                    job.pop(key, None)
                else:
                    job[key] = value
                if key == 'attempt' and value == 2:  # Keep both counters consistent.
                    data.update(calls=2, extra_used=True)
                save(state, data)
                with self.assertRaises(ValueError):
                    self.launch(plan, 'resume')
                self.assertEqual((calls, read(state)['calls']), ([], data['calls']))

    def test_success_cannot_be_relabelled_as_retryable(self):
        for retries in (0, 1):
            with self.subTest(retries=retries):
                plan, state, calls = self.partial(retries=retries)
                data = read(state)
                row = data['jobs']['R1-A']
                for key in ('text', 'hash', 'id'):
                    del row[key]
                row['status'] = 'quota'
                save(state, data)
                with self.assertRaises(ValueError):
                    self.launch(plan, 'resume')
                self.assertEqual((calls, read(state)['calls']), (['R1-A'], 1))

    def test_approved_retry_survives_another_busy_pause(self):
        plan = self.plan(SEATS[:2], retries=1)
        state = self.root / plan['id'] / 'state.json'
        calls = []

        def execute(task, *, cancelled):
            calls.append((task.task_id, task.attempt))
            if task.task_id == 'R1-A' and task.attempt == 1:
                raise ProviderError('quota')
            return reply(task)

        self.api.executor = execute
        with lock(self.root / 'claude.lock'):
            for attempt, op, status in ((1, 'start', 'quota'), (2, 'resume', 'ok')):
                run = self.launch(plan, op)['run']
                self.assertEqual((run['status'], run['calls'], run['jobs']),
                                 ('paused', attempt, {'R1-A': status}))
                row = read(state)['jobs']['R1-A']
                self.assertEqual((row.get('run_id'), row.get('task_id'), row['model'], row['attempt']),
                                 (plan['id'], 'R1-A', SEATS[0], attempt))
        run = self.launch(plan, 'resume')['run']
        self.assertEqual((run['status'], run['calls']), ('done', 3))
        self.assertEqual(calls, [('R1-A', 1), ('R1-A', 2), ('R1-B', 1)])

    def test_pro_resume_reuses_format_fix_and_completed_role(self):
        plan = self.plan(SEATS[:2], mode='pro', retries=1)
        calls = []
        answers = {
            'R1-A': '不完整',
            'verify': '{"claims":[{"claim":"样本","for":[],"against":[],"condition":"无"}]}',
            'judge': '{"winner":"甲","draft":"草案","options":['
                     '{"name":"甲","necessary":["K1"],"hard_constraints_ok":true},'
                     '{"name":"乙","necessary":["K1"],"hard_constraints_ok":true}]}',
            'review': '{"pass":false,"note":"材料不足"}',
        }

        def execute(task, *, cancelled):
            calls.append(task.task_id)
            if task.task_id == 'R1-A-fix':  # The seat batch drained; block only the judge.
                busy.enter_context(lock(self.root / 'claude.lock'))
            if task.task_id in answers:
                return replace(reply(task), text=answers[task.task_id])
            marker = task.prompt.rsplit('<<<END ', 1)[1].split('>>>')[0]
            return replace(reply(task), text=ANSWER + '\n## 关键依据\n依据\n## 不确定与前提\n前提\n'
                           + '<<<END ' + marker + '>>>')

        self.api.executor = execute
        with ExitStack() as busy:
            first = self.launch(plan)['run']
        self.assertEqual((first['status'], first['calls']), ('paused', 4), first)
        self.assertCountEqual(calls, ['R1-A', 'R1-B', 'R1-A-fix', 'verify'])
        jobs = read(self.root / plan['id'] / 'state.json')['jobs']
        for key in ('R1-A-fix', 'verify'):
            self.assertEqual((jobs[key].get('run_id'), jobs[key].get('task_id')), (plan['id'], key))
        last = self.launch(plan, 'resume')['run']
        self.assertEqual((last['status'], last['calls']), ('awaiting_host', 6), last)
        self.assertEqual(calls[4:], ['judge', 'review'])

    def test_duplicate_same_vendor_id_fails_closed_and_blocks_queue(self):
        plan = self.plan(SEATS + ['claude/claude-c'])
        ready = threading.Barrier(2, timeout=5)
        calls = []

        def execute(task, *, cancelled):
            calls.append(task.task_id)
            if task.task_id in ('R1-A', 'R1-B'):
                ready.wait()
            return replace(reply(task), id='shared')

        self.api.executor = execute
        result = self.launch(plan)
        self.assertFalse(ready.broken)
        self.assertCountEqual(calls, ['R1-A', 'R1-B', 'R1-C'])
        self.assertEqual(result['run']['jobs'], {'R1-A': 'ok', 'R1-B': 'ok', 'R1-C': 'uncertain'})
        self.assertEqual((result['run']['status'], result['run']['calls']), ('uncertain', 3))
        self.assertFalse(result['report'] or (self.root / plan['id'] / 'report.md').exists())
        with self.assertRaises(ValueError):
            self.launch(plan, 'resume')

    def test_resume_rejects_changed_success_id_even_when_unique(self):
        plan, state, calls = self.partial(rounds=2)
        data = read(state)
        original = data['jobs']['R1-A']['id']
        data['jobs']['R1-A']['id'] = 'new-unique-id'
        save(state, data)
        with self.assertRaisesRegex(ValueError, '回执账本不完整'):
            self.launch(plan, 'resume')
        data = read(state)
        self.assertEqual((calls, data['status'], data['calls']), (['R1-A'], 'paused', 1))
        report = state.with_name('report.md')
        self.assertFalse(data.get('report') or report.exists())

        data['jobs']['R1-A']['id'] = original
        save(state, data)
        result = self.launch(plan, 'resume')
        self.assertEqual((result['run']['status'], result['run']['calls']), ('done', 4))
        self.assertCountEqual(calls, ['R1-A', 'R1-B', 'R2-A', 'R2-B'])
        self.assertEqual(report.read_text(), result['report'])

    def test_resume_checks_execution_ids_per_vendor_before_dispatch(self):
        plan = self.plan(SEATS + ['agy/gemini-test'])
        state = self.root / plan['id'] / 'state.json'
        calls = []

        def execute(task, *, cancelled):
            calls.append(task.task_id)
            return replace(reply(task), id='other' if task.task_id == 'R1-C' else 'shared')

        self.api.executor = execute
        with lock(self.root / 'agy.lock'):
            first = self.launch(plan)['run']
        self.assertEqual((first['status'], first['calls']), ('paused', 3))
        data = read(state)
        original = data['jobs']['R1-C'].copy()
        row = data['jobs']['R1-C']
        row['id'] = 'shared'
        row['binding'] = job_binding(row)  # Test duplicates independently of row integrity.
        save(state, data)
        with self.assertRaisesRegex(ValueError, '同厂商回执重复'):
            self.launch(plan, 'resume')
        self.assertEqual((len(calls), read(state)['calls']), (3, 3))
        data['jobs']['R1-C'] = original
        save(state, data)
        last = self.launch(plan, 'resume')['run']
        self.assertEqual((last['status'], last['calls']), ('done', 4))
        self.assertCountEqual(calls, ['R1-A', 'R1-B', 'R1-C', 'R1-D'])

    def test_list_only_reads_snapshots_even_when_recovery_is_due(self):
        missing, interrupted, stopping = [self.plan()['id'] for _ in range(3)]
        for rid in (missing, interrupted, stopping):
            state = self.root / rid / 'state.json'
            data = read(state)
            data.update(status='running', ticket=None, queued=1)
            if rid == missing:
                data['plan']['release'] = 'f' * 64
            elif rid == interrupted:
                data.update(calls=1, jobs={'R1-A': {'status': 'sent', 'attempt': 1}})
            else:
                (state.parent / 'stop').touch()
            save(state, data)

        def files():
            return {path: path.read_bytes() for path in self.root.glob('*/*')}

        before = files()
        rows = self.api.handle({'op': 'list'})['runs']
        self.assertEqual(files(), before)  # Neither ledger rewrites nor lock files.
        self.assertCountEqual([row['id'] for row in rows], [missing, interrupted, stopping])
        self.assertEqual({row['status'] for row in rows}, {'running'})
        with self.assertRaises(ValueError):  # A direct SDK call cannot recover a foreign pin.
            self.api.handle(dict(op='show', id=missing))
        self.assertEqual(files(), before)
        for rid, expected in ((interrupted, 'uncertain'), (stopping, 'stopped')):
            self.assertEqual(self.api.handle(dict(op='show', id=rid))['run']['status'], expected)

    def test_list_does_not_initialize_an_empty_store(self):
        path = self.root / 'unused'
        self.assertEqual(Controller(path, 'offline').handle({'op': 'list'})['runs'], [])
        self.assertFalse(path.exists())

    def test_list_skips_bad_rows_and_preserves_isolation(self):
        visible = self.plan()['id']
        Controller(self.root, 'other').handle(dict(op='plan', question='private'))
        path = self.root / self.plan()['id'] / 'state.json'
        data = read(path)
        plan = data['plan']
        for name, bad in (
            ('not an object', []), ('broken plan', dict(data, plan=None)),
            ('missing field', dict(data, plan={k:v for k,v in plan.items() if k != 'mode'})),
            ('invalid sort key', dict(data, plan=dict(plan, created=None))),
            ('invalid seats', dict(data, plan=dict(plan, seats={}))),
            ('invalid progress', dict(data, progress=[])),
            ('wrong id', dict(data, plan=dict(plan, id=visible))),
            ('bad JSON', '{'),
        ):
            with self.subTest(row=name):
                save(path, bad)
                rows = self.api.handle({'op': 'list'})['runs']
                self.assertEqual([r['id'] for r in rows], [visible])
        outside = self.root / 'outside.json'
        save(outside, data)
        path.unlink()
        path.symlink_to(outside)
        rows = self.api.handle({'op': 'list'})['runs']
        self.assertEqual([r['id'] for r in rows], [visible])


if __name__ == '__main__':
    unittest.main()
