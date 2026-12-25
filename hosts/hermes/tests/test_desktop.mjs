// Offline renderer: a small React/Query double, no browser or package installation.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

const file = new URL('../desktop/plugin.js', import.meta.url)
const models = { codex: 'gpt-6.2-sol', claude: 'claude-sonnet-5-5', agy: 'gemini-4-neon-medium' }
const seats = Object.entries(models).map(([p, m]) => `${p}/${m}`)
const run = { id: 'ab'.repeat(16), code: 'fe'.repeat(8), mode: 'plus', question: '如何度量？',
  created: '2026-01-01T00:00:00Z', rounds: 2, budget: 6, seats, status: 'planned', progress: '等待批准' }
const list = { ok: true, models, runs: [run] }
const atom = value => ({ value, get() { return this.value } })
const text = n => Array.isArray(n) ? n.map(text).join('') : n?.props ? text(n.props.children) : String(n ?? '')

function mount(reply, profile = 'default') {
  assert.ok(existsSync(file), 'missing desktop plugin')
  const state = { profile: atom(profile), focusedSessionOwner: atom({ profile, connectionId: 'local' }),
    focusedStoredSessionId: atom('session-1'), focusedSessionId: atom('live-1') }
  const calls = [], queries = new Map(), pending = new Set(), slots = new Map(), areas = {}
  const queryClient = {
    cancelQueries: async () => {},
    setQueryData: (key, data) => queries.set(JSON.stringify(key), { data })
  }
  function useQuery(options) {
    const key = JSON.stringify(options.queryKey)
    const entry = queries.get(key) ?? {}
    const refetch = () => {
      entry.isFetching = true
      const task = options.queryFn().then(data => Object.assign(entry, { data, error: null }),
        error => Object.assign(entry, { error })).finally(() => { entry.isFetching = false; pending.delete(task) })
      pending.add(task)
      return task
    }
    if (!queries.has(key) && options.enabled !== false) { queries.set(key, entry); refetch() }
    Object.assign(entry, { options, refetch })
    return { ...entry, isLoading: entry.isFetching && !entry.data, isError: !!entry.error }
  }
  let hooks, i, nodes
  function useState(initial) {
    const ref = hooks, slot = i++
    if (!(slot in ref)) ref[slot] = typeof initial === 'function' ? initial() : initial
    return [ref[slot], v => { ref[slot] = typeof v === 'function' ? v(ref[slot]) : v }]
  }
  const modules = {
    react: { useState, useRef: v => useState(() => ({ current: v }))[0],
      createElement: (type, props, ...children) => ({ type, props: { ...props, children } }) },
    '@hermes/plugin-sdk': { host: { state }, ROUTES_AREA: 'routes', SIDEBAR_NAV_AREA: 'sidebar.nav',
      useValue: a => a.get(), useQuery, useQueryClient: () => queryClient,
      Button: 'button', Textarea: 'textarea', Input: 'input', Codicon: 'i', CopyButton: 'copy' }
  }
  const source = readFileSync(file, 'utf8').replace(/import\s*\{([^}]*)\}\s*from\s*'([^']+)'/g,
    (_, names, path) => `const {${names.replace(/\s+as\s+/g, ':')}} = modules['${path}']`)
    .replace('export default', 'plugin =')
  const box = { modules }
  vm.runInNewContext(source, box)
  assert.equal(box.plugin.id, 'roundtable')
  box.plugin.register({ register: c => { areas[c.area] = c }, async rest(path, opts) {
    assert.equal(path, '/rpc'); assert.equal(opts.method, 'POST')
    const body = JSON.parse(JSON.stringify(opts.body))
    calls.push(body)
    return reply(body)
  } })
  const render = () => {
    nodes = []
    const visited = new Set()
    function visit(n, key) {
      if (Array.isArray(n)) return n.forEach((v, index) => visit(v, `${key}.${index}`))
      if (!n?.props) return
      if (typeof n.type === 'function') {
        const k = `${key}.${n.type.name}.${n.props.key ?? ''}`
        visited.add(k); hooks = slots.get(k) ?? []; i = 0; slots.set(k, hooks)
        return visit(n.type(n.props), k)
      }
      if (n.type !== 'style') nodes.push(n)
      visit(n.props.children, key)
    }
    visit(areas.routes.render(), 'page')
    for (const k of slots.keys()) if (!visited.has(k)) slots.delete(k)
  }
  const settle = async () => {
    render()
    while (pending.size) { await Promise.all(pending); render() }
  }
  const find = (tag, label) => nodes.find(n => n.type === tag &&
    (n.props['aria-label'] === label || text(n) === label))?.props
  const button = label => find('button', label)
  const click = async label => {
    const b = button(label); assert.ok(b && !b.disabled, `missing or disabled: ${label}`)
    await b.onClick({ isTrusted: true }); await settle()
  }
  return { calls, state, areas, queries, settle, render, find, button, click,
    all: type => nodes.filter(x => x.type === type).map(x => x.props),
    text: () => nodes.flatMap(n => n.props.children.filter(c => typeof c === 'string')).join('\n') }
}

test('scoped route loads only real history, never dispatches a worker', async () => {
  const ui = mount(() => list)
  assert.equal(ui.areas.routes.data.path, '/roundtable')
  assert.equal(ui.areas['sidebar.nav'].data.path, '/roundtable')
  await ui.settle()
  assert.deepEqual(ui.calls, [{ op: 'list' }])
  assert.match(ui.text(), /如何度量/)
  const restricted = mount(() => list, 'other')
  await restricted.settle()
  assert.deepEqual(restricted.calls, [])
  assert.doesNotMatch(restricted.text(), /如何度量/)
})

function change(ui, type, label, value) {
  const input = ui.find(type, label)
  assert.ok(input, `missing: ${label}`)
  input.onChange({ isTrusted: true, target: { value, checked: value } })
  ui.render()
}

test('configure modes, seats and rounds; proposal is not approval', async () => {
  const ui = mount(body => body.op === 'list' ? list : { ok: true, summary: '授权范围说明',
    run: { ...run, ...body, budget: 9 } })
  await ui.settle()
  assert.equal(ui.button('生成提案')?.disabled, true)
  for (const label of ['Lite', 'Plus', 'Pro']) await ui.click(label)
  await ui.click('3 轮')
  change(ui, 'textarea', '讨论问题', '哪种更好？')
  change(ui, 'textarea', '讨论材料', '资料一')
  await ui.click('添加席位')
  assert.equal(ui.button('生成提案').disabled, true)
  change(ui, 'input', 'D 席型号', 'alternative')
  await ui.click('移除 D 席')
  await ui.click('移除 C 席')
  change(ui, 'select', 'B 席供应商', 'agy')
  change(ui, 'input', 'B 席型号', 'test-v2')
  await ui.click('生成提案')
  assert.deepEqual(ui.calls.filter(x => x.op !== 'list'), [{ op: 'plan', mode: 'pro',
    rounds: 3, question: '哪种更好？', evidence: '资料一', seats: [seats[0], 'agy/test-v2'] }])
  assert.match(ui.text(), /授权范围说明/)
  assert.match(ui.text(), /资料一/)
  assert.match(ui.text(), new RegExp(run.code))
  assert.match(ui.text(), /9 次/)
})

test('open an existing run, then discard the form on profile or session change', async () => {
  const ui = mount(body => body.op === 'list' ? list : { ok: true, run })
  await ui.settle()
  await ui.click('查看：' + run.question)
  assert.deepEqual(ui.calls.at(-1), { op: 'show', id: run.id })
  assert.match(ui.text(), /等待批准/)
  await ui.click('新建讨论')
  change(ui, 'textarea', '讨论问题', '不应串场')
  const stale = ui.button('生成提案').onClick
  ui.state.focusedStoredSessionId.value = 'session-2'
  await stale({ isTrusted: true })
  await ui.settle()
  assert.equal(ui.find('textarea', '讨论问题').value, '')
  assert.equal(ui.calls.some(x => x.op === 'plan'), false)
  ui.state.focusedSessionOwner.value = null
  await ui.settle()
  assert.doesNotMatch(ui.text(), /如何度量/)
})

async function opened(status, request, extra = {}) {
  const detail = { ...run, status, ...extra }
  const ui = mount(body => body.op === 'list' ? { ...list, runs: [detail] }
    : body.op === 'show' ? { ok: true, run: detail, answers: extra.answers || [], report: extra.report }
    : request(body))
  await ui.settle()
  await ui.click('查看：' + run.question)
  return ui
}

for (const [status, label, op] of [['planned', '确认启动', 'start'], ['paused', '确认恢复', 'resume']]) {
  test(`${op} requires two fresh explicit checks and one user click; never auto-retry`, async () => {
    let finish
    const ui = await opened(status, () => new Promise(resolve => { finish = resolve }))
    assert.equal(ui.button(label)?.disabled, true)
    assert.match(ui.text(), /材料.*外发/)
    assert.match(ui.text(), /关闭.*套餐外/)
    change(ui, 'input', '同意本场材料外发', true)
    assert.equal(ui.button(label).disabled, true)
    change(ui, 'input', '确认已关闭套餐外消费', true)
    const launch = ui.button(label)
    assert.equal(!!launch.disabled, false)
    await launch.onClick({ isTrusted: false })
    assert.deepEqual(ui.calls.map(x => x.op), ['list', 'show'])
    const first = launch.onClick({ isTrusted: true })
    await launch.onClick({ isTrusted: true })
    assert.deepEqual(ui.calls.filter(x => x.op === op), [{op, id: run.id, code: run.code, consent: true}])
    finish({ ok: false, error: '启动状态不明' })
    await first; await ui.settle()
    assert.match(ui.text(), /启动状态不明/)
    await ui.click('刷新')
    assert.equal(ui.button(label).disabled, true)
    assert.equal(ui.calls.filter(x => x.op === op).length, 1)
  })
}

test('only a running discussion polls rapidly; stop uses its exact id', async () => {
  const ui = await opened('running', () => ({ ok: true, run: { ...run, status: 'stopped', progress: '停止；保留已收稿件' } }),
    { progress: '正在读取 R1-B', calls: 2, jobs: { 'R1-A': 'ok', 'R1-B': 'sent' } })
  assert.match(ui.text(), /正在读取 R1-B/)
  assert.match(ui.text(), /2 \/ 6/)
  const query = Array.from(ui.queries.values()).find(q => q.data?.run)
  assert.equal(query.options.refetchInterval({ state: query }), 5000)
  assert.equal(query.options.retry, false)
  await ui.click('停止讨论')
  assert.deepEqual(ui.calls.find(x => x.op === 'stop'), { op: 'stop', id: run.id })
  assert.match(ui.text(), /停止；保留已收稿件/)
  assert.equal(ui.button('确认恢复'), undefined)
})

test('unknown outcomes are never replayable; waiting for host directs to chat', async () => {
  const uncertain = await opened('uncertain')
  assert.match(uncertain.text(), /不.*重发/)
  assert.equal(uncertain.button('确认恢复'), undefined)
  const waiting = await opened('awaiting_host')
  assert.match(waiting.text(), /圆桌聊天.*主持摘要/)
  assert.equal(waiting.button('导出 DevLab 草案'), undefined)
  assert.ok(waiting.all('copy').some(c => c.text === run.id))
})

test('plain-text round answers, report and DevLab draft are server artifacts only', async () => {
  const answers = [{label:'R1-A', text:'<img src=x onerror=alert(1)>'},
    {label:'R2-B', text:'第二轮意见'}, {label:'REVIEW', text:'复核意见'}]
  const report = '原始全文\n## 报告'
  const ui = await opened('done', () => ({ok:true, run:{ ...run, status:'done' }, answers, report,
    export:'供确认的需求草案'}), { answers, report })
  assert.equal(ui.calls.some(x => x.op === 'export'), false)
  assert.match(ui.text(), /第 1 轮/)
  assert.match(ui.text(), /第 2 轮/)
  for (const item of answers) assert.ok(ui.text().includes(item.text))
  assert.equal(ui.all('img').length, 0)
  assert.ok(ui.all('pre').every(p => !p.dangerouslySetInnerHTML))
  assert.ok(ui.all('copy').some(c => c.text === report))
  await ui.click('导出 DevLab 草案')
  assert.deepEqual(ui.calls.filter(x => x.op === 'export'), [{ op: 'export', id: run.id }])
  assert.ok(ui.all('copy').some(c => c.text === '供确认的需求草案'))
})

test('read failures never expose stale data or generate a synthetic success', async () => {
  const ui = mount(() => { throw new Error('/private/server/path') })
  await ui.settle()
  assert.match(ui.text(), /登录.*插件/)
  assert.doesNotMatch(ui.text(), /private|已完成/)
  assert.equal(ui.button('确认启动'), undefined)
  assert.deepEqual(ui.calls, [{ op: 'list' }])
})

test('failed history refresh hides cached details and drops approvals until reauthenticated', async () => {
  let allowed = true
  const ui = mount(body => {
    if (!allowed && body.op === 'list') throw new Error('unauthorized')
    return body.op === 'list' ? list : { ok: true, run }
  })
  await ui.settle()
  await ui.click('查看：' + run.question)
  change(ui, 'input', '同意本场材料外发', true)
  change(ui, 'input', '确认已关闭套餐外消费', true)
  allowed = false
  await ui.click('刷新')
  assert.doesNotMatch(ui.text(), /如何度量/)
  assert.equal(ui.button('确认启动'), undefined)
  allowed = true
  await ui.click('刷新')
  assert.equal(ui.button('确认启动').disabled, true)
})

test('Lite follows controller defaults; switching mode preserves edited choices', async () => {
  const ui = mount(() => list)
  await ui.settle()
  await ui.click('Lite')
  assert.equal(ui.all('select').length, 2)
  assert.equal(ui.button('1 轮')['aria-pressed'], true)
  await ui.click('4 轮')
  change(ui, 'input', 'B 席型号', 'custom')
  await ui.click('Pro')
  assert.equal(ui.button('4 轮')['aria-pressed'], true)
  assert.equal(ui.find('input', 'B 席型号').value, 'custom')
})

test('approve only with visible materials; an unapproved proposal can be cancelled locally', async () => {
  const ui = await opened('planned', () => ({ ok: true, run: { ...run, status: 'stopped' } }),
    { evidence: '本场收到的原始材料' })
  assert.ok(ui.all('details').some(d => d.open && text(d.children).includes('本场收到的原始材料')))
  await ui.click('取消提案')
  assert.deepEqual(ui.calls.filter(c => !['show', 'list'].includes(c.op)), [{op: 'stop', id: run.id}])
})
