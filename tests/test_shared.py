"""Cross-host acceptance: use real adapters, temporary libraries and no inference."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CLIENTS = {'hermes': [], 'openclaw': ['--session-key', 'agent:roundtable:test'],
           'generic': ['--client', 'offline-test']}


class DirectSDK(unittest.TestCase):
    def test_background_worker_cannot_lose_custom_state(self):
        from core import Controller
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp, patch('core.controller.subprocess.run') as launch:
            api = Controller(tmp, 'sdk')
            p = api.handle({'op':'plan', 'question':'本地测试'})['run']
            with self.assertRaises(ValueError):
                api.handle({'op':'start','id':p['id'],'code':p['code'],'consent':True})
            self.assertEqual(api.handle({'op':'show','id':p['id']})['run'],p)
            launch.assert_not_called()


class SharedTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {'HOME': str(self.home), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                    'HERMES_SESSION_ID': 'topic1', 'HERMES_SESSION_PROFILE': 'default'}
        self.root = self.home / '.local/share/roundtable'
        self.update(ROOT)

    def update(self, repo, op='update'):
        p = subprocess.run([sys.executable, '-IB', repo/'manage.py', op], capture_output=True,
                           text=True, env=self.env, cwd=self.home, timeout=25)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        return (self.root/'current').resolve()

    def call(self, name, *args, data='', ok=True, flags=None):
        args = [sys.executable, '-IB', ROOT/'hosts'/name/'entry.py',
                *(CLIENTS[name] if flags is None else flags), *args]
        r = subprocess.run(args, env=self.env, input=data, text=True, capture_output=True,
                           timeout=12, cwd=self.home)
        self.assertEqual(r.returncode == 0, ok, r.stderr + r.stdout)
        if not ok:
            self.assertNotIn('Traceback', r.stderr)
            return
        result = json.loads(r.stdout)
        self.assertTrue(result['ok'])
        return result

    def test_shared_modes_and_separate_ownership(self):
        release = (self.root/'current').resolve().name
        for mode in ('lite', 'plus', 'pro'):
            outputs = [self.call(host, 'plan', '--mode', mode, data='测试题')['run'] for host in CLIENTS]
            for p in outputs:
                self.assertEqual(p['release'], release)
                self.assertEqual(p['protocol'], 1)
                self.assertEqual(p['calls'], 0)
                self.assertEqual(p['status'], 'planned')
            for key in ('budget','rounds','seats','roles','constraints','version','core_version'):
                self.assertTrue(all(p[key] == outputs[0][key] for p in outputs), key)
            for i, host in enumerate(CLIENTS):
                self.call(host, 'show', outputs[i-1]['id'], ok=False)
                self.assertEqual(self.call(host, 'stop', outputs[i]['id'])['run']['status'], 'stopped')
        for host in CLIENTS:
            self.assertEqual(len(self.call(host, 'list')['runs']), 3)
        self.call('openclaw', 'list', flags=['--session-key','agent:roundtable:x;yes'], ok=False)
        self.call('generic', 'list', flags=['--client','../other'], ok=False)
        self.call('generic', 'plan', '--json', data='{"op":"start","question":"x"}', ok=False)
        self.call('generic', 'rpc', data='{"op":"list"}', ok=False)

    def test_mcp_and_cli_share_only_named_client(self):
        commands = [
            {'id':0,'method':'initialize','params':{'clientInfo':{'name':'local-test','version':'1'},
             'protocolVersion':'2025-06-18','capabilities':{}}},
            {'method':'notifications/initialized'}, {'id':1,'method':'tools/list'},
            {'id':2,'method':'tools/call','params':{'name':'roundtable_plan',
             'arguments':{'question':'只生成计划','mode':'pro'}}},
            {'id':3,'method':'tools/call','params':{'name':'roundtable_start','arguments':{}}},
        ]
        data = ''.join(json.dumps(dict(row,jsonrpc='2.0'))+'\n' for row in commands)
        p = subprocess.run([sys.executable, '-IB', ROOT/'hosts/generic/mcp_server.py',
                            *CLIENTS['generic']], env=self.env, cwd=self.home,
                           input=data, text=True, capture_output=True, timeout=12, check=True)
        hello, listing, saved, denied = map(json.loads,p.stdout.splitlines())
        self.assertEqual(hello['result']['protocolVersion'],'2025-06-18')
        self.assertEqual({t['name'] for t in listing['result']['tools']},
                         {'roundtable_'+op for op in ('plan','list','show','report')})
        plan = json.loads(saved['result']['content'][0]['text'])['run']
        self.assertNotIn('code',plan)
        self.assertEqual(denied['error']['code'],-32602)
        actual = self.call('generic','show',plan['id'])['run']
        self.assertEqual((actual['mode'],actual['status'],actual['calls']),('pro','planned',0))
        self.call('generic','show',plan['id'],flags=['--client','different'],ok=False)

    def test_change_once_pin_and_rollback(self):
        old = (self.root/'current').resolve()
        plans = {h: self.call(h, 'plan', data='只读')['run'] for h in CLIENTS}
        # A changed default is an observable core behaviour, not just a version banner.
        checkout = self.home/'candidate'
        for folder in ('core','providers','skills/roundtable','plus'):
            shutil.copytree(ROOT/folder, checkout/folder,
                            ignore=shutil.ignore_patterns('__pycache__','runs','work','debates','.host'))
        shutil.copyfile(ROOT/'manage.py', checkout/'manage.py')
        rules = checkout/'core/protocol.py'
        self.assertIn('DEFAULT_ROUNDS = 2', rules.read_text())
        rules.write_text(rules.read_text().replace('DEFAULT_ROUNDS = 2','DEFAULT_ROUNDS = 3'))
        new = self.update(checkout)
        self.assertNotEqual(old,new)
        self.assertTrue(old.is_dir())
        for host, p in plans.items():
            fresh = self.call(host, 'plan', data='只读')['run']
            self.assertEqual((fresh['rounds'],fresh['release']), (3,new.name))
            self.assertEqual((p['rounds'],p['release']), (2,old.name))
            self.assertEqual(self.call(host,'show',p['id'])['run'],p)
            self.assertEqual(self.call(host,'stop',p['id'])['run']['release'],old.name)
        self.assertEqual(self.update(ROOT,'rollback'),old)
        self.assertEqual(self.call('hermes','plan',data='只读')['run']['rounds'],2)
        self.assertEqual(self.call('generic','show',fresh['id'])['run'],fresh)
        # Never silently use current when the approved copy goes missing.
        new.rename(self.home/'held')
        self.call('generic','show',fresh['id'],ok=False)
        self.call('generic','list')

    def test_host_independent_task_and_receipt(self):
        from core import Controller
        from core.protocol import Task, Receipt
        raw = []
        def execute(task, *, cancelled):
            self.assertIsInstance(task, Task)
            raw.append(task)
            return Receipt(task.run_id, task.task_id, task.model, 'id-'+task.task_id,
                           '## 结论\n甲\n## 完整回答\n理由')
        action = {'op':'plan','mode':'lite','question':'现场测试'}
        for host in CLIENTS:
            api = Controller(self.home/'independent', host, executor=execute)
            plan = api.handle(action)['run']
            out = api.handle({'op':'start','id':plan['id'],'code':plan['code'],'consent':True})
            self.assertEqual(out['run']['status'],'done',out['run'])
            self.assertEqual({t.task_id for t in raw}, {'R1-A','R1-B'})
            self.assertTrue(all(t.run_id==plan['id'] for t in raw))
            self.assertTrue(all(t.timeout>0 for t in raw))
            raw.clear()
        def mismatch(task, *, cancelled):
            return Receipt('0'*32,task.task_id,task.model,'id','## 结论\n甲\n## 完整回答\n理由')
        api=Controller(self.home/'independent','x',executor=mismatch)
        plan=api.handle(action)['run']
        got=api.handle({'op':'start','id':plan['id'],'code':plan['code'],'consent':True})
        self.assertEqual(got['run']['status'],'uncertain')

    def test_missing_job_never_resent(self):
        from core.controller import Controller, read, save
        fake=Mock(side_effect=AssertionError('must not be called'))
        api=Controller(self.home/'owner','x',invoke=fake)
        plan=api.handle({'op':'plan','question':'不应派发'})['run']
        state=api.root/plan['id']/'state.json'
        data=read(state)
        data.update(status='paused',calls=1,jobs={})
        save(state,data)
        with self.assertRaises(ValueError):
            api.handle({'op':'resume','id':plan['id'],'code':plan['code'],'consent':True})
        fake.assert_not_called()


if __name__ == '__main__':
    unittest.main()
