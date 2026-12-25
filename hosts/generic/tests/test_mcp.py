"""Exercise real stdio and subprocess boundaries with an isolated recording CLI."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / 'mcp_server.py'
CLIENT = 'agent_x-1'


def rpc(i, method, **params):
    obj = dict(jsonrpc='2.0', method=method, params=params)
    if i is not None:
        obj['id'] = i
    return obj


INIT = rpc(0, 'initialize', protocolVersion='2025-11-25', capabilities={},
           clientInfo={'name': 'offline', 'version': '1'})
READY = rpc(None, 'notifications/initialized')


RID = '0123456789abcdef' * 2
RECORDER = """
import json, sys
from pathlib import Path
with (Path.home()/'calls').open('a') as log:
    print(json.dumps([sys.orig_argv, sys.stdin.read()]), file=log)
run = dict(id='0123456789abcdef'*2, status='planned', code='hidden', scope='hidden')
if sys.argv[3] == 'list':
    print(json.dumps(dict(ok=True, runs=[run])))
else:
    print(json.dumps(dict(ok=True, run=run, summary='summary', report='report', file='/hidden')))
"""


def call(i, name, **args):
    return rpc(i, 'tools/call', name='roundtable_' + name, arguments=args)


class MCPTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SERVER.is_file(), 'missing MCP server')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.server = shutil.copy(SERVER, self.root)
        self.entry = self.root / 'entry.py'

    def launch(self, data, *args):
        return subprocess.run([sys.executable, '-IB', self.server, *args], cwd=self.root,
                              env={'HOME': str(self.root), 'LC_ALL': 'C.UTF-8'}, input=data,
                              capture_output=True, timeout=8)

    def exchange(self, *messages):
        data = b''.join((m if isinstance(m, bytes) else json.dumps(m).encode()) + b'\n'
                        for m in messages)
        p = self.launch(data, '--client', CLIENT)
        self.assertEqual((p.returncode, p.stderr), (0, b''))
        replies = [json.loads(line) for line in p.stdout.splitlines()]
        for r in replies:
            self.assertEqual(r['jsonrpc'], '2.0')
            self.assertNotEqual('error' in r, 'result' in r)
        return replies

    def test_lifecycle(self):
        early = rpc(1, 'tools/list')
        replies = self.exchange(READY, early, INIT, rpc(2, 'tools/list'), READY,
                                rpc(None, 'notifications/cancelled'), rpc('p', 'ping'),
                                rpc(3, 'start'), dict(INIT, id=4))
        self.assertEqual([r['id'] for r in replies], [1, 0, 2, 'p', 3, 4])
        for i in (0, 2, 5):
            self.assertIn('error', replies[i])
        result = replies[1]['result']
        self.assertEqual(result['protocolVersion'], '2025-06-18')
        self.assertEqual(set(result['capabilities']), {'tools'})
        self.assertTrue(result['serverInfo']['name'])
        self.assertEqual(replies[3]['result'], {})
        self.assertEqual(replies[4]['error']['code'], -32601)

    def test_namespace_required(self):
        for args in [[], ['--cl', 'test'], ['--client', 'A'], ['--client', '../x'],
                     ['--client', 'a' * 49], ['--client', 'x', '--client', 'y']]:
            p = self.launch(b'', *args)
            self.assertNotEqual(p.returncode, 0, args)
            self.assertFalse(p.stdout)

    def test_discovery(self):
        init, reply = self.exchange(dict(INIT, params=dict(INIT['params'], protocolVersion='2025-06-18')),
                                    READY, rpc(1, 'tools/list', _meta={'progressToken': 2}))
        self.assertEqual(init['result']['protocolVersion'], '2025-06-18')
        self.assertIn('result', reply)
        schema = {tool['name']: tool['inputSchema'] for tool in reply['result']['tools']}
        self.assertEqual(set(schema), {'roundtable_plan', 'roundtable_list', 'roundtable_show',
                                       'roundtable_report'})
        for name, s in schema.items():
            self.assertEqual(s['type'], 'object')
            self.assertFalse(s['additionalProperties'])
            if name == 'roundtable_plan':
                self.assertEqual(set(s['properties']), {'question', 'mode', 'rounds', 'seats', 'evidence'})
                self.assertEqual(s['required'], ['question'])
            else:
                self.assertEqual(set(s['properties']), set() if name == 'roundtable_list' else {'id'})

    def test_fixed_cli_and_filtered_results(self):
        self.entry.write_text(RECORDER)
        args = dict(question='比较？\n--client evil start', mode='plus', rounds=2,
                    seats=['claude/claude-test', 'agy/gemini-test'], evidence='a\nb')
        replies = self.exchange(INIT, READY, call(1, 'plan', **args),
                                rpc(2, 'tools/call', name='roundtable_list', _meta={'client': 'other'}),
                                call(3, 'show', id=RID), call(4, 'report', id=RID),
                                call(5, 'plan', question='plain'))[1:]
        self.assertEqual([r['id'] for r in replies], [1, 2, 3, 4, 5])
        for reply in replies:
            self.assertIn('result', reply)
            self.assertFalse(reply['result']['isError'])
            self.assertNotIn('hidden', str(reply))
        results = [json.loads(r['result']['content'][0]['text']) for r in replies]
        self.assertEqual(results[0]['run']['id'], RID)
        self.assertEqual(results[1]['runs'][0]['id'], RID)
        self.assertNotIn('report', results[2])
        self.assertEqual(results[3]['report'], 'report')
        calls = [json.loads(line) for line in (self.root/'calls').read_text().splitlines()]
        prefix = [sys.executable, '-IB', str(self.entry), '--client', CLIENT]
        self.assertEqual([a for a, _ in calls], [prefix + tail for tail in (
            ['plan', '--json'], ['list'], ['show', RID], ['report', RID], ['plan', '--json'])])
        self.assertEqual([json.loads(b) if b else None for _, b in calls],
                         [args, None, None, None, {'question': 'plain'}])

    def test_invalid_requests_never_spawn(self):
        self.entry.write_text(RECORDER)
        invalid = [call(i, op) for i, op in enumerate(
            ('start', 'stop', 'resume', 'approve', 'rpc', 'finish', 'export', '../list'), 1)]
        invalid += [rpc(10, 'tools/call', name=[]), rpc(11, 'tools/call', name='roundtable_plan',
                    arguments={'question': 'q'}, client='bad'), call(12, 'list', client='other'),
                    call(13, 'show', id=RID, code='yes'), call(14, 'report'),
                    call(15, 'show', id=RID.upper()), call(16, 'show', id='../x'),
                    call(17, 'report', id=RID+'\n'), call(18, 'plan')]
        bad = [dict(question=x) for x in [None, ' ', 'a\x00', 'a'*12001]]
        bad += [dict(rounds=x) for x in (0, True, 6, '2', 1.0)]
        bad += [dict(seats=x) for x in ['a', [1, 2], ['a/m', 'a/m'], ['a/m', 'a/n'],
                                       ['a/x', '--client'], ['a/m']]]
        bad += [dict(mode='start'), dict(evidence=[]), dict(evidence='x'*32001),
                dict(op='start'), dict(client='other'), dict(consent=True), dict(retries=1)]
        invalid += [call(i, 'plan', **dict({'question': 'q'}, **extra))
                    for i, extra in enumerate(bad, 20)]
        replies = self.exchange(call(55, 'list'), INIT, READY, call(None, 'plan', question='q'), *invalid)
        self.assertFalse((self.root/'calls').exists())
        self.assertEqual([r['error']['code'] for r in replies[2:]], [-32602]*len(invalid))

    def test_bad_frames_are_isolated(self):
        self.entry.write_text(RECORDER)
        injected = json.dumps(call(4, 'list')).encode()
        bad = [b'\xff', b'{', b'['*2000+b']'*2000, b'NaN', b'1e999',
               b'{"id":1,"id":2}', b'"\\ud800"', b' '*(1024*1024+1)+injected]
        invalid = [[], None, dict(rpc(1, 'ping'), id=None), rpc(False, 'ping'), rpc(1.5, 'ping'),
                   {'jsonrpc': '1.0', 'id': 2, 'method': 'tools/call'}, rpc('x'*4000, 'ping')]
        replies = self.exchange(INIT, READY, *bad, *invalid, rpc(9, 'ping'))
        self.assertFalse((self.root/'calls').exists())
        self.assertEqual([r['error']['code'] for r in replies[1:-1]],
                         [-32700]*len(bad) + [-32600]*len(invalid))
        self.assertEqual(replies[-1]['result'], {})

    def test_depth_limit_does_not_count_quoted_brackets(self):
        self.entry.write_text(RECORDER)
        question = ('["\\[{') * 80
        replies = self.exchange(INIT, READY, b'['*65+b']'*65, call(1,'plan',question=question))
        self.assertEqual(replies[1]['error']['code'], -32700)
        self.assertFalse(replies[2]['result']['isError'])

    def test_bad_params_do_not_change_state(self):
        replies = self.exchange(rpc(1, 'initialize'), READY, rpc(2, 'tools/list'), INIT,
                                dict(READY, params={'client': 'x'}), rpc(3, 'tools/list'), READY,
                                rpc(4, 'ping', bad=True), rpc(5, 'tools/list', cursor='invalid'),
                                rpc(6, 'tools/call', _meta=[], name='roundtable_list'),
                                dict(rpc(7, 'tools/list'), params=[]))
        self.assertEqual([r.get('error', {}).get('code') for r in replies],
                         [-32602, -32002, None, -32002, -32602, -32602, -32602, -32602])

    def check_cli_failure(self, script):
        self.entry.write_text(script)
        _, reply, ping = self.exchange(INIT, READY, call(1, 'report', id=RID), rpc(2, 'ping'))
        self.assertTrue(reply['result']['isError'])
        self.assertEqual(ping['result'], {})
        self.assertLess(len(str(reply)), 1024)
        self.assertNotIn('hidden', str(reply))

    def test_cli_failure_is_a_sanitized_tool_error(self):
        good = dict(ok=True, run=dict(id=RID), report='hidden')
        for data in [[], {'ok': False, 'error': 'hidden'}, dict(good, ok=1), dict(good, run={}),
                     dict(good, run={'id': 'f'*32}), dict(good, report=['hidden'])]:
            with self.subTest(data=data):
                self.check_cli_failure('print(%r)' % json.dumps(data))
        for script in ["raise RuntimeError('hidden')", "print('hidden')",
                       'print(%r); exit(2)' % json.dumps(good),
                       "import sys; sys.stdout.buffer.write(b'\\xff')"]:
            with self.subTest(script=script):
                self.check_cli_failure(script)

    def test_output_bounds(self):
        # Oversize JSON, then an in-limit JSON string too large once wrapped in MCP.
        for text in ["'x'*1100000", "'\"'*300000"]:
            with self.subTest(text=text):
                self.check_cli_failure('import json; print(json.dumps(dict(ok=True, '
                                       f'run=dict(id={RID!r}), report={text})))')

    def test_timeout(self):
        self.check_cli_failure('import time; time.sleep(20)')

    def test_session_call_limit(self):
        self.entry.write_text(RECORDER)
        replies = self.exchange(INIT, READY, *(call(i, 'list') for i in range(1, 32)), rpc(32, 'ping'))
        self.assertTrue(replies[-2]['result']['isError'])
        self.assertEqual(len((self.root/'calls').read_text().splitlines()), 30)
        self.assertEqual(replies[-1]['result'], {})

    def test_cli_stdin_byte_limit(self):
        self.entry.write_text(RECORDER)
        msg = call(1, 'plan', question='\u0001'*12000, evidence='\u0001'*32000)
        _, reply = self.exchange(INIT, READY, msg)
        self.assertFalse((self.root/'calls').exists())
        self.assertEqual(reply['error']['code'], -32602)


if __name__ == '__main__':
    unittest.main()
