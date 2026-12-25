"""Hermes Desktop's authenticated, JSON-only bridge to the packaged controller."""
import json
import os
from pathlib import Path
import re
import subprocess

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

router = APIRouter()
PACKAGE = Path(__file__).resolve().parents[1]


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate JSON key')
    return obj


def _text(value, limit):
    return (isinstance(value, str) and len(value) <= limit and '\0' not in value
            and not re.search(r'[\ud800-\udfff]', value))


def _valid(body):
    if not isinstance(body, dict):
        return False
    op = body.get('op')
    if op == 'list':
        return len(body) == 1
    if op == 'plan':
        seats, rounds = body.get('seats'), body.get('rounds')
        return (body.keys() <= {'op', 'question', 'mode', 'seats', 'rounds', 'evidence'}
                and body.get('mode') in ('lite', 'plus', 'pro')
                and _text(body.get('question'), 12000) and bool(body['question'].strip())
                and _text(body.get('evidence', ''), 32000)
                and type(rounds) is int and 1 <= rounds <= 5
                and isinstance(seats, list) and 2 <= len(seats) <= 6
                and all(isinstance(s, str) and re.fullmatch(
                    r'(codex|claude|agy)/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}', s) for s in seats)
                and len(set(seats)) == len(seats) and len({s.split('/')[0] for s in seats}) >= 2)
    if not isinstance(body.get('id'), str) or not re.fullmatch('[a-f0-9]{32}', body['id']):
        return False
    if op in ('show', 'stop', 'export'):
        return len(body) == 2
    return (op in ('start', 'resume') and len(body) == 4 and body.get('consent') is True
            and isinstance(body.get('code'), str) and bool(re.fullmatch('[a-f0-9]{16}', body['code'])))


def _invoke(body, home):
    env = {
        'HOME': str(Path.home()), 'HERMES_HOME': str(home),
        'PATH': f'/usr/bin:/bin:/usr/local/bin:{Path.home()}/.local/bin',
        'LANG': 'C.UTF-8', 'XDG_RUNTIME_DIR': f'/run/user/{os.getuid()}',
    }
    result = subprocess.run(
        ['python3', '-I', str(PACKAGE / 'entry.py'), 'rpc'],
        cwd=PACKAGE, env=env, input=json.dumps(body, ensure_ascii=False).encode(),
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20, check=False,
    )
    result_body = json.loads(result.stdout.decode(), object_pairs_hook=_unique)
    if not isinstance(result_body, dict):
        raise ValueError('non-object response')
    if result_body.get('ok') is False and isinstance(result_body.get('error'), str):
        return {'ok': False, 'error': result_body['error'][:500]}
    if result.returncode != 0 or result_body.get('ok') is not True:
        raise ValueError('invalid response')
    if body['op'] == 'list':
        if not isinstance(result_body.get('runs'), list) or not isinstance(result_body.get('models'), dict):
            raise ValueError('invalid list')
    else:
        run = result_body.get('run')
        if (not isinstance(run, dict) or not isinstance(run.get('id'), str)
                or not re.fullmatch('[a-f0-9]{32}', run['id']) or body.get('id', run['id']) != run['id']):
            raise ValueError('wrong run')
        for key in ('scope', 'version'):
            run.pop(key, None)
    # CLI-only file locations must not cross the web boundary.
    allowed = {'ok', 'runs', 'models', 'run', 'summary', 'report', 'answers', 'export'}
    return {k: v for k, v in result_body.items() if k in allowed}


def _reject(status, message):
    return JSONResponse({'ok': False, 'error': message}, status_code=status,
                        headers={'Cache-Control': 'no-store'})


def _admission(request):
    # Only the Hermes host can stamp this ASGI state, never an HTTP header.
    # Hosted requests have already lost the original Host header over IPC.
    if hasattr(request.state, 'hosted_http_authenticated'):
        if request.state.hosted_http_authenticated is not True:
            return False, False
        origins = request.headers.getlist('origin')
        sites = request.headers.getlist('sec-fetch-site')
        native = not origins and sites in ([], ['none'])
        browser = (len(origins) == 1 and origins[0].startswith(('https://', 'http://'))
                   and sites == ['same-origin'])
        return True, native or browser
    from hermes_cli.plugin_host_http_auth import admitted_for_sensitive_route
    from hermes_cli.dashboard_auth.request_utils import cookie_origin_is_allowed
    if not admitted_for_sensitive_route(request):
        return False, False
    return True, cookie_origin_is_allowed(request)


def _allowed_home(request):
    from hermes_constants import get_default_hermes_root, get_hermes_home
    home = get_hermes_home()
    root = get_default_hermes_root()
    profiles = {root: 'default', root / 'profiles' / 'roundtable': 'roundtable'}
    if (home not in profiles or home.resolve() != root.resolve() / home.relative_to(root)
            or request.query_params.getlist('profile') not in ([], [profiles[home]])):
        return None
    return home


@router.post('/rpc')
async def rpc(request: Request):
    admitted, origin_ok = _admission(request)
    if not admitted:
        return _reject(401, '请登录 Hermes')
    home = _allowed_home(request)
    if not origin_ok or home is None or os.geteuid() == 0:
        return _reject(403, '来源、用户或智能体未获授权')
    types = request.headers.getlist('content-type')
    if len(types) != 1 or types[0].partition(';')[0].strip().lower() != 'application/json':
        return _reject(415, '仅接受 JSON')
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > 256 * 1024:
            return _reject(413, '材料过长')
        raw.extend(part)
    try:
        body = json.loads(raw.decode(), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return _reject(400, '无效 JSON')
    if not _valid(body):
        return _reject(400, '参数或授权不完整')
    try:
        result = await run_in_threadpool(_invoke, body, home)
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        # In particular, a transport timeout is not permission to relaunch a worker.
        return _reject(502, '未收到有效回执，请刷新场次核对，勿重复提交')
