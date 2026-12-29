// Hermes 左侧的「圆桌」页：选模式、轮数，以及每个角色用哪个 AI。
// 只保存设置，不发起讨论；校验和存放都在共用核心里（discuss.py config）。
import { Button, host, PALETTE_AREA, ROUTES_AREA, SegmentedControl, SIDEBAR_NAV_AREA, useQuery } from '@hermes/plugin-sdk'
import { createElement as h, Fragment, useState } from 'react'

const ID = 'roundtable-settings' // 和插件目录、清单同名，后端接口按它找
const PATH = '/roundtable'
const CONFIG = '/config?profile=default' // 设置整台机器共用一份；写明默认的 Hermes，停在哪个智能体都能打开
const MODELS = '/models?profile=default'
const MODES = {
  lite: { label: 'Lite', text: '最快，不分角色。最后各位互相表态，由脚本统计共识。' },
  plus: { label: 'Plus', text: '分角色作答，再匿名互看、改稿。最后由和你聊天的 Hermes 整理共识与分歧，它自己不参加讨论。' },
  pro: { label: 'Pro', text: '最严谨，也最慢。每个说法都要写出处，由和你聊天的 Hermes 逐条核对原文；有争议再互相辩论，最后由一位裁判按证据下结论，并标明可信程度。' }
}
const LATER = { // 轮数下面的说明：只有 1 轮时，和多于 1 轮时
  lite: ['只有 1 轮：各自作答一次，不改稿，直接互相表态。', '第 1 轮各自作答，之后每轮互看并改稿。'],
  plus: ['只有 1 轮：各自作答一次，不互看也不改稿。', '第 1 轮各自作答，之后每轮互看并改稿。'],
  pro: ['只有 1 轮：各自作答，核对完证据就裁决，不互相辩论。', '这是上限，证据够了会提前裁决。第 1 轮各自作答，之后每轮只辩有争议的说法。']
}

const CSS = `
.rtc{height:100%;display:flex;flex-direction:column;container-type:inline-size;color:var(--foreground);font-size:14px;line-height:1.6;overflow-wrap:anywhere;--line:var(--ui-stroke-secondary,var(--border));--dim:var(--ui-text-tertiary,var(--muted-foreground))}
.rtc *{box-sizing:border-box}
.rtc .scroll{flex:1;min-height:0;overflow:auto;scrollbar-gutter:stable}
.rtc .wrap{max-width:760px;margin:auto;padding:clamp(16px,4.5cqw,40px) clamp(16px,4.5cqw,40px) 0}
.rtc h1{font-size:22px;font-weight:650;line-height:1.35;margin:0 0 4px}
.rtc h2{font-size:15px;font-weight:600;margin:0 0 8px}
.rtc p{margin:0}
.rtc .dim{color:var(--dim);font-size:13px}
.rtc section{padding:18px 0;border-top:1px solid var(--line)}
.rtc header{padding-bottom:18px}
.rtc [data-slot=segmented-control]{margin-bottom:8px}
.rtc [data-slot=segmented-control] button{min-height:34px;padding-inline:18px;font-size:13px}
.rtc .seat{display:grid;grid-template-columns:minmax(8em,10em) minmax(0,1fr) auto;gap:4px 10px;align-items:center;padding:8px 0}
.rtc .seat .dim{grid-column:1/-1}
.rtc select{appearance:auto;width:100%;min-width:0;min-height:38px;padding:7px 10px;font:inherit;color:inherit;background-color:transparent;border:1px solid var(--line);border-radius:7px;cursor:pointer}
.rtc select:hover{background-color:var(--ui-bg-tertiary,transparent)}
.rtc option,.rtc optgroup{color:CanvasText;background-color:Canvas}
.rtc select:focus-visible{outline:2px solid var(--ui-accent,currentColor);outline-offset:2px}
.rtc .add{margin:10px 0}
.rtc .foot{overflow:hidden;scrollbar-gutter:stable}
.rtc .foot .wrap{padding-top:0}
.rtc .bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 16px;padding:12px 0;border-top:1px solid var(--line)}
.rtc .foot p{flex:1;min-width:14em}
.rtc .bad{color:var(--ui-red,var(--destructive,currentColor))}
@container(max-width:520px){.rtc .seat{grid-template-columns:minmax(0,1fr) auto}.rtc .seat .model{grid-column:1/-1;grid-row:2}.rtc select,.rtc button,.rtc [data-slot=segmented-control] button{min-height:44px}.rtc .foot button{flex:1}}
`

/** 后端把原因写在 detail 里；浏览器版的错误带 body，原生版只有文字。 */
function reason(error) {
  try {
    const detail = JSON.parse(error.body || error.message.replace(/^\d+: /, '')).detail
    return typeof detail === 'string' ? detail : JSON.stringify(detail)
  } catch {
    return String(error?.message || error)
  }
}

/** 下一位默认用谁：先挑还没参加的厂商，再挑还没选过的型号。 */
function nextModel(groups, rows) {
  const used = rows.map(r => r.model)
  const absent = groups.filter(g => !used.some(m => m.startsWith(g.route + '/')))
  return [...absent, ...groups].flatMap(g => g.models).find(m => !used.includes(m.id))?.id
}

function suggestion(groups, roles) {
  const rows = []
  for (const { seat } of roles.slice(0, 3)) {
    const model = nextModel(groups, rows)
    if (model) rows.push({ seat, model })
  }
  return { mode: 'plus', rounds: 2, judge: '', review: '', rows }
}

/** 一场大约调用几次；Pro 会提前结束，所以是一个范围。算法和 pro.py 的 expected_calls 相同。 */
function expectedCalls({ mode, rounds, rows }, groups) {
  const n = rows.length
  if (mode !== 'pro') return n * rounds + (mode === 'lite' ? n : 0)
  const once = rows.filter(r => groups?.some(g => r.model.startsWith(g.route + '/') && g.opens_pages === false)).length + 1 // 拿不到网页原文的要先找来源，再加裁判
  return rounds > 1 ? `${once + n}–${once + n * rounds}` : once + n
}

const fromSaved = s => ({ mode: s.mode, rounds: s.rounds, judge: '', review: '', ...s.roles, rows: Object.entries(s.seats).map(([seat, model]) => ({ seat, model })) })
const lineup = rows => Object.fromEntries(rows.map(r => [r.seat, r.model]).sort())
/** 草稿里真正和 base 不同的项；改回原样的不算修改。 */
const changes = (draft, base) => Object.fromEntries(Object.entries(draft).filter(([name, value]) =>
  name === 'rows' ? JSON.stringify(lineup(value)) !== JSON.stringify(lineup(base.rows)) : value !== base[name]))
/** 后端的格式：rows 写成 {席位: 型号}；没写的项，后端沿用已保存的。 */
const toBody = ({ rows, ...rest }) => (rows ? { ...rest, seats: lineup(rows) } : rest)

function ModelSelect({ label, value, groups, taken = [], auto, onChange }) {
  const known = groups?.some(g => g.models.some(m => m.id === value))
  return h('select', { className: 'model', 'aria-label': label, value, onChange: e => onChange(e.target.value) },
    auto && h('option', { value: '' }, auto),
    value && !known && h('option', { value }, groups ? `${value}（不在可选列表里）` : value),
    groups?.filter(g => g.models.length).map(g => h('optgroup', { key: g.route, label: g.label },
      g.models.map(m => h('option', { key: m.id, value: m.id, disabled: m.id !== value && taken.includes(m.id) }, m.note)))))
}

function Page({ ctx }) {
  // 设置也可能在聊天里改，所以每次打开和切回窗口都重新读
  const config = useQuery({ queryKey: [ID, 'config'], queryFn: () => ctx.rest(CONFIG), staleTime: 0, refetchOnMount: 'always', refetchOnWindowFocus: 'always', retry: 1 })
  const models = useQuery({ queryKey: [ID, 'models'], queryFn: () => ctx.rest(MODELS, { timeoutMs: 60000 }), staleTime: 60000, refetchOnWindowFocus: true, retry: 1 })
  const [draft, setDraft] = useState({}) // 只记改过的几项，其余跟着最新的设置走
  const [saving, setSaving] = useState(false)
  const [result, setResult] = useState(null)

  const { saved, roles: plusRoles, pro_roles: proRoles, min_seats: min, max_rounds: maxRounds } = config.data || {}
  const groups = models.data
  const base = saved ? fromSaved(saved) : groups && plusRoles ? suggestion(groups, plusRoles) : null
  const view = base && { ...base, ...draft }
  const head = h('header', null, h('h1', null, '圆桌'),
    h('p', { className: 'dim' }, '保存后，在默认的 Hermes 里说“开个圆桌，问题是……”，就会按这里的设置开始。想临时换模式，用 /roundtable-lite、/roundtable-plus 或 /roundtable-pro，后面接问题，可以附上材料。'))

  const scroll = (...children) => h('div', { className: 'scroll' }, h('div', { className: 'wrap' }, head, ...children))

  if (!view) {
    const error = config.error || models.error
    return scroll(error
      ? h('section', { role: 'alert' }, h('p', { className: 'bad' }, `读不到圆桌设置：${reason(error)}`),
        h(Button, { className: 'add', type: 'button', variant: 'outline', onClick: () => { void config.refetch(); void models.refetch() } }, '重试'))
      : h('section', { role: 'status' }, '正在读取…'))
  }

  const { mode, rounds, rows, judge, review } = view
  const pro = mode === 'pro'
  const named = mode !== 'lite' // Lite 不分角色
  const roles = pro ? proRoles : plusRoles
  const edit = patch => {
    setDraft(changes({ ...draft, ...patch }, base))
    setResult(null)
  }
  const setRow = (i, patch) => edit({ rows: rows.map((r, j) => (j === i ? { ...r, ...patch } : r)) })
  // 选了别人正在担任的角色，就两人对调
  const setRole = (i, seat) => edit({ rows: rows.map((r, j) => (j === i ? { ...r, seat } : r.seat === seat ? { ...r, seat: rows[i].seat } : r)) })
  const free = roles.find(role => !rows.some(r => r.seat === role.seat))
  const next = groups && nextModel(groups, rows)
  const calls = expectedCalls(view, groups)
  // 保存过就只提交改过的项：别的项可能刚在聊天里改过，页面上的旧值不能盖上去
  const pending = saved ? changes(draft, base) : view
  const changed = Object.keys(pending).length > 0
  const gaps = groups?.filter(g => g.unavailable).map(g => `${g.label}：${g.unavailable}`)

  async function save() {
    setSaving(true)
    setResult(null)
    try {
      await ctx.rest(CONFIG, { method: 'POST', body: toBody(pending) })
      await config.refetch()
      setDraft({})
      setResult({ text: '已保存，下一场圆桌开始生效。' })
    } catch (error) {
      setResult({ bad: true, text: `没有保存：${reason(error)}` })
    } finally {
      setSaving(false)
    }
  }

  const status = result?.text || (!saved ? '还没有保存过，上面是建议。' : changed ? '有修改还没保存。' : '')
  return h(Fragment, null, scroll(
    h('section', null, h('h2', null, '模式'),
      h(SegmentedControl, { value: mode, onChange: id => edit({ mode: id }), options: Object.entries(MODES).map(([id, { label }]) => ({ id, label })) }),
      h('p', { className: 'dim' }, MODES[mode].text)),
    h('section', null, h('h2', null, pro ? '最多几轮' : '轮数'),
      h(SegmentedControl, { value: String(rounds), onChange: id => edit({ rounds: Number(id) }),
        options: Array.from({ length: maxRounds }, (_, i) => ({ id: String(i + 1), label: String(i + 1) })) }),
      h('p', { className: 'dim' }, LATER[mode][rounds > 1 ? 1 : 0])),
    h('section', null, h('h2', null, `${named ? '角色和 AI' : '讨论者'}（${rows.length} 位，最多 ${roles.length} 位）`),
      rows.map((row, i) => {
        const role = roles.find(r => r.seat === row.seat)
        const who = named ? role.name : `讨论者 ${i + 1}`
        return h('div', { className: 'seat', key: i, 'data-seat': row.seat },
          named
            ? h('select', { 'aria-label': `第 ${i + 1} 位的角色`, value: row.seat, onChange: e => setRole(i, e.target.value) },
              roles.map(r => h('option', { key: r.seat, value: r.seat }, r.name)))
            : h('span', null, who),
          h(ModelSelect, { label: `${who}用的 AI`, value: row.model, groups, taken: rows.map(r => r.model), onChange: model => setRow(i, { model }) }),
          h(Button, { type: 'button', variant: 'ghost', size: 'sm', 'aria-label': `移除${who}`, disabled: rows.length <= min,
            onClick: () => edit({ rows: rows.filter((_, j) => j !== i) }) }, '移除'),
          named && h('p', { className: 'dim' }, role.brief))
      }),
      h(Button, { className: 'add', type: 'button', variant: 'outline', size: 'lg', disabled: !free || !next,
        onClick: () => edit({ rows: [...rows, { seat: free.seat, model: next }] }) }, '＋ 新增讨论者'),
      models.isError && h('p', { className: 'bad', role: 'alert' }, `读不到本机型号：${reason(models.error)}`),
      !groups && !models.isError && h('p', { className: 'dim', role: 'status' }, '正在读取本机可用的型号…'),
      gaps?.length > 0 && h('p', { className: 'dim' }, `暂时不可用：${gaps.join('；')}`)),
    pro && h('section', null, h('h2', null, '裁判和终稿复查'),
      h('div', { className: 'seat', 'data-role': 'judge' }, h('span', null, '裁判'),
        h(ModelSelect, { label: '裁判用的 AI', value: judge, groups, auto: '自动（优先选没参加讨论的厂商）', onChange: model => edit({ judge: model }) }),
        h('p', { className: 'dim' }, '只看匿名材料，按证据下结论。最好选没参加讨论的厂商：裁判选中自家的方案时，结论的可信程度可能要降一档。')),
      h('div', { className: 'seat', 'data-role': 'review' }, h('span', null, '终稿复查'),
        h(ModelSelect, { label: '终稿复查用的 AI', value: review, groups, auto: '和裁判相同', onChange: model => edit({ review: model }) }),
        h('p', { className: 'dim' }, '只在要交付成品（例如文稿、方案）时用，检查合并后的终稿有没有遗漏和错误。')))),
  h('div', { className: 'foot' }, h('div', { className: 'wrap' }, h('div', { className: 'bar' },
    h('p', { className: result?.bad ? 'bad' : 'dim', role: result?.bad ? 'alert' : 'status' }, result?.bad ? status : `${status}每场预计调用 ${calls} 次，${pro ? '补充核验、失败重试和 Hermes 自己的用量另计' : '失败重试另计'}。`),
    h(Button, { type: 'button', size: 'lg', disabled: saving || !changed, onClick: save }, saving ? '正在保存…' : '保存')))))
}

export default {
  id: ID,
  name: '圆桌',
  description: '选圆桌的模式、轮数，以及每个角色（包括 Pro 的裁判）用哪个 AI。只保存设置，不调用模型。',
  register(ctx) {
    ctx.register({ id: 'page', area: ROUTES_AREA, title: '圆桌', data: { path: PATH }, render: () => h('div', { className: 'rtc' }, h('style', null, CSS), h(Page, { ctx })) })
    ctx.register({ id: 'nav', area: SIDEBAR_NAV_AREA, order: 43, data: { path: PATH, label: '圆桌', codicon: 'organization' } })
    ctx.register({ id: 'open', area: PALETTE_AREA, data: { id: `${ID}.open`, label: '圆桌设置', keywords: ['圆桌', 'roundtable', '讨论', '角色', '轮数', '模型'], run: () => host.navigate(PATH) } })
  }
}
