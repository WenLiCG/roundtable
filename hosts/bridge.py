"""Local adapter ABI 1. Resolve a release *before* loading any core modules."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
STAGED = (HERE / 'stage-only').is_file()
# This bridge always runs in a fresh interpreter. Keep inspection data out of the
# owner's real ledger, even when the caller didn't explicitly set a test HOME.
if STAGED:
    os.environ['HOME'] = str(HERE.parents[1] / 'stage-home')
STATE = Path.home() / '.local/state/roundtable'
LIBRARY = HERE / 'library' if STAGED else Path.home() / '.local/share/roundtable'
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE if (HERE/'manage.py').is_file() else HERE.parent))
import manage


def check(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), '重复 JSON 字段')
    return obj


def parse(scope_for, *, desktop=False):
    parser = argparse.ArgumentParser(description='Roundtable · shared core', allow_abbrev=False)
    if desktop:
        parser.add_argument('--desktop', action='store_true')
    subs = parser.add_subparsers(dest='op', required=True)
    if desktop:
        subs.add_parser('rpc')
    subs.add_parser('list')
    new = subs.add_parser('plan', allow_abbrev=False)
    new.add_argument('--json', action='store_true')
    new.add_argument('--mode', choices=['lite','plus','pro'])
    new.add_argument('--rounds', type=int)
    new.add_argument('--seats', nargs='+')
    new.add_argument('--retries', type=int)
    for op in ('start','resume','show','stop','finish','export','wait','report','brief'):
        sub = subs.add_parser(op, allow_abbrev=False)
        sub.add_argument('id')
        if op in ('start','resume'):
            sub.add_argument('code')
            sub.add_argument('--approve-data',action='store_true')
            sub.add_argument('--subscription-only',action='store_true')
    args = {k:v for k,v in vars(parser.parse_args()).items() if v is not None}
    op = args['op']
    scope = scope_for(args.pop('desktop',False) or op == 'rpc')
    if op == 'rpc' or args.pop('json',False):
        check(len(args) == 1, '--json 不能与单独的计划参数组合')
        raw = sys.stdin.buffer.read(262145)
        check(len(raw) <= 262144, 'JSON 超长')
        data = json.loads(raw.decode('utf-8'),object_pairs_hook=unique)
        check(isinstance(data,dict), '输入必须是 JSON 对象')
        if op == 'plan':
            check('op' not in data, '计划不能指定操作')
            data['op']='plan'
        else:
            check(data.get('op') in ('plan','list','show','start','resume','export','stop'), '面板操作无效')
        args = data
    elif op == 'plan':
        args['question'] = sys.stdin.read(12001)
    elif op == 'finish':
        args['digest'] = sys.stdin.read(16001)
    elif op in ('start','resume'):
        args['consent'] = args.pop('approve_data') and args.pop('subscription_only')
    return scope, args


def select(args):
    if args['op'] in ('plan','list'):
        return manage.active(LIBRARY)
    rid = args['id']
    check(isinstance(rid,str) and re.fullmatch('[a-f0-9]{32}',rid), '无效场次')
    directory = STATE/rid
    check(not directory.is_symlink() and not (directory/'state.json').is_symlink(), '无效场次')
    plan = json.loads((directory/'state.json').read_bytes(), object_pairs_hook=unique)['plan']
    release = plan['release']
    check(plan['protocol']==1 and isinstance(release,str) and re.fullmatch('[a-f0-9]{64}',release),
          '场次核心不可用，请恢复原版，不要重复派发')
    return release


def main(scope_for, *, desktop=False):
    os.umask(0o077)
    try:
        scope, args = parse(scope_for,desktop=desktop)
        if STAGED:
            check(args['op'] in ('plan','list','show','stop'), '检查包仅允许本地提案、查看和停止')
        release = select(args)
        base = manage.verify(LIBRARY, release)
        check((base/'core/PROTOCOL').read_text().strip()=='1', '不兼容的核心协议')
        # A dedicated interpreter per request prevents imports from mixing two versions.
        sys.path.insert(0,str(base))
        from core.runtime import dispatch
        result = dispatch(scope,args)
        print(json.dumps(result,ensure_ascii=False,sort_keys=True,separators=(',',':')))
    except (ValueError,KeyError,OSError,TypeError,RuntimeError,OverflowError,ImportError) as exc:
        msg = str(exc)[:180] if type(exc) is ValueError else '请检查场次或已安装的核心：'+type(exc).__name__
        print(json.dumps(dict(ok=False,error=msg),ensure_ascii=False))
        sys.exit(2)
