"""Package the Hermes host. Fresh installations only. No provider login or inference."""
import argparse
import datetime
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import manage
PARTS = ('plugins/roundtable', 'skills/roundtable', 'desktop-plugins/roundtable')


def copy(src, dest):
    if not src.is_file() or src.is_symlink() or not src.resolve().is_relative_to(ROOT):
        raise ValueError(f'缺少文件或源不安全: {src.name}')
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)


def bundle(stage, target):
    plugin, skill, desktop = (stage / name for name in PARTS)
    for name in ('entry.py', '__init__.py', 'plugin.yaml', 'dashboard/plugin_api.py', 'dashboard/manifest.json'):
        copy(HERE / name, plugin / name)
    copy(ROOT / 'hosts/bridge.py', plugin / 'bridge.py')
    copy(ROOT / 'manage.py', plugin / 'manage.py')
    copy(HERE / 'desktop/plugin.js', desktop / 'plugin.js')
    render_skill(skill, target)


def render_skill(skill, target):
    skill.mkdir(parents=True)
    source = (HERE / 'SKILL.md').read_text(encoding='utf-8')
    entry = target / PARTS[0] / 'entry.py'
    (skill / 'SKILL.md').write_text(source.replace('@@ENTRY@@', shlex.quote(str(entry))), encoding='utf-8')


def hermes(*args):
    return subprocess.run(['hermes', *args], check=True, text=True, stdout=subprocess.PIPE).stdout.strip()


def install(home, profile, guard):
    if home != Path.home() / '.hermes' or not (home / 'config.yaml').is_file():
        raise ValueError('请在本机默认 Hermes home 中安装')
    dedicated = home / 'profiles/roundtable'
    for path in [home / n for n in PARTS] + ([dedicated] if profile else []):
        if path.exists() or path.is_symlink() or not path.resolve().is_relative_to(home):
            raise ValueError(f'目标已存在或路径不安全，未覆盖: {path}')
    if profile:
        model = {key: hermes('-p','default','config','get',key) for key in ('model.provider','model.default')}
        if not all(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,150}', v) for v in model.values()):
            raise ValueError('请先配置默认主持模型，或省略 --profile')
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = home / 'backups' / ('roundtable-' + stamp)
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        stage = Path(tmp)
        bundle(stage, home)
        if guard:
            guard_path = Path.home() / '.local/bin/devlab'
            if not guard_path.is_file() or not os.access(guard_path,os.X_OK):
                raise ValueError('未找到本人 DevLab 入口')
        library = Path.home()/'.local/share/roundtable'
        # An installer must not implicitly switch the core underneath another host.
        if (library/'current').is_symlink() or (library/'current').exists():
            manage.active(library)
        else:
            manage.update(library)
        if guard and not (library/'devlab-guard').is_file():
            (library/'devlab-guard').touch(exist_ok=False)
        backup.mkdir(parents=True)
        shutil.copyfile(home / 'config.yaml', backup / 'config.yaml')
        print('配置备份:', backup, flush=True)
        if profile:
            hermes('-p','default','profile','create','roundtable','--no-alias','--no-credentials','--no-skills',
                   '--description','圆桌主持；只按本人明确授权组织多模型评审。')
            workspace = dedicated / 'workspace'
            workspace.mkdir(exist_ok=True)  # Hermes can create it with the new profile.
            if workspace.is_symlink() or (workspace/'.hermes.md').exists():
                raise ValueError('新 profile 的工作区已有指令，停止安装')
            for key, value in {**model, 'memory.memory_enabled':'false', 'memory.user_profile_enabled':'false',
                               'terminal.cwd':str(workspace)}.items():
                hermes('-p','roundtable','config','set',key,value)
            soul = dedicated / 'SOUL.md'
            if soul.exists():
                shutil.copyfile(soul, backup / 'starter-SOUL.md')
            message = ('你是圆桌主持。收到讨论题先加载 roundtable 技能并生成本地方案，'
                       '不自动外发或批准；明确批准前绝不调用席位。普通咨询直接答。\n')
            soul.write_text(message, encoding='utf-8')
            (workspace / '.hermes.md').write_text(message, encoding='utf-8')
            for part in PARTS:
                if part == 'skills/roundtable':
                    render_skill(dedicated / part, dedicated)
                else:
                    shutil.copytree(stage / part, dedicated / part)
            hermes('-p','roundtable','plugins','enable','roundtable','--no-allow-tool-override')
        for name in PARTS:
            dst = home / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            (stage / name).rename(dst)
        hermes('-p','default','plugins','enable','roundtable','--no-allow-tool-override')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--stage', type=Path, help='new offline directory; no Hermes configuration changes')
    group.add_argument('--install', action='store_true', help='install into default local Hermes home')
    parser.add_argument('--profile', action='store_true', help='also create a new roundtable profile')
    parser.add_argument('--devlab-guard',action='store_true',help='check trusted ~/.local/bin/devlab status before calls')
    args = parser.parse_args()
    if args.stage:
        if args.profile or args.devlab_guard:
            parser.error('--profile and --devlab-guard require --install')
        args.stage.mkdir(parents=True)
        stage = args.stage.resolve()
        plugin = stage / PARTS[0]
        plugin.mkdir(parents=True)
        # A partial bundle must never fall back to the owner's library or runs.
        (plugin / 'stage-only').touch(exist_ok=False)
        bundle(stage, stage)
        manage.update(plugin / 'library')
    else:
        install(Path(os.getenv('HERMES_HOME') or Path.home() / '.hermes').resolve(), args.profile, args.devlab_guard)
    print('Roundtable: OK')


if __name__ == '__main__':
    main()