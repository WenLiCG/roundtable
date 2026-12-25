"""Roundtable 共享核心：从受信本地检出离线发布。"""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


_SKILL = Path('skills/roundtable')
_ENGINES = _SKILL / 'engines'
_REQUIRED = {
    Path('core') / name for name in (
        '__init__.py', 'controller.py', 'engines.py', 'evidence.py',
        'protocol.py', 'runtime.py', 'VERSION', 'PROTOCOL',
    )
} | {Path('providers/__init__.py'), Path('providers/subscriptions.py'), Path('plus/settings.json')}
_EXTENSIONS = {
    _SKILL / 'scripts': '.py',
    _ENGINES / 'plus/scripts': '.py',
    _ENGINES / 'lite/scripts': '.py',
    _ENGINES / 'pro/scripts/mad': '.py',
    _ENGINES / 'plus/templates': '.md',
    _ENGINES / 'lite/templates': '.md',
}
_DIRECTORIES = set(_EXTENSIONS) | {parent for p in (*_REQUIRED, *_EXTENSIONS) for parent in p.parents}


def _directory(path, *, create=False):
    """先检查每一级而不是 resolve 后再检查；新目录只对本人可用。"""
    if not path.name or '..' in path.parts or not str(path).isprintable() or path.anchor == '//':
        raise ValueError(f'异常路径: {path!r}')
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        try:
            attrs = part.lstat()
        except FileNotFoundError:
            if not create:
                raise
            try:
                part.mkdir(mode=0o700)
            except FileExistsError:
                pass
            attrs = part.lstat()
        if not stat.S_ISDIR(attrs.st_mode):
            raise ValueError(f'不是普通目录: {part}')
    return path


def _present(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


@contextmanager
def _locked(root, *, create=False, shared=False):
    root = _directory(root, create=create)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('版本管理锁已占用，请稍后重试') from exc
        yield root
    finally:
        os.close(fd)


def _read(path):
    attrs = path.lstat()
    if not stat.S_ISREG(attrs.st_mode) or attrs.st_nlink != 1:
        raise ValueError(f'不允许链接或特殊文件: {path}')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        if not os.path.samestat(attrs, os.fstat(stream.fileno())):
            raise ValueError(f'读取时文件已更换: {path}')
        return stream.read()


def _payload(base, *, strict=True):
    """检出忽略白名单外内容；发布树必须精确匹配，不允许任何多余项。"""
    files = {}

    def visit(folder):
        count = len(files)
        for entry in (base / folder).iterdir():
            rel = folder / entry.name
            engine = folder == _ENGINES and not stat.S_ISREG(entry.lstat().st_mode)
            wildcard = (folder in _EXTENSIONS and entry.name.endswith(_EXTENSIONS[folder])
                        and not (entry.name.startswith('test_') and entry.name.endswith('.py')))
            if (engine or wildcard) and (not re.fullmatch(r'[\w][\w.-]*', entry.name)
                                         or '..' in entry.name or entry.name == '__pycache__'):
                raise ValueError(f'异常文件名: {rel!r}')
            if rel in _DIRECTORIES or engine:
                if not stat.S_ISDIR(entry.lstat().st_mode):
                    raise ValueError(f'不是普通目录: {rel}')
                visit(rel)
            elif rel in _REQUIRED or wildcard or (folder.parent == _ENGINES and entry.name == 'VERSION'):
                files[rel] = _read(entry)
            elif strict:
                raise ValueError(f'版本中存在额外条目: {rel}')
        if strict and len(files) == count:
            raise ValueError(f'版本中存在空目录: {folder}')

    visit(Path())
    missing = _REQUIRED - files.keys()
    if missing:
        raise ValueError(f'缺少必要文件: {min(missing)}')
    if not re.fullmatch(rb'1(?:\r?\n)?', files[Path('core/PROTOCOL')]):
        raise ValueError('仅支持核心协议 1')
    if not re.fullmatch(rb'[0-9]+\.[0-9]+\.[0-9]+(?:\r?\n)?', files[Path('core/VERSION')]):
        raise ValueError('核心版本号异常')
    return files


def _fingerprint(files):
    digest = hashlib.sha256()
    for path in sorted(files, key=Path.as_posix):
        for data in (path.as_posix().encode('utf-8'), files[path]):
            digest.update(len(data).to_bytes(8, 'big'))
            digest.update(data)
    return digest.hexdigest()


def _json(data):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('JSON 键重复')
        return result

    def invalid(value):
        raise ValueError('JSON 无效数字')

    return json.loads(data.decode('utf-8'), object_pairs_hook=unique, parse_constant=invalid)


def _self_test(path, home):
    try:
        result = subprocess.run(
            [sys.executable, '-IB', path / 'core/runtime.py', 'self-test'],
            cwd=path, env={'HOME': str(home), 'TMPDIR': str(home), 'PATH': os.defpath},
            stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=True,
        )
        report = _json(result.stdout)
    except (subprocess.SubprocessError, ValueError, RecursionError) as exc:
        raise ValueError('核心自检未成功或未返回有效 JSON') from exc
    if (not isinstance(report, dict) or report.get('ok') is not True
            or type(report.get('protocol')) is not int or report['protocol'] != 1):
        raise ValueError('核心自检失败或协议不兼容')


def _check_id(release):
    if not isinstance(release, str) or not re.fullmatch('[a-f0-9]{64}', release):
        raise ValueError('版本指纹格式错误')


def verify(root: Path, release: str) -> Path:
    """校验指定版本，不跟随 current。"""
    _check_id(release)
    path = _directory(root / 'releases' / release)
    if _fingerprint(_payload(path)) != release:
        raise ValueError('版本指纹不匹配')
    return path


def active(root: Path) -> str:
    """只读取并校验一次 current 指向的快照。"""
    target = os.readlink(_directory(root) / 'current')
    if not target.startswith('releases/'):
        raise ValueError('current 目标异常')
    return verify(root, target[len('releases/'):]).name


def _state(root):
    """current 是唯一提交点。历史记录同时描述切换前、后的回滚目标。"""
    history = root / 'history.json'
    if not _present(root / 'current') and not _present(history):
        return None, None
    current = active(root)
    record = _json(_read(history))
    if not isinstance(record, dict) or record.keys() != {'to', 'from', 'previous'}:
        raise ValueError('版本历史格式异常')
    new, old, previous = record['to'], record['from'], record['previous']
    _check_id(new)
    for item in (old, previous):
        if item is not None:
            _check_id(item)
    if new == old or (previous is not None and old in (None, previous)) or current not in (new, old):
        raise ValueError('版本历史与 current 不一致')
    target = old if current == new else previous
    if target is not None:
        verify(root, target)
    return current, target


def _activate(root, files=None):
    old, previous = _state(root)
    if files is None and previous is None:
        raise ValueError('没有可回滚的上一个版本')
    release = previous if files is None else _fingerprint(files)
    destination = _directory(root / 'releases', create=True) / release
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        home = Path(tmp) / 'home'
        home.mkdir(mode=0o700)
        if files is None or _present(destination):
            candidate = verify(root, release)
        else:
            candidate = Path(tmp) / release
            for relative, data in files.items():
                path = candidate / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        _self_test(candidate, home)
        if _state(root) != (old, previous):
            raise ValueError('自检时活动版本已更换')
        if candidate != destination:
            if _fingerprint(_payload(_directory(candidate))) != release:
                raise ValueError('自检后版本指纹不匹配')
            _directory(destination.parent)
            if _present(destination):
                raise ValueError('自检时目标版本已出现，拒绝覆盖')
            candidate.rename(destination)
        verify(root, release)
        if old != release:
            current = Path(tmp) / 'current'
            current.symlink_to('releases/' + release)
            history = Path(tmp) / 'history.json'
            record = {'to': release, 'from': old, 'previous': previous}
            with history.open('x', encoding='utf-8') as stream:
                json.dump(record, stream)
            history.replace(root / 'history.json')
            current.replace(root / 'current')
    return release


def update(root: Path) -> str:
    """安装此检出的核心，返回活动版本的 SHA-256。"""
    source = Path(__file__).absolute()
    if source != source.resolve():
        raise ValueError('不允许软链源路径')
    files = _payload(source.parent, strict=False)
    with _locked(root, create=True) as base:
        return _activate(base, files)


def rollback(root: Path) -> str:
    """校验并切换到上一个已激活版本。"""
    with _locked(root) as base:
        return _activate(base)


def status(root: Path) -> dict:
    """校验活动版本和回滚目标；不执行核心代码，也不创建文件。"""
    with _locked(root, shared=True) as base:
        current, previous = _state(base)
        if not current:
            raise ValueError('没有活动版本')
        version = _read(base / 'releases' / current / 'core/VERSION').decode('ascii').strip()
        return {'current': current, 'previous': previous, 'version': version, 'protocol': 1}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument('command', choices=('update', 'rollback', 'status'))
    parser.add_argument('--root', type=Path, action='append', help='用于管理或隔离测试的共享核心目录')
    try:
        args = parser.parse_args()
        if args.root and len(args.root) != 1:
            raise ValueError('--root 只能指定一次')
        root = args.root[0] if args.root else Path.home() / '.local/share/roundtable'
        if args.command == 'status':
            result = status(root)
        else:
            activate = update if args.command == 'update' else rollback
            result = {'current': activate(root), 'protocol': 1}
    except (ValueError, OSError, RuntimeError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({'ok': True, **result}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
