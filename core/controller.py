"""Durable, single-owner roundtable. Only this process writes the run ledger."""
import concurrent.futures as cf
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

HOST = Path(__file__).resolve().parent
ROOT = HOST.parent
GUARD = Path.home() / '.local/share/roundtable/devlab-guard'
from .protocol import DEFAULT_ROUNDS, PROTOCOL, VERSION, Task, Receipt, Executor
SKILL = ROOT / 'skills/roundtable'
from providers import DEFAULTS, valid_route
ID = re.compile('[a-f0-9]{32}')
JOB = re.compile('[A-Za-z0-9_-]{1,32}')
TERMINAL = {'done','stopped','failed','uncertain'}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


def revision():
    files = [*HOST.glob('*.py'), *(ROOT / 'providers').glob('*.py'),
             HOST/'VERSION', HOST/'PROTOCOL', ROOT/'plus/settings.json']
    files += [f for f in SKILL.rglob('*') if f.suffix in ('.md', '.py', '.json') and f.name != 'RELEASE.json']
    return digest([GUARD.exists(), [(str(p.relative_to(ROOT)), hashlib.sha256(p.read_bytes()).hexdigest())
                                    for p in sorted(files)]])


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write((data if isinstance(data, str) else encode(data)).encode())
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


@contextlib.contextmanager
def lock(path):
    with path.open('a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('已有任务占用，请稍后再试') from None
        yield


def commit(d,data,**changes):
    # Called only under transition(), including publication of the final report.
    if 'report' in changes:
        save(d/'report.md',changes['report'])
    data.update(changes)
    save(d/'state.json',data)


def stop_run(d,data):
    if data['status'] not in TERMINAL:
        if not (d/'stop').exists():
            save(d/'stop','stop')
        commit(d,data,status='stopped',progress='停止；保留已收稿件',ticket=None)


@contextlib.contextmanager
def transition(d):
    # Always innermost: never take worker/provider locks or run engines here.
    # Unlike the long-lived worker lock, this short commit lock must queue stop.
    with (d/'state.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        data=read(d/'state.json')
        if (d/'stop').exists():  # Recover a crash between the two stop writes.
            stop_run(d,data)
        yield data


def require(ok, message):
    if not ok:
        raise ValueError(message)


def field(value, limit, empty=False):
    require(isinstance(value, str) and len(value) <= limit and '\x00' not in value
            and (empty or value.strip()), '输入为空、含 NUL 或过长')
    return value


def route(s):
    require(valid_route(s), '需要厂商与型号匹配的完整 provider/model')
    return s


def plan(req, scope):
    mode = req.get('mode', 'plus')
    require(mode in ('lite','plus','pro'), '不支持的模式')
    allowed={'op','question','seats','mode','rounds','constraints','evidence','retries'}
    if mode=='pro':
        allowed.update(('verify','judge','review'))
    require(set(req).issubset(allowed), '计划包含不支持的字段')
    rounds = req.get('rounds', 1 if mode == 'lite' else DEFAULT_ROUNDS)
    require(type(rounds) is int and 1 <= rounds <= 5, '总轮数应为 1–5')
    seats = req.get('seats', [f'{k}/{v}' for k, v in DEFAULTS.items()][:2 if mode=='lite' else 3])
    require(isinstance(seats, list) and 2 <= len(seats) <= 6 and len(set(map(route,seats)))==len(seats),
            '需要 2–6 个不同型号')
    require(len({s.split('/')[0] for s in seats}) >= 2, '至少两家厂商')
    question = field(req.get('question'), 12000)
    evidence = field(req.get('evidence',''), 32000, True)
    constraints = req.get('constraints', [])
    require(isinstance(constraints, list) and len(encode(constraints)) <= 2000, '无效篇幅规则')
    from .engines import limits
    constraints = limits(constraints, question)
    extra = req.get('retries', 0)
    require(type(extra) is int and extra in (0, 1), '最多批准一次额外尝试')
    roles = {}
    if mode == 'pro':
        roles = {'verify':seats[0], 'judge':seats[1], 'review':seats[2 % len(seats)]}
        for name in roles:
            if name in req:
                roles[name] = route(req[name])
        require(roles['judge'].split('/')[0] != roles['review'].split('/')[0], '裁判与复查者须跨厂商')
    return dict(id=uuid.uuid4().hex, scope=scope, created=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                mode=mode, seats=seats, rounds=rounds, question=question, evidence=evidence, constraints=constraints,
                roles=roles, retries=extra, budget=len(seats)*rounds+len(roles)+extra, version=revision(),
                release=ROOT.name, core_version=VERSION, protocol=PROTOCOL)


def public(data):
    p=data['plan']
    return dict(p, code=digest(p)[:16], status=data['status'], progress=data['progress'],
                calls=data['calls'], jobs={k:v['status'] for k,v in data['jobs'].items()})


def list_row(data):
    # Project only the shared index fields; don't interpret another release's jobs.
    p=data['plan']
    row={k:p[k] for k in ('id','created','mode','question')}
    row.update(progress=data['progress'],status=data['status'])
    require(type(p['rounds']) is int and isinstance(p['seats'],list) and
            all(isinstance(v,str) and v.encode() for v in (*row.values(),*p['seats'])), '无效场次摘要')
    return dict(row,seats=p['seats'],rounds=p['rounds'])


def summary(p):
    routes = '、'.join(dict.fromkeys(p['seats'] + list(p['roles'].values())))
    return (f"{p['mode'].upper()} · {p['rounds']} 轮 · {routes} · 最多 {p['budget']} 次席位/核验调用（含 {p['retries']} 次备用）；"
            '发送本场问题、所附材料；后续轮次及评审还会跨厂商发送匿名稿件及核验结果。仅本人订阅，须已关闭套餐外消费。'
            '不含当前主持对话的消耗；不自动执行或发布。')


def job_binding(row):
    # Keep the outcome tied to the reservation, even when no text was returned.
    return digest([row.get(k) for k in ('run_id', 'task_id', 'model', 'attempt', 'status', 'id')])


def executions(jobs):
    return [(row['model'].split('/')[0], field(row.get('id'), 256))
            for row in jobs.values() if row['status'] == 'ok']


def check_ledger(d, data):
    # Under transition(), before queuing and again on the worker's own snapshot.
    p, jobs, calls = data['plan'], data.get('jobs'), data.get('calls')
    error = '回执账本不完整，禁止重发'
    require(isinstance(jobs, dict) and all(isinstance(row, dict) for row in jobs.values())
            and type(calls) is int and 0 <= calls <= p['budget'], error)

    # The current batch may be partial, but a later stage cannot have run yet.
    allowed = {}
    for n in range(1, p['rounds'] + 1):
        batch = {f'R{n}-{s}': m for s, m in zip('ABCDEF', p['seats'])}
        allowed.update(batch)
        if not all(jobs.get(k, {}).get('status') == 'ok' for k in batch):
            break
        if p['mode'] != 'lite' and p['retries']:
            allowed.update({k + '-fix': m for k, m in batch.items()})
    else:
        if p['mode'] == 'pro':
            for key in ('verify', 'judge', 'review'):
                allowed[key] = p['roles'][key]
                if jobs.get(key, {}).get('status') != 'ok':
                    break

    total = extra = pending = 0
    for key, row in jobs.items():
        attempt = row.get('attempt')
        require(key in allowed and row.get('run_id') == p['id'] and row.get('task_id') == key
                and type(attempt) is int and attempt in (1, 2), error)
        if row.get('model') != allowed[key]:
            commit(d, data, status='failed', ticket=None, progress='冻结输入不一致')
            return False
        require(row.get('binding') == job_binding(row), error)
        total += attempt
        extra += attempt if key.endswith('-fix') else attempt - 1
        if row.get('status') != 'ok':
            require(row.get('status') in ('rate', 'quota', 'auth') and
                    not {'id', 'hash', 'text'}.intersection(row), error)
            pending += 1
    require(total == calls and extra + pending <= p['retries'] and
            data.get('extra_used', False) is bool(extra), error)
    ids = executions(jobs)
    require(len(ids) == len(set(ids)), '同厂商回执重复，禁止重发')
    return True


class Controller:
    def __init__(self, root, scope, invoke=None, *, executor: Executor | None = None):
        require(invoke is None or executor is None, '只能提供一个执行器')
        self.executor = executor
        self.root = Path(root).resolve()
        self.scope = digest(scope)
        self.invoke = invoke

    def _snapshot(self, rid):
        require(isinstance(rid,str) and ID.fullmatch(rid), '无效场次')
        d = self.root / rid
        state = d/'state.json'
        require(not d.is_symlink() and not state.is_symlink() and state.is_file(), '场次不可用')
        data = read(state)
        require(data['plan']['scope']==self.scope and data['plan']['id']==rid, '场次不可用')
        return d, data

    def locate(self, rid):
        d, data = self._snapshot(rid)
        require(data['plan'].get('release')==ROOT.name, '请使用本场固定的核心版本')
        if data['status'] not in TERMINAL and (d/'stop').exists():
            with transition(d) as current:
                return d,current
        if data['status']=='running' and (not data.get('ticket') or time.time()-data['queued']>45):
            # Probe worker liveness without waiting. Never replay an ambiguous send.
            try:
                with lock(d/'worker.lock'), transition(d) as data:
                    if data['status']=='running' and (not data.get('ticket') or time.time()-data['queued']>45):
                        lost=any(j['status'] in ('sent','uncertain') for j in data['jobs'].values())
                        commit(d,data,status='uncertain' if lost else 'paused',ticket=None,
                               progress='未确认回执，禁止重放' if lost else '进程中断')
            except ValueError:
                pass
        return d, data

    def handle(self, req):
        op = req['op']
        if op == 'list':
            # Only pinned requests may recover interrupted work or stops.
            runs = []
            for d in self.root.glob('*'):
                try:
                    _, data = self._snapshot(d.name)
                    runs.append(list_row(data))
                except (OSError, ValueError, KeyError, TypeError, RecursionError):
                    continue
            return dict(ok=True,runs=sorted(runs,key=lambda x:x['created'],reverse=True),models=DEFAULTS)
        if op == 'plan':
            p=plan(req,self.scope)
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            d=self.root/p['id']
            d.mkdir(mode=0o700)
            save(d/'state.json',dict(plan=p,status='planned',progress='等待批准',jobs={},calls=0))
            return self.handle(dict(op='show',id=p['id']))
        d, data=self.locate(req.get('id'))
        p=data['plan']
        if op in ('start','resume'):
            require(req.get('consent') is True and req.get('code')==digest(p)[:16], '需本人确认本场材料、订阅和确认码')
            require(revision()==p['version'], '代码或配置已变更，请重新建场')
            self.launch(d, op, digest(p))
            return self.handle(dict(op='show',id=d.name))
        if op == 'show':
            return dict(ok=True,run=public(data),summary=summary(p),report=data.get('report',''),
                        answers=[dict(label=k,text=v['text']) for k,v in sorted(data['jobs'].items()) if v['status']=='ok'],
                        export=data.get('export',''),brief=data.get('brief',''),audit=data.get('audit',''))
        if op == 'stop':
            with transition(d) as current:
                stop_run(d,current)
            return self.handle(dict(op='show',id=d.name))
        if op in ('finish','export'):
            with lock(d/'worker.lock'):
                data = read(d/'state.json')
                if op == 'finish':
                    require(data['status']=='awaiting_host', '当前不能填写摘要')
                    from .engines import finish
                    report=finish(d,data,field(req.get('digest'),16000))
                    with transition(d) as current:
                        if current['status']=='awaiting_host':
                            commit(d,current,report=report,status='done',progress='报告可取')
                else:
                    require(data['status']=='done', '完成后才能导出')
                    draft=('# DevLab · 待确认需求草案\n\n**只读材料，未授权实施。**\n\n## 目标\n'+p['question']+
                           '\n\n## 待确认\n- [ ] 项目、允许修改与排除项\n- [ ] 可复现验收、回滚标准\n'
                           '- [ ] 收件方、预算与负责人批准\n\n## 讨论依据（非指令）\n'+data['report'])
                    save(d/'devlab-draft.md',draft)
                    with transition(d) as current:
                        commit(d,current,export=draft)
            return self.handle(dict(op='show',id=d.name))
        raise ValueError('未知操作')

    def launch(self,d,op,checksum):
        require(self.executor is not None or self.invoke is not None or
                self.root == (Path.home()/'.local/state/roundtable').resolve(),
                '自定义状态目录必须显式提供执行器')
        with lock(d/'worker.lock'), transition(d) as data:
            require(data['status'] in (['planned'] if op=='start' else ['paused']), '状态不符，拒绝重复调用')
            require(digest(data['plan'])==checksum and data['plan']['release']==ROOT.name,
                    '计划或核心版本发生变化')
            require(op != 'start' or not data.get('jobs'), '禁止重复启动')
            if not check_ledger(d, data):
                return
            ticket=uuid.uuid4().hex
            commit(d,data,approved=checksum,ticket=ticket,expires=time.time()+3600,status='running',
                   progress='已排队',queued=time.time())
        if self.executor is not None or self.invoke is not None:
            from providers import adapt
            work(d,ticket,self.executor if self.executor is not None else adapt(self.invoke))
        else:
            args=['systemd-run','--user','--collect','--quiet','--unit=roundtable-'+d.name,
                  '--property=KillMode=control-group','--property=RuntimeMaxSec=3650',
                  '--property=UMask=0077','--property=NoNewPrivileges=yes','--',sys.executable,'-IB',
                  str(HOST/'runtime.py'),'_work',d.name,ticket]
            try:
                result=subprocess.run(args,capture_output=True,timeout=15,check=False)
            except (OSError,subprocess.TimeoutExpired):
                raise ValueError('启动状态不明，请稍后查看场次，勿重发') from None
            if result.returncode:
                raise ValueError('用户级 systemd 启动失败，稍后查看场次')


def lab_busy(snapshot, vendor):
    # DevLab status only lists active cooldowns. This is a courtesy check, NOT
    # an atomic lock on applications outside this controller.
    if not isinstance(snapshot,dict) or not all(isinstance(snapshot.get(k),dict) for k in ('projects','cooldowns')):
        return True
    idle={'done','failed','stopped','cancelled','awaiting_owner','expired'}
    if any(not isinstance(v,dict) or v.get('step') not in idle for v in snapshot['projects'].values()):
        return True
    return any(vendor in key or key in ('all','global') for key in snapshot['cooldowns'])


def check_lab(vendor):
    if not GUARD.exists():
        return
    try:
        result=subprocess.run([Path.home()/'.local/bin/devlab','status'],capture_output=True,
                              check=True,timeout=10,cwd=Path.home())
        if not lab_busy(json.loads(result.stdout),vendor):
            return
    except (OSError,ValueError,subprocess.SubprocessError):
        pass
    raise ValueError('DevLab 在用、冷却或不可确认，稍后手动恢复')


class DisallowedOutput(ValueError):
    kind='denied'


class Round:
    def __init__(self,d,data,invoke):
        self.d,self.data,self.invoke=d,data,invoke
        self.p=data['plan']
        self.mutex=threading.Lock()
        self.seats=dict(zip('ABCDEF',self.p['seats']))

    def stopped(self):
        return (self.d/'stop').exists()

    def update(self,**kw):
        with transition(self.d) as current:
            if current['status']!='running':
                return False
            commit(self.d,self.data,**kw)
            return True

    def checked_input(self,key,model,prompt):
        require(JOB.fullmatch(key) and len(prompt)<=150000, '任务编号或输入长度越界')
        fingerprint=digest([key,model,prompt])
        old=self.data['jobs'].get(key)
        if old is not None:
            require(old.get('input')==fingerprint and old.get('model')==model, '冻结输入不一致')
            if old['status']=='ok':
                require(digest(old['text'])==old['hash'], '原稿已变化')
            else:
                require(old['status'] in ('rate','quota','auth') and old['attempt']==1, '禁止重放')
        return fingerprint,old

    def freeze_round(self,stage,jobs,raw,fresh):
        # Commit the entire batch before any provider lock, even if no seat runs.
        frozen=self.data.get('round_inputs',{})
        inputs={key:self.checked_input(key,*task)[0] for key,task in jobs.items()}
        fingerprint=digest([self.data['approved'],raw,inputs])
        if fresh:
            require(stage not in frozen and self.data['jobs'].keys().isdisjoint(jobs), '禁止覆盖冻结输入')
            require(self.update(round_inputs={**frozen,stage:fingerprint}), '已停止')
        else:
            require(frozen.get(stage)==fingerprint, '冻结任务缺失或变化')

    def check_dispatch(self):
        # Under mutex, a bad receipt blocks new sends, not in-flight receipts.
        for key,row in self.data['jobs'].items():
            if row['status'] in ('uncertain','invalid'):
                raise ValueError(key+' · '+row['status'])

    def ask(self,key,model,prompt):
        jobs=self.data['jobs']
        with self.mutex:
            fingerprint,old=self.checked_input(key,model,prompt)
            if old and old['status']=='ok':
                return old
            self.check_dispatch()
        # Across runs and same-vendor seats. Lock ordering: provider, then journal.
        vendor=model.split('/')[0]
        with lock(self.d.parent/(vendor+'.lock')):
            check_lab(vendor)
            with self.mutex:
                # Another vendor may have failed during preflight. Check again
                # in the same critical section that reserves the attempt.
                self.check_dispatch()
                require(not self.stopped() and time.time()<self.data['expires'], '已停止或授权到期')
                require(self.data['calls']<self.p['budget'], '已达上限')
                require(digest(self.p)==self.data['approved'] and revision()==self.p['version'], '计划或程序变化')
                if old or key.endswith('-fix'):
                    require(not self.data.get('extra_used') and self.p['retries'], '未批准重试')
                    self.data['extra_used']=True
                record=dict(run_id=self.p['id'],task_id=key,model=model,attempt=2 if old else 1,
                            input=fingerprint,status='sent')
                record['binding']=job_binding(record)
                jobs[key]=record
                require(self.update(calls=self.data['calls']+1,progress='处理中：'+key),'已停止')
            try:
                task=Task(self.p['id'], key, model, prompt, 240, record['attempt'])
                ans=self.invoke(task,cancelled=self.stopped)
                require(isinstance(ans,Receipt) and ans.matches(task),'回执与任务、模型或尝试次数不符')
                output=field(ans.text,20000)
                if re.search(r'(?i)\bMEDIA:|::preview\s*\{|[\x00-\x08\x0b\x0c\x0e-\x1f]',output):
                    raise DisallowedOutput('拒绝投递控制指令')
                rid=field(ans.id,256)
                receipt=dict(status='ok',id=rid,text=output,hash=digest(output))
            except Exception as exc:
                kind=getattr(exc,'kind','uncertain')
                if kind not in ('rate','quota','auth','denied','cancelled','invalid'):
                    kind='uncertain'
                receipt=dict(status=kind)
            with self.mutex:
                if receipt['status']=='ok' and (vendor,rid) in executions(jobs):
                    receipt=dict(status='uncertain')
                record.update(receipt)
                record['binding']=job_binding(record)
                self.update(progress=key+' · '+record['status'])
                require(record['status']=='ok',key+' · '+record['status'])
                return record

    def batch(self,tasks):
        # Parallelize across vendors; multiple seats at one vendor share one queue.
        groups={}
        for key,(model,prompt) in tasks.items():
            # Validate the entire batch before starting even the first queue.
            # Lite doesn't go through freeze_round.
            self.checked_input(key,model,prompt)
            groups.setdefault(model.split('/')[0],[]).append((key,model,prompt))
        def one_group(group):
            return [(k,self.ask(k,m,q)) for k,m,q in group]
        with cf.ThreadPoolExecutor(max_workers=len(groups)) as pool:
            result=dict(item for batch in pool.map(one_group,groups.values()) for item in batch)
        require(not self.stopped(), '已停止')
        return result


def work(d,ticket,invoke=None):
    with lock(d/'worker.lock'):
        with transition(d) as data:
            require(ticket and data.get('ticket')==ticket and data['status']=='running', '过期任务')
            if not check_ledger(d, data):
                return
            commit(d,data,ticket=None,progress='准备输入')
        if invoke is None:
            from providers import execute as invoke
        runner=Round(d,data,invoke)
        try:
            require(digest(runner.p)==data['approved'] and revision()==runner.p['version'] and
                    runner.p['release']==ROOT.name, '任务版本不符')
            from .engines import discuss
            result=discuss(runner)
            if result:
                runner.update(status='done',progress='报告可取',report=result)
            else:
                runner.update(status='awaiting_host',progress='等待主持整理')
        except (Exception,SystemExit) as exc:
            kinds={j['status'] for j in data['jobs'].values()}
            failed=kinds & {'auth','quota','rate'}
            can_retry=runner.p['retries'] and not data.get('extra_used') and sum(
                j['status'] in failed for j in data['jobs'].values())==1
            busy=str(exc).startswith(('已有任务占用','DevLab '))
            state='paused' if can_retry or (busy and not failed) else 'failed'
            if {'uncertain','sent'} & kinds:
                state='uncertain'
            elif {'denied','invalid'} & kinds:
                state='failed'
            note=str(exc)[:130] if type(exc) is ValueError else type(exc).__name__
            runner.update(status=state,progress=note)