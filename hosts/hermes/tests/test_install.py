"""Packaging uses an empty, disposable home; no Hermes profile mutation in tests."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HOST = Path(__file__).resolve().parents[1]
with patch.object(sys, 'path', [str(HOST), *sys.path]):
    import install


class InstallTest(unittest.TestCase):
    def test_new_profile_both_backends_without_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            home=Path(tmp)/'.hermes'
            home.mkdir()
            (home/'config.yaml').write_text('existing: true')
            rt=home/'profiles/roundtable'
            def cli(*args):
                if 'create' in args:
                    (rt/'workspace').mkdir(parents=True)  # `hermes profile create` makes this directory
                return 'model'
            with patch.object(install,'hermes',side_effect=cli) as invoke:
                install.install(home,True,False)
                for name,base in [('default',home),('roundtable',rt)]:
                    self.assertTrue((base/'plugins/roundtable/dashboard/plugin_api.py').is_file())
                    skill = (base/'skills/roundtable/SKILL.md').read_text()
                    self.assertIn(str(base/'plugins/roundtable/entry.py'), skill)
                    if base == rt:
                        self.assertNotIn(str(home/'plugins/roundtable/entry.py'), skill)
                    invoke.assert_any_call('-p',name,'plugins','enable','roundtable','--no-allow-tool-override')
                self.assertTrue((Path(tmp)/'.local/share/roundtable/current').is_symlink())
                for base in (rt, home):
                    self.assertFalse((base/'plugins/roundtable/engine').exists())
                    self.assertFalse((base/'plugins/roundtable/library').exists())
                    self.assertFalse(list((base/'plugins/roundtable').rglob('controller.py')))
                self.assertEqual(next((home/'backups').glob('*/config.yaml')).read_text(),'existing: true')
                with self.assertRaises(ValueError):
                    install.install(home,True,False)

    def test_failed_stage_cannot_use_owner_home(self):
        self.addCleanup(os.umask, os.umask(0o077))
        for target, fault in ((install, 'render_skill'), (install.manage, 'update')):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
                # A working owner library makes an accidental fallback observable.
                install.manage.update(Path(tmp) / '.local/share/roundtable')
                out = Path(tmp) / 'stage'
                plugin = out / 'plugins/roundtable'
                with patch.object(sys, 'argv', ['install.py', '--stage', str(out)]), \
                        patch.object(target, fault, side_effect=OSError('injected')):
                    with self.assertRaisesRegex(OSError, 'injected'):
                        install.main()
                result = subprocess.run([sys.executable, '-IB', plugin / 'entry.py', 'plan', '--mode', 'lite'],
                                        cwd=tmp, input='隔离测试', text=True, capture_output=True)
                self.assertFalse((Path(tmp) / '.local/state/roundtable').exists())
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertFalse(json.loads(result.stdout)['ok'])
                self.assertTrue((plugin / 'stage-only').is_file())

    def test_isolated_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'test home'
            def spawn(*args, data=''):
                return subprocess.run([sys.executable, '-IB', *args], cwd=tmp, input=data,
                                      env=dict(os.environ, HOME=tmp), capture_output=True, text=True)
            setup = [HOST / 'install.py', '--stage', out]
            result = spawn(*setup)
            self.assertEqual(result.returncode, 0, result.stderr)
            plugin = out / 'plugins/roundtable'
            self.assertTrue((out / 'desktop-plugins/roundtable/plugin.js').is_file())
            self.assertTrue((plugin / 'dashboard/plugin_api.py').is_file())
            self.assertFalse(list(plugin.rglob('SKILL.md')))
            self.assertFalse(list(plugin.rglob('__pycache__')))
            self.assertIn(str(plugin), (out / 'skills/roundtable/SKILL.md').read_text())
            self.assertFalse((out / 'config.yaml').exists())
            for mode in ('lite','plus','pro'):
                q = '题目 $(false) `false` "不会执行"'
                p = spawn(plugin / 'entry.py','plan','--mode',mode,data=q)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(json.loads(p.stdout)['run']['question'], q)
            self.assertFalse((Path(tmp)/'.local/state/roundtable').exists())
            runs = json.loads(spawn(plugin/'entry.py','list').stdout)['runs']
            self.assertEqual(len(runs), 3)
            for op in ('start','resume'):
                blocked = spawn(plugin/'entry.py',op,'0'*32,'0'*16)
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn('检查包',json.loads(blocked.stdout)['error'])
                blocked = spawn(plugin/'entry.py','rpc',data=json.dumps({'op':op}))
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn('检查包',json.loads(blocked.stdout)['error'])
            code = (plugin / 'entry.py').read_bytes()
            self.assertNotEqual(spawn(*setup).returncode, 0)
            self.assertEqual((plugin / 'entry.py').read_bytes(), code)


if __name__ == '__main__':
    unittest.main()