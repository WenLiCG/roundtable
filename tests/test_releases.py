"""Offline acceptance: only run a small local checkout in a disposable HOME."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

MANAGER = Path(__file__).resolve().parents[1] / 'manage.py'
SKILL = 'skills/roundtable/'
RUNTIME = '''import json, sys
assert sys.argv[1:] == ['self-test']
assert sys.flags.isolated and sys.dont_write_bytecode
print(json.dumps({'ok': True, 'protocol': 1, 'detail': 'ready'}))
'''


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.root = self.home / 'isolated root'
        self.src = self.home / 'trusted checkout'
        self.payload = {
            'core/__init__.py': '', 'core/controller.py': '', 'core/runtime.py': RUNTIME,
            'core/engines.py': '', 'core/protocol.py': '', 'core/evidence.py': '',
            'core/VERSION': '1.0.0\n', 'core/PROTOCOL': '1\n',
            'providers/__init__.py': '', 'providers/subscriptions.py': '',
            'plus/settings.json': '{}',
            SKILL + 'scripts/roundtable.py': '',
            SKILL + 'engines/plus/scripts/rt.py': '',
            SKILL + 'engines/lite/scripts/rtl.py': '',
            SKILL + 'engines/pro/scripts/mad/check.py': '',
            SKILL + 'engines/plus/templates/r1.md': '议题',
            SKILL + 'engines/plus/templates/test_topic.md': '保留模板',
            SKILL + 'engines/lite/templates/revise.md': '修订',
            **{SKILL + 'engines/' + e + '/VERSION': '1' for e in ('plus', 'lite', 'pro')},
        }
        for name, value in self.payload.items():
            self.put(name, value)

    def put(self, name, value):
        path = self.src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding='utf-8')
        return path

    def manager(self):
        self.assertTrue(MANAGER.is_file(), 'missing offline manager')
        path = shutil.copyfile(MANAGER, self.src / 'manage.py')
        spec = importlib.util.spec_from_file_location('offline_manager', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def cli(self, *args, ok=True):
        p = subprocess.run([sys.executable, '-IB', self.src / 'manage.py', *args],
                           cwd=self.home, text=True, capture_output=True, timeout=15,
                           env={'HOME': str(self.home), 'PATH': os.defpath, 'TMPDIR': str(self.home)})
        self.assertEqual(p.returncode == 0, ok, (p.stdout, p.stderr))
        self.assertEqual(len(p.stdout.splitlines()), 1, p.stderr)
        result = json.loads(p.stdout)
        self.assertIs(result['ok'], ok)
        if not ok:
            self.assertTrue(result['error'])
        return result

    def test_json_cli_and_default_home(self):
        m = self.manager()
        root = self.home / '.local/share/roundtable'
        a = self.cli('update')['current']
        self.assertEqual(m.active(root), a)
        status = self.cli('status')
        self.assertEqual(status['version'], '1.0.0')
        self.assertIsNone(status['previous'])
        self.assertEqual(status['protocol'], 1)
        self.cli('rollback', ok=False)
        self.put('core/controller.py', 'x = 1')
        b = self.cli('update')['current']
        self.assertNotEqual(a, b)
        self.assertEqual(self.cli('status')['previous'], a)
        self.assertEqual(self.cli('rollback')['current'], a)
        self.assertEqual(self.cli('status')['previous'], b)
        self.assertEqual(self.cli('--root', self.root, 'update')['current'], b)
        self.assertEqual(self.cli('status', '--root', self.root)['current'], b)
        self.assertEqual(m.active(root), a)
        self.put('core/PROTOCOL', '7')
        self.cli('update', ok=False)
        self.cli('unknown', ok=False)
        self.cli('status', '--root', ok=False)
        self.assertEqual(self.cli('status')['current'], a)

    def test_read_only_reader_and_status_do_not_execute_or_require_checkout(self):
        m = self.manager()
        self.cli('status', '--root', self.root, ok=False)
        self.assertFalse(self.root.exists())
        marker = self.home / 'executed'
        self.put('core/runtime.py', f'from pathlib import Path\nPath({str(marker)!r}).touch()\n' + RUNTIME)
        sha = m.update(self.root)
        marker.unlink()
        shutil.rmtree(self.src / 'core')
        before = {p: p.lstat().st_mtime_ns for p in self.root.rglob('*')}
        self.root.chmod(0o500)
        try:
            self.assertEqual(m.verify(self.root, m.active(self.root)).name, sha)
            self.assertEqual(self.cli('status', '--root', self.root)['current'], sha)
        finally:
            self.root.chmod(0o700)
        self.assertEqual(before, {p: p.lstat().st_mtime_ns for p in self.root.rglob('*')})
        self.assertFalse(marker.exists())
        (self.root / 'releases' / sha / 'extra').touch()
        self.cli('status', '--root', self.root, ok=False)

    def test_install_exact_content_and_reuse_by_hash(self):
        m = self.manager()
        for name in ('core/unexpected.py', 'core/__pycache__/runtime.pyc', 'hosts/entry.py',
                     SKILL + 'scripts/test_foo.py', SKILL + 'scripts/sub/tool.py',
                     SKILL + 'engines/pro/scripts/debate.py', SKILL + 'engines/lite/LICENSE'):
            self.put(name, 'excluded')
        sha = m.update(self.root)
        self.assertRegex(sha, r'^[a-f0-9]{64}$')
        parts = [part.encode('utf-8') for pair in sorted(self.payload.items()) for part in pair]
        stream = b''.join(len(part).to_bytes(8, 'big') + part for part in parts)
        self.assertEqual(sha, hashlib.sha256(stream).hexdigest())
        self.assertEqual(os.readlink(self.root / 'current'), 'releases/' + sha)
        self.assertEqual(m.active(self.root), sha)
        release = m.verify(self.root, sha)
        self.assertEqual(release, self.root / 'releases' / sha)
        self.assertEqual({p.relative_to(release).as_posix(): p.read_text(encoding='utf-8')
                          for p in release.rglob('*') if p.is_file()}, self.payload)
        inode = release.stat().st_ino
        self.put('core/unexpected.py', 'still excluded')
        self.assertEqual(m.update(self.root), sha)
        self.assertEqual(release.stat().st_ino, inode)
        self.assertEqual(m.update(self.home / 'second'), sha)

    def test_rollback_rechecks_previous_and_same_update_does_not_erase_it(self):
        m = self.manager()
        marker = self.home / 'disable'
        self.put('core/runtime.py', f'from pathlib import Path\nassert not Path({str(marker)!r}).exists()\n'
                 + RUNTIME)
        a = m.update(self.root)
        with self.assertRaises(ValueError):
            m.rollback(self.root)
        self.put('core/runtime.py', RUNTIME)
        b = m.update(self.root)
        self.assertNotEqual(a, b)
        self.assertEqual(m.update(self.root), b)
        marker.touch()
        with self.assertRaises(ValueError):
            m.rollback(self.root)
        self.assertEqual(m.active(self.root), b)
        marker.unlink()
        self.assertEqual(m.rollback(self.root), a)
        self.assertEqual(m.active(self.root), a)
        self.assertEqual(m.rollback(self.root), b)
        self.put('core/VERSION', '1.2.0\n')
        c = m.update(self.root)
        self.assertEqual(len({a, b, c}), 3)
        self.assertEqual(m.rollback(self.root), b)
        self.assertEqual(m.active(self.root), b)
        self.assertEqual({p.name for p in (self.root / 'releases').iterdir()}, {a, b, c})
        (m.verify(self.root, c) / 'core/PROTOCOL').write_bytes(b'2')
        with self.assertRaises(ValueError):
            m.rollback(self.root)
        self.assertEqual(m.active(self.root), b)

    def test_history_and_atomic_switch_fail_closed(self):
        m = self.manager()
        a = m.update(self.root)
        self.put('core/controller.py', 'v = 2')
        b = m.update(self.root)
        history = self.root / 'history.json'
        self.assertTrue(history.is_file())
        saved_history = history.read_bytes()
        history.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            m.update(self.root)
        self.assertEqual(history.read_bytes(), b'{}')
        history.unlink()
        external = self.home / 'outside'
        external.write_bytes(saved_history)
        history.symlink_to(external)
        with self.assertRaises((ValueError, OSError)):
            m.rollback(self.root)
        self.assertTrue(history.is_symlink())
        history.unlink()
        history.write_bytes(saved_history)
        self.put('core/controller.py', 'v = 3')
        replace = os.replace

        def interrupt(src, dst):
            if Path(dst) == self.root / 'current':
                self.assertTrue(Path(src).is_symlink())
                self.assertEqual(m.active(self.root), b)
                raise OSError('interrupted before commit')
            replace(src, dst)

        with patch.object(os, 'replace', interrupt), self.assertRaisesRegex(OSError, 'interrupted'):
            m.update(self.root)
        self.assertEqual(m.active(self.root), b)
        self.assertEqual(m.rollback(self.root), a)

    def test_overlapping_mutation_is_refused_without_writes(self):
        m = self.manager()
        a = m.update(self.root)
        self.put('core/controller.py', 'v = 2')
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, '锁'):
                m.update(self.root)
            for command in ('update', 'rollback', 'status'):
                result = self.cli(command, '--root', self.root, ok=False)
                self.assertIn('锁', result['error'])
            self.assertEqual(m.active(self.root), a)
            self.assertEqual([p.name for p in (self.root / 'releases').iterdir()], [a])
        finally:
            os.close(fd)
        self.assertNotEqual(m.update(self.root), a)

    def test_self_test_home_cannot_collide_with_pending_metadata(self):
        m = self.manager()
        unrelated = self.home / 'other file'
        unrelated.write_bytes(b'unchanged')
        self.put('core/runtime.py', f'''from pathlib import Path
(Path.home() / 'history.json').symlink_to({str(unrelated)!r})
''' + RUNTIME)
        sha = m.update(self.root)
        self.assertEqual(unrelated.read_bytes(), b'unchanged')
        self.assertEqual(m.status(self.root)['current'], sha)

    def test_change_during_self_test_is_not_overwritten(self):
        m = self.manager()
        self.put('core/runtime.py', f'''from pathlib import Path
Path({str(self.root / 'current')!r}).write_bytes(b'not a link')
''' + RUNTIME)
        with self.assertRaises((ValueError, OSError)):
            m.update(self.root)
        self.assertEqual((self.root / 'current').read_bytes(), b'not a link')
        self.assertFalse((self.root / 'history.json').exists())

    def test_input_links_are_not_part_of_a_checkout(self):
        m = self.manager()
        for name in ('core/runtime.py', 'core', 'providers', 'plus/settings.json',
                     'skills', SKILL + 'engines/plus', SKILL + 'engines/lite/scripts',
                     SKILL + 'scripts/roundtable.py', SKILL + 'engines/pro/VERSION'):
            with self.subTest(name=name):
                src = self.src / name
                saved = src.rename(self.home / 'original')
                src.symlink_to(saved)
                try:
                    with self.assertRaises((ValueError, OSError)):
                        m.update(self.root)
                finally:
                    src.unlink()
                    saved.rename(src)
        special = self.src / SKILL / 'scripts/injected.py'
        special.hardlink_to(self.src / 'core/engines.py')
        with self.assertRaises((ValueError, OSError)):
            m.update(self.root)
        special.unlink()
        self.put(SKILL + 'scripts/bad\nname.py', '')
        with self.assertRaises(ValueError):
            m.update(self.root)
        self.assertFalse(os.path.lexists(self.root / 'current'))

    def test_verify_rejects_injected_files_directories_and_links(self):
        m = self.manager()
        sha = m.update(self.root)
        release = m.verify(self.root, sha)
        for name in ('core/runtime.pyc', 'core/extra.py', 'unwanted', 'core/__pycache__',
                     SKILL + 'scripts/test_disallowed.py'):
            with self.subTest(name=name):
                injected = release / name
                if name.endswith('__pycache__'):
                    injected.mkdir()
                else:
                    injected.write_bytes(b'not allowed')
                try:
                    for check in (lambda: m.verify(self.root, sha), lambda: m.active(self.root),
                                  lambda: m.update(self.root)):
                        with self.assertRaises(ValueError):
                            check()
                    self.assertTrue(injected.exists())
                finally:
                    injected.rmdir() if injected.is_dir() else injected.unlink()
        for rel in (release, release / 'core', release / 'core/runtime.py'):
            with self.subTest(link=rel):
                saved = rel.rename(self.home / 'original')
                rel.symlink_to(saved)
                try:
                    with self.assertRaises((ValueError, OSError)):
                        m.verify(self.root, sha)
                    with self.assertRaises((ValueError, OSError)):
                        m.update(self.root)
                finally:
                    rel.unlink()
                    saved.rename(rel)
        (release / 'core/runtime.py').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            m.active(self.root)
        with self.assertRaises(ValueError):
            m.update(self.root)
        self.assertEqual((release / 'core/runtime.py').read_bytes(), b'changed')

    def test_root_components_current_and_release_identifiers_are_strict(self):
        m = self.manager()
        other = self.home / 'other'
        other.mkdir()
        link = self.home / 'link'
        link.symlink_to(other)
        for path in (link, link / 'nested', self.home / 'other/../bad'):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                m.update(path)
        self.root.mkdir(exist_ok=True)
        versions = self.root / 'releases'
        versions.symlink_to(other)
        with self.assertRaises((ValueError, OSError)):
            m.update(self.root)
        versions.unlink()
        self.assertEqual(list(other.iterdir()), [])
        sha = m.update(self.root)
        for bad in (None, '', '..', '../' + sha, sha + '/', sha.upper(), sha + '\n'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                m.verify(self.root, bad)
        pointer = self.root / 'current'
        pointer.unlink()
        pointer.write_bytes(b'keep')
        with self.assertRaises((ValueError, OSError)):
            m.update(self.root)
        self.assertEqual(pointer.read_bytes(), b'keep')
        for name in (str(versions / sha), 'releases/' + '0' * 64, 'releases/../releases/' + sha):
            pointer.unlink()
            pointer.symlink_to(name)
            with self.subTest(target=name):
                with self.assertRaises((ValueError, OSError)):
                    m.active(self.root)
                with self.assertRaises((ValueError, OSError)):
                    m.update(self.root)
                self.assertEqual(os.readlink(pointer), name)

    def test_metadata_required_and_protocol_checked_before_execution(self):
        m = self.manager()
        marker = self.home / 'ran'
        self.put('core/runtime.py', f'from pathlib import Path\nPath({str(marker)!r}).touch()\n' + RUNTIME)
        for name, data in [('core/PROTOCOL', '2'), ('core/PROTOCOL', '1\n1\n'),
                           ('core/VERSION', ''), ('core/VERSION', '1.0.0\n2.0.0')]:
            with self.subTest(name=name, data=data):
                self.put(name, data)
                with self.assertRaises(ValueError):
                    m.update(self.root)
                self.put(name, self.payload[name])
        for name in ('core/controller.py', 'providers/subscriptions.py', 'plus/settings.json',
                     'core/PROTOCOL', 'core/VERSION'):
            with self.subTest(missing=name):
                (self.src / name).unlink()
                with self.assertRaises((ValueError, OSError)):
                    m.update(self.root)
                self.put(name, self.payload[name])
        self.assertFalse(marker.exists())
        self.assertFalse(os.path.lexists(self.root / 'current'))

    def test_self_test_must_run_in_target_before_publish(self):
        m = self.manager()
        marker = self.home / 'ran'
        self.put('core/runtime.py', f'''from pathlib import Path
import os
base = Path(__file__).resolve().parents[1]
assert Path({str(self.root)!r}) in base.parents
assert not (base / 'manage.py').exists()
assert (base / 'core/PROTOCOL').read_text() == '1\\n'
assert 'PRIVATE_TEST_VALUE' not in os.environ
Path({str(marker)!r}).touch()
''' + RUNTIME)
        with patch.dict(os.environ, PRIVATE_TEST_VALUE='hidden'):
            sha = m.update(self.root)
        self.assertTrue(marker.exists())
        for body in ('raise SystemExit(1)', 'print("{}")', 'print("not JSON")',
                     'print(\'{"ok":true,"protocol":1}\'); raise SystemExit(7)',
                     'print(\'{"ok":false,"protocol":1}\')', 'print(\'{"ok":1,"protocol":1}\')',
                     'print(\'{"ok":true,"protocol":2}\')', 'print(\'{"ok":true,"protocol":true}\')',
                     'print(\'{"ok":true,"protocol":1.0}\')',
                     'print(\'{"ok":false,"ok":true,"protocol":1}\')',
                     'print(\'{"ok":true,"protocol":1,"other":NaN}\')',
                     RUNTIME + 'from pathlib import Path\nPath(__file__).write_text("")'):
            with self.subTest(body=body):
                self.put('core/runtime.py', body)
                with self.assertRaises(ValueError):
                    m.update(self.root)
                self.assertEqual(m.active(self.root), sha)
                self.assertEqual(list((self.root / 'releases').iterdir()), [m.verify(self.root, sha)])


if __name__ == '__main__':
    unittest.main()
