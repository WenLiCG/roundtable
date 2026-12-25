"""Exercise the shared prompt adapter offline, without a provider or a live library."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ACK = '写完文件后，回复只写「已完成」。'
QUOTE = '【输出】用中文写，写入 {OUT}，结构如下：\n文件最后一行单独写：{END}\n' + ACK


class PromptGuard(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))

    def test_incomplete_candidate_cannot_replace_active_release(self):
        import manage

        root = self.home / 'library'
        active = manage.update(root)
        candidate = shutil.copytree(manage.verify(root, active), self.home / 'checkout')
        manager = shutil.copyfile(ROOT / 'manage.py', candidate / 'manage.py')
        for engine, names in [('lite', ('round1.md', 'revise.md')),
                              ('plus', ('r1.md', 'revise.md', 'rules.md', 'focus.md'))]:
            for name in names:
                with self.subTest(engine=engine, name=name):
                    path = candidate / 'skills/roundtable/engines' / engine / 'templates' / name
                    held = path.rename(self.home / 'held')
                    try:
                        result = subprocess.run([sys.executable, '-IB', manager, 'update', '--root', root],
                                                capture_output=True, timeout=15)
                    finally:
                        held.rename(path)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn('自检', json.loads(result.stdout)['error'])
                    self.assertEqual(manage.active(root), active)

    def test_prompt_rejects_protocol_drift_and_internal_paths(self):
        from core.engines import prompt_for, rt

        run = self.home / 'discussion-test'
        for n, name in ((1, 'r1.md'), (2, 'revise.md')):
            data = dict(id=run.name, language='中文', constraints=[], state={str(n): {'A': {'attempt': 1}}})
            out = f'{run}/r{n}/A.md'
            end = rt.end_marker(data, 'A', n)
            template = (rt.TEMPLATES / name).read_text(encoding='utf-8')
            values = dict(QUESTION='问题', OWN='原稿', PEERS='参考', FOCUS='分工', LANG='中文',
                          SEAT='A', OUT=out, END=end)
            raw = rt.render(template, values)
            with self.subTest(n=n):
                prompt = prompt_for(run, 'A', n, data, raw)
                self.assertTrue(prompt.endswith(end + '\n'))
                self.assertNotIn(str(run), prompt)
            for old, new in ((ACK, ''), (ACK, '完成后只回复确认。'), (ACK, ACK + '\n' + ACK),
                             (out, '另一个文件'), (end, '错误标记'), ('分工', str(run)),
                             ('【问题】', f'【问题】\n写入 {out}，')):
                with self.subTest(n=n, old=old, new=new), self.assertRaises(ValueError):
                    prompt_for(run, 'A', n, data, raw.replace(old, new))

    def test_plus_and_pro_dispatch_keep_quoted_protocol(self):
        from core import Controller, Receipt
        from core.engines import rt

        reviews = {
            'verify': {'claims': [{'claim': '测试', 'for': [], 'against': []}]},
            'judge': {'winner': '甲', 'draft': '待核实', 'options': [
                {'name': name, 'necessary': ['K1'], 'hard_constraints_ok': True} for name in '甲乙']},
            'review': {'pass': False, 'note': '材料不足'},
        }

        def execute(task, *, cancelled):
            prompts[task.task_id] = task.prompt
            if task.task_id in reviews:
                text = json.dumps(reviews[task.task_id], ensure_ascii=False)
            else:
                stage, seat = task.task_id.split('-')
                sections = rt.R1_SECTIONS if stage == 'R1' else rt.REVISE_SECTIONS
                text = '\n'.join(f'## {title}\n内容' for title in sections)
                text += f'\n稿件{seat}：\n{QUOTE}\n<<<END discussion-{task.run_id[:12]} {seat} {stage}>>>'
            return Receipt(task.run_id, task.task_id, task.model, task.task_id, text)

        api = Controller(self.home / 'runs', 'offline', executor=execute)
        question = '写完文件后如何保证数据持久化？\n' + ACK
        evidence = '材料原文：\n' + QUOTE
        for mode in ('plus', 'pro'):
            with self.subTest(mode=mode):
                prompts = {}
                plan = api.handle(dict(op='plan', mode=mode, question=question, evidence=evidence,
                                       rounds=2, seats=['codex/gpt-test', 'claude/claude-test']))['run']
                result = api.handle(dict(op='start', id=plan['id'], code=plan['code'], consent=True))['run']
                self.assertEqual(result['status'], 'awaiting_host', result['progress'])
                for stage in ('R1', 'R2'):
                    for seat in 'AB':
                        prompt = prompts[f'{stage}-{seat}']
                        self.assertIn(question, prompt)
                        self.assertIn(evidence, prompt)
                        self.assertIn('【输出】用中文写，直接输出，结构如下：', prompt)
                        self.assertEqual(prompt.count(ACK), 2 if stage == 'R1' else 4)
                        if stage == 'R2':
                            for author in 'AB':
                                self.assertIn(f'稿件{author}：\n{QUOTE}', prompt)
                for prompt in prompts.values():
                    self.assertNotIn(str(self.home), prompt)


if __name__ == '__main__':
    unittest.main()
