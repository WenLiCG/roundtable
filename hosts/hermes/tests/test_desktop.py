"""Offline tests of the Hermes plugin boundary. No service or model is started."""
import importlib.util
import json
import os
import subprocess
import tempfile
import sys
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    from hermes_cli.plugin_host_http_auth import with_hosted_admission
except ImportError:
    TestClient = None

HOST = Path(__file__).resolve().parents[1]
API = HOST / 'dashboard' / 'plugin_api.py'
RPC = '/api/plugins/roundtable/rpc'
RID = 'ab' * 16
CODE = 'fe' * 8
PLAN = {'op': 'plan', 'mode': 'pro', 'seats': ['codex/gpt-6.2-sol', 'agy/gemini-4-neon-medium'],
        'rounds': 2, 'question': '比较两种包材; $(ignored)', 'evidence': '实测材料'}
LIST = {'ok': True, 'runs': [], 'models': {'codex': 'gpt-6.2-sol',
        'claude': 'claude-sonnet-5-5', 'agy': 'gemini-4-neon-medium'}}


@unittest.skipUnless(TestClient, 'run with the Hermes runtime (FastAPI + httpx)')
class DesktopTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(API.is_file(), 'missing desktop API')
        spec = importlib.util.spec_from_file_location('rt_plugin_test', API)
        self.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.api)
        self.app = FastAPI()
        self.app.include_router(self.api.router, prefix='/api/plugins/roundtable')
        self.client = TestClient(with_hosted_admission(self.app, True))
        self.home = Path('/fake/hermes')
        self.enterContext(patch('hermes_constants.get_default_hermes_root', return_value=self.home))
        self.profile = self.enterContext(patch('hermes_constants.get_hermes_home', return_value=self.home))
        self.process = subprocess.run
        self.run_rpc = self.enterContext(patch.object(self.api.subprocess, 'run',
                return_value=subprocess.CompletedProcess([], 0, json.dumps(LIST).encode())))

    def test_scoped_list_by_stdin(self):
        response = self.client.post(RPC, json={'op': 'list'})
        self.assertEqual(response.json(), LIST)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.run_rpc.assert_called_once()
        (argv,), options = self.run_rpc.call_args
        self.assertEqual(argv, ['python3', '-I', str(HOST / 'entry.py'), 'rpc'])
        self.assertFalse(options.get('shell'))
        self.assertEqual(json.loads(options['input']), {'op': 'list'})
        self.assertEqual(options['env']['HERMES_HOME'], str(self.home))
        self.assertNotIn('OPENAI_API_KEY', options['env'])
        self.assertLessEqual(options['timeout'], 30)

    def test_host_admission_origin_and_profile(self):
        unauth = TestClient(with_hosted_admission(self.app, False))
        body = {'op': 'list'}
        self.assertEqual(unauth.post(RPC, json=body, headers={'X-Hermes-Profile':'default'}).status_code, 401)
        for params in ('?profile=other', '?profile=roundtable', '?profile=default&profile=default'):
            self.assertEqual(self.client.post(RPC + params, json=body).status_code, 403)
        self.profile.return_value = self.home / 'profiles' / 'other'
        self.assertEqual(self.client.post(RPC, json=body).status_code, 403)
        self.profile.return_value = self.home / 'profiles' / 'roundtable'
        for headers in [{'Origin':'https://invalid'}, {'Sec-Fetch-Site':'cross-site'},
                        {'Origin':'https://invalid','Sec-Fetch-Site':'same-site'}]:
            self.assertEqual(self.client.post(RPC, headers=headers, json=body).status_code, 403)
        with patch('os.geteuid', return_value=0):
            self.assertEqual(self.client.post(RPC, json=body).status_code, 403)
        self.run_rpc.assert_not_called()
        response = self.client.post(RPC + '?profile=roundtable', json=body,
                headers={'Origin':'https://example.org', 'Sec-Fetch-Site':'same-origin'})
        self.assertEqual(response.json(), LIST)
        self.assertEqual(self.run_rpc.call_args.kwargs['env']['HERMES_HOME'], str(self.profile.return_value))

    def test_in_process_guard(self):
        # The in-process door calls the very same guard as Hermes' hosted IPC adapter.
        def guard(request):
            if not getattr(request.state, 'native_http_principal', None):
                raise HTTPException(status_code=401)
        server = SimpleNamespace(_require_token=guard, _is_accepted_host=lambda *_: True)
        with patch.dict(sys.modules, {'hermes_cli.web_server': server}):
            client = TestClient(self.app)
            body = {'op': 'list'}
            self.assertEqual(client.post(RPC, json=body).status_code, 401)
            self.run_rpc.assert_not_called()
            async def native(scope, receive, send):
                scope['state']['native_http_principal'] = object()
                await self.app(scope, receive, send)
            self.assertEqual(TestClient(native).post(RPC, json=body).json(), LIST)

    def test_action_contract(self):
        self.run_rpc.return_value = subprocess.CompletedProcess([], 0,
                json.dumps({'ok': True, 'run': {'id': RID, 'code': CODE}}).encode())
        for body in [PLAN, {k:v for k,v in PLAN.items() if k != 'evidence'},
                     *[dict(op=op, id=RID) for op in ('show', 'export', 'stop')],
                     *[dict(op=op, id=RID, code=CODE, consent=True) for op in ('start', 'resume')]]:
            with self.subTest(op=body['op']):
                self.run_rpc.reset_mock()
                response = self.client.post(RPC, json=body)
                self.assertEqual(response.status_code, 200)
                self.run_rpc.assert_called_once()
                self.assertEqual(json.loads(self.run_rpc.call_args.kwargs['input']), body)
                self.assertEqual(self.run_rpc.call_args.args[0], ['python3', '-I', str(HOST / 'entry.py'), 'rpc'])
                self.assertIn('XDG_RUNTIME_DIR', self.run_rpc.call_args.kwargs['env'])
        for body in [None, [], {}, {'op':'finish', 'digest':'other'}, {'op':'list', 'scope':'other'},
                     {'op':'show', 'id':'../'}, {'op':'stop', 'id':RID.upper()},
                     {'op':'export', 'id':RID, 'path':'elsewhere'},
                     {'op':'resume', 'code':CODE, 'id':RID}, {'op':'start', 'id':RID, 'consent':True},
                     {'op':'resume', 'code':CODE, 'id':RID, 'consent':1},
                     {'op':'start', 'code':CODE, 'id':RID, 'consent':False},
                     dict(PLAN, mode='other'), dict(PLAN, rounds=6), dict(PLAN, rounds=True),
                     dict(PLAN, question=' '), dict(PLAN, evidence='a'*32001),
                     dict(PLAN, seats=['codex/a', 'codex/b']), dict(PLAN, seats=['agy/e', 'claude/../a']),
                     dict(PLAN, seats=['codex/test', 'shell/echo']), dict(PLAN, seats=[[], {}]),
                     dict(PLAN, command='not allowed')]:
            self.run_rpc.reset_mock()
            response = self.client.post(RPC, content=json.dumps(body), headers={'Content-Type':'application/json'})
            self.assertEqual(response.status_code, 400)
            self.run_rpc.assert_not_called()

    def test_reject_simple_and_ambiguous_bodies(self):
        self.assertEqual(self.client.get(RPC).status_code, 405)
        self.assertEqual(self.client.post(RPC, content='{"op":"list"}',
                         headers={'Content-Type':'text/plain'}).status_code, 415)
        headers = {'Content-Type':'application/json'}
        self.assertEqual(self.client.post(RPC, content=b' '*270000, headers=headers).status_code, 413)
        for malformed in (b'{', b'{"op":"start","op":"list"}', b'\xff'):
            self.assertEqual(self.client.post(RPC, content=malformed, headers=headers).status_code, 400)
        self.run_rpc.assert_not_called()

    def test_do_not_leak_or_retry_failed_commands(self):
        self.run_rpc.side_effect = [subprocess.TimeoutExpired(['python3'], 20, stderr=b'/private'),
                                    OSError('/private'),
                                    subprocess.CompletedProcess([], 1, b'{"ok":true}'),
                                    subprocess.CompletedProcess([], 0, b'{"ok":true}\n/private'),
                                    subprocess.CompletedProcess([], 0, b'{}'),
                                    subprocess.CompletedProcess([], 0, b'{"ok":true,"run":{"id":"other"}}')]
        for attempt in range(1, 7):
            reply = self.client.post(RPC, json=dict(op='start', id=RID, code=CODE, consent=True))
            self.assertFalse(reply.json()['ok'])
            self.assertNotIn('/private', reply.text)
            self.assertEqual(self.run_rpc.call_count, attempt)
        self.run_rpc.side_effect = None
        self.run_rpc.return_value = subprocess.CompletedProcess([], 2,
            b'{"ok":false,"error":"refused","stderr":"/private"}')
        reply = self.client.post(RPC, json={'op':'list'})
        self.assertEqual(reply.json(), {'ok':False, 'error':'refused'})

    def test_package(self):
        manifest = API.parent / 'manifest.json'
        self.assertTrue(manifest.is_file(), 'missing dashboard manifest')
        data = json.loads(manifest.read_text())
        self.assertEqual((data['name'], data['api']), ('roundtable', API.name))
        self.assertTrue(data['tab']['hidden'])
        self.assertIn('name: roundtable', (HOST / 'plugin.yaml').read_text())
        self.assertTrue((HOST / '__init__.py').is_file())

    def test_never_send_private_paths_to_renderer(self):
        self.run_rpc.return_value = subprocess.CompletedProcess([], 0,
            json.dumps({'ok':True, 'file':'/private/report.md', 'run':{'id':RID, 'scope':'private'},
                        'answers':[], 'report':'全文'}).encode())
        reply = self.client.post(RPC, json={'op':'show','id':RID})
        self.assertEqual(reply.json(), {'ok':True,'run':{'id':RID},'report':'全文','answers':[]})

    def test_packaged_controller_roundtrip_without_dispatch(self):
        # A disposable HOME, a private copy (including Python bytecode), no start/resume.
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Exercise the packaged entrypoint, not a test copy of controller code.
        stage = tmp / 'stage'
        self.process([sys.executable, '-IB', HOST/'install.py', '--stage', stage],
                     env=dict(os.environ, HOME=str(tmp)), capture_output=True, check=True)
        package = stage/'plugins/roundtable'
        self.enterContext(patch.object(self.api, 'PACKAGE', package))
        self.enterContext(patch.dict(os.environ, HOME=str(tmp)))
        self.run_rpc.side_effect = self.process
        planned = self.client.post(RPC, json=PLAN).json()
        self.assertTrue(planned['ok'], planned)
        run = planned['run']
        self.assertEqual(run['question'], PLAN['question'])
        self.assertEqual(run['status'], 'planned')
        self.assertEqual(run['calls'], 0)
        self.assertRegex(run['code'], '^[a-f0-9]{16}$')
        self.assertEqual(self.client.post(RPC, json={'op':'list'}).json()['runs'][0]['id'], run['id'])
        self.assertEqual(self.client.post(RPC, json={'op':'show','id':run['id']}).json(), planned)
        stopped = self.client.post(RPC, json={'op':'stop','id':run['id']}).json()['run']
        self.assertEqual((stopped['status'], stopped['calls']), ('stopped', 0))


if __name__ == '__main__':
    unittest.main()