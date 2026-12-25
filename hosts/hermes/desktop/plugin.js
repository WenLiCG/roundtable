// Plain ESM loaded by Hermes Desktop/Webapp. No raw gateway, filesystem or HTML bridge.
import { createElement as h, useRef, useState } from 'react'
import { Button, Codicon, CopyButton, Input, Textarea, ROUTES_AREA, SIDEBAR_NAV_AREA,
  host, useQuery, useQueryClient, useValue } from '@hermes/plugin-sdk'

const ID = 'roundtable'
const STATUS = { planned: '待确认', running: '讨论中', paused: '已暂停', uncertain: '回执待核对',
  stopped: '已停止', done: '已完成', failed: '未完成', awaiting_host: '待主持' }
const MODES = { lite: ['Lite', '快速对照各席观点'], plus: ['Plus', '匿名互审，主持归纳'],
  pro: ['Pro', '增加核验、裁判与复查'] }
const icon = name => h(Codicon, { name, size: 15 })
const row = (...children) => h('div', { className: 'rt-row' }, ...children)
const note = text => h('span', { className: 'rt-note' }, text)
const alert = text => h('div', { className: 'rt-alert', role: 'alert' }, text)
const chip = status => h('span', { className: 'rt-chip', 'data-status': status }, STATUS[status] || '状态未知')
const button = (label, onClick, disabled, variant = 'outline', glyph) => h(Button, {
  type: 'button', variant, disabled, onClick, 'aria-label': label
}, glyph && icon(glyph), label)

// The request owner follows focus, not the gateway's launch profile. Also isolate
// unsaved input, consent and the read cache between machines and conversations.
function scopeOf(profile, owner, stored, live) {
  if (!['default', 'roundtable'].includes(profile) || owner?.profile !== profile) return null
  return JSON.stringify([profile, owner.connectionId, stored, live])
}
function currentScope() {
  const s = host.state
  return scopeOf(s.profile.get(), s.focusedSessionOwner.get(), s.focusedStoredSessionId.get(), s.focusedSessionId.get())
}
async function rpc(ctx, scope, body) {
  const changed = '当前智能体或会话已切换，请重新选择场次。'
  if (scope !== currentScope()) throw new Error(changed)
  let reply
  try {
    reply = await ctx.rest('/rpc', { method: 'POST', body, timeoutMs: 25000 })
  } catch {
    throw new Error('圆桌未响应。请检查登录和当前智能体的后端插件，刷新核对状态，勿重复提交。')
  }
  if (scope !== currentScope()) throw new Error(changed)
  if (reply?.ok !== true) throw new Error(reply?.error || '未收到有效回执，请刷新核对。')
  if (body.id && reply.run?.id !== body.id) throw new Error('场次不符，请刷新核对。')
  return reply
}

function Page({ ctx }) {
  const s = host.state
  const profile = useValue(s.profile)
  const scope = scopeOf(profile, useValue(s.focusedSessionOwner), useValue(s.focusedStoredSessionId), useValue(s.focusedSessionId))
  return h('div', { className: 'rt-work' }, h('style', null, css), scope
    ? h(Workspace, { key: scope, ctx, scope, profile })
    : alert('请切换到 default 或 roundtable 智能体，待会话归属确认后再打开圆桌。'))
}

const providers = ['codex', 'claude', 'agy']
const letters = 'ABCDEF'
const codePattern = /^[a-f0-9]{16}$/
const title = (label, right) => h('div', { className: 'rt-between' }, h('h2', null, label), right)
const textBlock = text => h('pre', null, text)
const formatDate = date => new Date(date).toLocaleString('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'
})

function Workspace({ ctx, scope, profile }) {
  const client = useQueryClient()
  const [selected, select] = useState(null)
  const [expanded, expand] = useState(false)
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const lock = useRef(false)
  const options = { retry: false, gcTime: 0, staleTime: 0, refetchOnWindowFocus: true }
  const history = useQuery({ ...options, queryKey: [ID, scope, 'list'],
    queryFn: () => rpc(ctx, scope, { op: 'list' }), refetchInterval: q => q.state.error ? false : 20000 })
  const runKey = id => [ID, scope, 'show', id]
  const detail = useQuery({ ...options, queryKey: runKey(selected), enabled: !!selected && !pending && !history.isError,
    queryFn: () => rpc(ctx, scope, { op: 'show', id: selected }),
    refetchInterval: query => {
      if (query.state.error) return false
      const status = query.state.data?.run?.status
      return status === 'running' ? 5000 : status === 'awaiting_host' ? 15000 : false
    } })
  function open(id) {
    if (lock.current) return
    setError(''); expand(false); select(id)
  }
  async function refresh() {
    if (lock.current) return
    setError('')
    await Promise.all([history.refetch(), selected && detail.refetch()])
  }
  // Writes are click-only, not retriable queries or effects. Lock synchronously
  // before awaiting the bridge, so rapid clicks cannot launch twice.
  async function act(body) {
    if (lock.current || scope !== currentScope() || (body.id && body.id !== selected)) return
    lock.current = true
    setPending(body.op); setError('')
    try {
      const result = await rpc(ctx, scope, body)
      const id = result.run?.id
      if (!/^[a-f0-9]{32}$/.test(id)) throw new Error('没有场次回执，请刷新核对。')
      await client.cancelQueries({ queryKey: runKey(id) })
      if (scope !== currentScope()) return
      client.setQueryData(runKey(id), result)
      select(id); expand(false)
    } catch (e) {
      setError(e.message)
    } finally {
      lock.current = false
      setPending('')
      if (scope === currentScope()) history.refetch()
    }
  }
  const busy = !!pending
  const data = history.isError ? null : history.data
  return h('div', { className: 'rt-wrap' },
    h('header', null, row(h('svg', { width: 28, height: 28, viewBox: '0 0 32 32', 'aria-hidden': true },
      h('circle', { cx: 16, cy: 16, r: 8, stroke: 'currentColor', fill: 'var(--rt-wash)', strokeWidth: 1.6 }),
      h('path', { d: 'M11 4Q16 2 21 4M3 18Q4 24 9 27M23 27Q28 24 29 18',
        stroke: 'var(--ui-accent)', strokeWidth: 3.8, strokeLinecap: 'round', fill: 'none' })),
      h('h1', null, '圆桌'), note('Roundtable  /  ' + profile)),
      row(h('span', { className: 'rt-narrow' }, button('场次', () => expand(!expanded), busy, 'ghost', 'history')),
        button('刷新', refresh, busy || history.isFetching || detail.isFetching, 'ghost', 'refresh'),
        button('新建讨论', () => open(null), busy || !selected, 'outline', 'add'))),
    history.isError && alert(history.error.message),
    history.isLoading && note('读取场次…'),
    data && h('div', { className: 'rt-grid' },
      h('aside', { 'data-open': expanded }, title('场次记录', note(`${data.runs.length} 场`)),
        !data.runs.length && note('还没有讨论。生成提案后可在这里继续。'),
        data.runs.map(run => h('button', { key: run.id, type: 'button', className: 'rt-history',
          'aria-label': '查看：' + run.question, 'aria-pressed': run.id === selected,
          disabled: busy, onClick: () => open(run.id) },
          h('span', { className: 'rt-between' }, h('strong', null, MODES[run.mode]?.[0]), chip(run.status)),
          h('span', { className: 'rt-caption' }, run.question),
          note(`${formatDate(run.created)} · ${run.seats.length} 席 · ${run.rounds} 轮`)))),
      h('main', { 'aria-busy': busy }, error && alert(error),
        !selected ? h(Composer, { models: data.models, act, busy }) :
          detail.isError ? alert(detail.error.message) : !detail.data ? note('读取讨论…') :
            h(Discussion, { key: selected, data: detail.data, act, busy: busy || detail.isFetching, error }),
        busy && h('span', { role: 'status' }, '等待回执…'))))
}

function Composer({ models, act, busy }) {
  const [mode, setMode] = useState('plus')
  const [roundChoice, setRounds] = useState(null)
  const rounds = roundChoice ?? (mode === 'lite' ? 1 : 2)
  const [question, setQuestion] = useState('')
  const [evidence, setEvidence] = useState('')
  const [teamChoice, setTeam] = useState(null)
  const team = teamChoice ?? providers.slice(0, mode === 'lite' ? 2 : 3).map(p => [p, models[p] || ''])
  const seats = team.map(([p, model]) => `${p}/${model}`)
  const change = (i, seat) => setTeam(team.map((s, j) => i === j ? seat : s))
  function add() {
    const p = providers.find(k => !team.some(([v]) => v === k))
    setTeam([...team, p ? [p, models[p]] : [providers[0], '']])
  }
  const issue = team.some(([, m]) => !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}$/.test(m))
    ? '请填写完整型号，不含供应商前缀或空格。'
    : new Set(seats).size !== seats.length ? '各席请使用不同的型号。'
    : new Set(team.map(([p]) => p)).size < 2 ? '请至少选择两家供应商。'
    : mode === 'pro' && team[1][0] === team[2 % team.length][0] ? '裁判与复查席须来自不同供应商。' : ''
  const disabled = busy || !question.trim() || !!issue
  return h('section', { className: 'rt-stack' },
    title('发起讨论', note('先核对提案，再决定是否启动')),
    h('div', { className: 'rt-modes' }, Object.entries(MODES).map(([id, [name, desc]]) =>
      h('button', { key: id, type: 'button', 'aria-label': name, 'aria-pressed': id === mode,
        disabled: busy, onClick: () => setMode(id) },
        h('span', { className: 'rt-between' }, h('strong', null, name), id === mode && icon('check')),
        note(desc)))),
    h('label', null, title('讨论问题', note(`${question.length} / 12000`)),
      h(Textarea, { 'aria-label': '讨论问题', value: question, disabled: busy, rows: 4, maxLength: 12000,
        placeholder: '要做什么决定？有哪些约束、备选方案或判断标准？', onChange: e => setQuestion(e.target.value) })),
    h('details', null, h('summary', null, '讨论材料', note(evidence ? ` · ${evidence.length} 字` : ' · 可选')),
      h(Textarea, { 'aria-label': '讨论材料', value: evidence, disabled: busy, rows: 4, maxLength: 32000,
        placeholder: '粘贴可外发的资料正文，不要包含密钥或个人隐私。', onChange: e => setEvidence(e.target.value) })),
    h('div', { className: 'rt-between' }, h('h2', null, '讨论轮次'),
      h('div', { className: 'rt-rounds' }, [1, 2, 3, 4, 5].map(n => h('button', { type: 'button', key: n,
        'aria-label': `${n} 轮`, 'aria-pressed': rounds === n, disabled: busy, onClick: () => setRounds(n) }, n)))),
    h('div', { className: 'rt-stack rt-team' },
      title(`模型席位 · ${team.length}`, button('添加席位', add, busy || team.length >= 6, 'ghost', 'add')),
      team.map(([p, model], i) => h('div', { key: i, className: 'rt-seat' },
        h('strong', null, letters[i]),
        h('select', { value: p, disabled: busy, 'aria-label': `${letters[i]} 席供应商`,
          onChange: e => change(i, [e.target.value, models[e.target.value]]) },
          providers.map(k => h('option', { key: k, value: k }, k))),
        h(Input, { value: model, maxLength: 100, disabled: busy, 'aria-label': `${letters[i]} 席型号`,
          placeholder: '订阅内可用的型号', onChange: e => change(i, [p, e.target.value]) }),
        h(Button, { type: 'button', variant: 'ghost', size: 'icon-sm', disabled: busy || team.length <= 2,
          'aria-label': `移除 ${letters[i]} 席`, onClick: () => setTeam(team.filter((_, j) => i !== j)) }, icon('close')))),
      note('2–6 席，至少两家供应商。请核对订阅内可用的实际型号。'),
      mode === 'pro' && note(`Pro：A 席核验，B 席裁判，${team.length > 2 ? 'C' : 'A'} 席复查。`),
      issue && alert(issue)),
    h('div', { className: 'rt-between rt-foot' }, note('本步仅保存提案，不调用模型。'),
      button('生成提案', () => !disabled && act({ op: 'plan', mode, rounds, question, evidence, seats }), disabled, 'default', 'arrow-right')))
}

const copy = (text, label) => h(CopyButton, { text, label, showLabel: true, buttonSize: 'sm' })
const check = (label, value, change, disabled, description) => h('label', { className: 'rt-check' },
  h('input', { type: 'checkbox', 'aria-label': label, checked: value, disabled,
    onChange: e => { if (e.isTrusted) change(e.target.checked) } }), description)

function Approval({ run, act, busy, error }) {
  const [send, setSend] = useState(false)
  const [billing, setBilling] = useState(false)
  const resume = run.status === 'paused'
  const blocked = busy || !!error || !codePattern.test(run.code) || !Number.isInteger(run.budget)
  const disabled = blocked || !send || !billing
  function approve(event) {
    if (!event.isTrusted || disabled) return
    setSend(false); setBilling(false)
    return act({ op: resume ? 'resume' : 'start', id: run.id, code: run.code, consent: true })
  }
  return h('div', { className: 'rt-panel rt-stack' },
    title(resume ? '重新确认本场授权' : '仅授权本场讨论'),
    resume && note('请先核对中断原因和已收稿件。恢复不会增加原调用上限。'),
    check('同意本场材料外发', send, setSend, blocked,
      '我同意将本场问题和材料外发给上述供应商，并在各席之间转发匿名稿件和核验结果。'),
    check('确认已关闭套餐外消费', billing, setBilling, blocked,
      '我确认使用本人订阅，所有相关账号均已关闭额外计费和套餐外消费。'),
    h('div', { className: 'rt-between' }, note(error ? '请先刷新核对场次状态。' : '不自动补发，不启动 DevLab。'),
      button(resume ? '确认恢复' : '确认启动', approve, disabled, 'default', 'play')))
}

function Discussion({ data, act, busy, error }) {
  const { run, summary } = data
  const approve = ['planned', 'paused'].includes(run.status)
  const usage = Number.isInteger(run.calls) && Number.isInteger(run.budget)
  return h('section', { className: 'rt-stack' },
    title(`${MODES[run.mode]?.[0]} · ${run.seats.length} 席 · ${run.rounds} 轮`, chip(run.status)),
    h('h2', { className: 'rt-question' }, run.question),
    row(note(`场次 ${run.id}`), copy(run.id, '复制场次号')),
    run.evidence && h('details', { open: approve }, h('summary', null, '本场材料'), textBlock(run.evidence)),
    h('div', { className: 'rt-progress', role: 'status' },
      h('div', { className: 'rt-between' }, h('strong', null, run.progress),
        usage && note(`已调用 ${run.calls} / ${run.budget} 次`)),
      usage && h('progress', { 'aria-label': '调用预算使用量', value: run.calls, max: run.budget })),
    run.status === 'uncertain' && alert('在途调用结果不明，不能恢复或重发。请核对供应商记录和已收稿件。'),
    run.status === 'awaiting_host' && h('div', { className: 'rt-panel' },
      '请复制场次号，回到圆桌聊天，指定此面板场次并提交主持摘要。完成后可在这里查看报告。'),
    h('details', { open: approve }, h('summary', null, '本场提案'),
      h('div', { className: 'rt-stack' },
        row(h('strong', null, `调用上限 ${run.budget} 次`), note('确认码'), h('code', null, run.code)),
        run.seats.map((seat, i) => h('div', { key: seat }, `${letters[i]} · ${seat}`)),
        run.roles && Object.keys(run.roles).length > 0 && note(
          `核验 ${run.roles.verify} · 裁判 ${run.roles.judge} · 复查 ${run.roles.review}`),
        note(summary))),
    approve && h(Approval, { key: `${run.id}:${run.code}:${run.status}`, run, act, busy, error }),
    run.status === 'planned' && row(button('取消提案', () => act({ op: 'stop', id: run.id }), busy, 'ghost')),
    ['running', 'paused', 'awaiting_host'].includes(run.status) && h('div', { className: 'rt-between' },
      note('停止不会撤回已发送的材料。'),
      button('停止讨论', () => act({ op: 'stop', id: run.id }), busy, 'destructiveOutline', 'debug-stop')),
    h(Artifacts, { data, act, busy }))
}

function Artifacts({ data, act, busy }) {
  const { run, answers = [], report, export: draft } = data
  const groups = new Map()
  for (const answer of answers) {
    const match = /^R(\d+)-/.exec(answer.label)
    const group = match ? `第 ${match[1]} 轮` : '核验与评审'
    if (!groups.has(group)) groups.set(group, [])
    groups.get(group).push(answer)
  }
  const jobs = Object.entries(run.jobs || {})
  return h('div', { className: 'rt-stack' },
    report && h('section', null, title('讨论报告', copy(report, '复制全文')), textBlock(report)),
    run.status === 'done' && h('div', { className: 'rt-panel rt-stack' },
      draft ? title('DevLab 草案', copy(draft, '复制草案')) :
        title('下一步', button('导出 DevLab 草案', () => act({ op: 'export', id: run.id }), busy, 'outline', 'export')),
      note('仅生成待确认的需求草案，不创建任务、不授权实施。'), draft && textBlock(draft)),
    jobs.length > 0 && h('details', null, h('summary', null, '调用状态'),
      row(...jobs.map(([label, status]) => h('code', { key: label }, `${label} · ${status}`)))),
    answers.length > 0 && title('逐轮原稿', note(`已收 ${answers.length} 份`)),
    ...Array.from(groups, ([label, items]) => h('section', { key: label },
      h('h3', null, label),
      items.map(({ label, text }) => h('details', { key: label },
        h('summary', null, label), copy(text, '复制原稿'), textBlock(text))))))
}

const css = `
.rt-work{
  --rt-line:1px solid var(--ui-stroke-secondary);
  --rt-wash:color-mix(in srgb,var(--ui-accent) 9%,transparent);
  --rt-ring:color-mix(in srgb,var(--ui-accent) 65%,var(--ui-stroke-secondary));
  height:100%;overflow:auto;color:var(--ui-text-primary);container:rt/inline-size;
  font-size:14px;line-height:1.55;overflow-wrap:anywhere;accent-color:var(--ui-accent)
}
.rt-work .rt-wrap{max-width:1140px;margin:auto;padding:22px clamp(14px,3.4cqw,38px) 42px}
.rt-work .rt-grid{display:grid;grid-template-columns:clamp(205px,23cqw,260px) minmax(0,1fr);gap:clamp(20px,4cqw,42px)}
.rt-work header,.rt-work .rt-between,.rt-work .rt-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.rt-work header,.rt-work .rt-between{justify-content:space-between}
.rt-work header{margin-bottom:24px;padding-bottom:16px;border-bottom:var(--rt-line)}
.rt-work .rt-narrow{display:none}
.rt-work .rt-stack{display:flex;flex-direction:column;gap:17px;min-width:0}
.rt-work h1,.rt-work h2,.rt-work h3,.rt-work pre{margin:0}
.rt-work h1{font-size:23px;font-weight:650;letter-spacing:.04em}
.rt-work h2{font-size:15px;font-weight:600}
.rt-work h3,.rt-work summary{font-weight:550;font-size:13px}
.rt-work .rt-note{color:var(--ui-text-secondary);font-size:12px;line-height:1.6}
.rt-work .rt-chip{font-size:11px;padding:2px 8px;border-radius:20px;color:var(--ui-text-secondary);background:var(--ui-bg-quaternary)}
.rt-work .rt-chip:is([data-status=running],[data-status=awaiting_host],[data-status=planned]){background:var(--rt-wash);box-shadow:0 0 0 1px var(--rt-ring)}
.rt-work .rt-chip:is([data-status=uncertain],[data-status=failed]){color:var(--dt-destructive)}
.rt-work .rt-alert{padding:12px;border-inline-start:3px solid var(--ui-accent);background:var(--ui-bg-quaternary);margin-bottom:12px;user-select:text}
.rt-work aside{display:flex;flex-direction:column;gap:8px;align-self:start;max-height:72vh;overflow:auto;position:sticky;top:12px}
.rt-work aside>.rt-between{padding:0 5px 6px}
.rt-work .rt-history,.rt-work .rt-modes button,.rt-work .rt-rounds button{
  font:inherit;color:inherit;cursor:pointer;border:1px solid transparent;border-radius:8px;background:transparent;
  padding:11px 13px;text-align:left;display:flex;flex-direction:column;gap:5px;flex-shrink:0
}
.rt-work .rt-history{font-size:13px;width:100%}
.rt-work .rt-history .rt-note{font-size:11px;font-variant-numeric:tabular-nums}
.rt-work .rt-caption{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.rt-work .rt-modes{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px}
.rt-work .rt-modes button{border:var(--rt-line);font-size:16px}
.rt-work .rt-modes strong{font-weight:600}
.rt-work .rt-rounds{display:flex;gap:3px}
.rt-work .rt-rounds button{border:var(--rt-line);width:34px;align-items:center;padding:5px 0;border-radius:6px}
.rt-work button[aria-pressed]:not(:disabled):hover{background:var(--chrome-action-hover)}
.rt-work button[aria-pressed=true]{background:var(--rt-wash);border:1px solid var(--rt-ring)}
.rt-work button[aria-pressed]:focus-visible,.rt-work select:focus-visible,.rt-work summary:focus-visible{outline:2px solid var(--ui-accent);outline-offset:-2px}
.rt-work textarea{display:block;resize:vertical;width:100%;font:inherit;min-height:98px;padding:10px 12px;margin-top:7px}
.rt-work .rt-team,.rt-work details .rt-stack{gap:9px}
.rt-work .rt-seat{display:grid;grid-template-columns:24px minmax(86px,22%) minmax(0,1fr) 32px;gap:9px;align-items:center}
.rt-work .rt-seat strong{text-align:center;font-size:12px;color:var(--ui-text-secondary)}
.rt-work .rt-seat input{min-width:0;width:100%;font-size:13px}
.rt-work .rt-seat select{height:32px;padding:0 8px;font-size:13px;border:var(--rt-line);border-radius:5px;background:var(--ui-bg-quaternary);color:inherit;cursor:pointer}
.rt-work .rt-foot{padding-top:16px;border-top:var(--rt-line)}
.rt-work .rt-question{font-size:19px;white-space:pre-wrap;max-height:32vh;overflow:auto}
.rt-work .rt-progress progress{display:block;width:100%;height:6px;margin-top:8px}
.rt-work .rt-panel{border:var(--rt-line);border-radius:10px;padding:16px;background:var(--rt-wash);gap:12px}
.rt-work .rt-check{display:flex;align-items:flex-start;gap:9px;cursor:pointer;font-size:13px}
.rt-work input[type=checkbox]{flex:none;width:16px;height:16px;margin:2px 0 0;cursor:pointer;appearance:auto}
.rt-work details{border:var(--rt-line);padding:0 13px;border-radius:8px}
.rt-work details[open]{padding-bottom:12px}
.rt-work details+details,.rt-work h3+details{margin-top:7px}
.rt-work summary{cursor:pointer;display:list-item;padding:10px 0}
.rt-work summary::marker{color:var(--ui-text-secondary)}
.rt-work pre,.rt-work main{user-select:text;-webkit-user-select:text}
.rt-work pre{max-height:55vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;line-height:1.75;padding:12px 0}
.rt-work code{font-size:12px;background:var(--ui-bg-quaternary);border-radius:4px;padding:3px 5px}
@container rt (max-width:740px){
  .rt-work .rt-grid{grid-template-columns:minmax(0,1fr)}
  .rt-work .rt-narrow{display:inline-flex}
  .rt-work aside{position:static;max-height:36vh}
  .rt-work aside[data-open=false]{display:none}
  .rt-work header{margin-bottom:16px}
}
@container rt (max-width:465px){
  .rt-work .rt-wrap{padding:14px 12px 26px}
  .rt-work .rt-modes{gap:5px}
  .rt-work .rt-modes button{padding:8px;font-size:14px;gap:3px}
  .rt-work .rt-modes .rt-note{font-size:11px}
  .rt-work .rt-seat{grid-template-columns:18px 76px minmax(0,1fr) 30px;gap:4px}
  .rt-work .rt-seat select{padding:0 3px}
  .rt-work .rt-rounds button{width:30px}
  .rt-work .rt-panel{padding:12px}
}
`

export default {
  id: ID,
  name: '圆桌 · Roundtable',
  register(ctx) {
    const path = '/roundtable'
    ctx.register({ id: 'page', area: ROUTES_AREA, title: '圆桌', data: { path }, render: () => h(Page, { ctx }) })
    ctx.register({ id: 'nav', area: SIDEBAR_NAV_AREA, data: { path, label: '圆桌 · Roundtable', codicon: 'comment-discussion' } })
  }
}
