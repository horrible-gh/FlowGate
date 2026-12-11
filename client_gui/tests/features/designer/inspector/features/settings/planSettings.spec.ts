import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h, type PropType } from 'vue'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import { provideCardSettings } from '@/features/designer/inspector/features/settings/useCardSettings'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import { INSPECTOR_HOST } from '@/features/designer/inspector/inspectorHost'
import { inspectorSettingsKind, toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages, selectionOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const PROJECT = 'flowgate'
const FLOW = 'flowgate.plan'
const NODE = 'gn_wp'
const WP_DOC = 'flowgate.plan.wp-WP'
const SETTINGS_PATH = `/api/v1/flows/${FLOW}/nodes/${NODE}/settings`
const READ_ROUTE = 'GET /api/v1/flows/:flow/nodes/:node/settings'
const WRITE_ROUTE = 'PATCH /api/v1/flows/:flow/nodes/:node/settings'
const CHOICES_ROUTE = 'GET /api/v1/ai-invoke/providers'
const REPEAT = [-1, 0, 1, 2, 3]
type FieldDef = readonly [name: string, defaultValue: unknown, choices: readonly unknown[] | null]
/** The plan card fields the server keeps (and every card's hold). */
const PLAN_FIELDS: readonly FieldDef[] = [
  ['pre_instruction_auto', false, [true, false]],
  ['run_ai', null, null],
  ['restart', 0, REPEAT],
  ['review_ai', null, null],
  ['review_count', 0, REPEAT],
  ['time_limit_sec', 14400, null],
  ['review_basis', 'type', ['type', 'last']],
  ['hold', false, [true, false]],
]
const CHOICES = {
  providers: [{ id: 'aip_opus', name: 'Claude Opus 5' }, { id: 'aip_sol', name: 'GPT-5.6 Sol' }],
  execution_policy: { repeat_count_max: 3 },
}

let stored: Record<string, unknown> = {}
let locked = false
let refusal: Reply | null = null
let failRead = false

const refusedBody = (code: string) => ({ ok: false, error: { code, message: code, params: {} } })
const invalidBody = (reason: string, field = 'value') => ({
  ok: false,
  error: { code: 'invalid_request', message: 'invalid', params: { errors: [{ field, reason }] } },
})

function answer() {
  return {
    ok: true,
    flow_id: FLOW,
    node_key: NODE,
    card_kind: 'plan',
    locked,
    fields: Object.fromEntries(PLAN_FIELDS.map(([name, def, choices]) => [name, { value: name in stored ? stored[name] : def, stored: name in stored, default: def, choices }])),
  }
}

function read(request: RecordedRequest): Reply {
  if (request.path !== SETTINGS_PATH) return httpError(404, refusedBody('node_not_found'))
  if (failRead) {
    failRead = false
    return httpError(403, refusedBody('forbidden'))
  }
  return apiFake.ok(answer())
}

function write(request: RecordedRequest): Reply {
  const { field: name, value } = request.body as { field: string; value: unknown }
  if (refusal) {
    const reply = refusal
    refusal = null
    return reply
  }
  if (locked) return httpError(409, refusedBody('node_settings_locked'))
  if (!PLAN_FIELDS.some(([known]) => known === name)) return httpError(422, invalidBody('not_a_setting_of_this_card', 'field'))
  if (name === 'pre_instruction_auto' && value !== null && typeof value !== 'boolean') return httpError(422, invalidBody('not_a_boolean'))
  if (value === null) delete stored[name]
  else stored[name] = value
  return apiFake.ok(answer())
}

const line = (slot: string, docType: string, docId: string): FlowGraphCardDocument => ({ slot, docType, author: 'human', docId, title: `카드 · ${slot}`, status: 'open', docReviewStatus: null })

const WP_CARD: FlowGraphNode = {
  id: NODE,
  kind: 'plan',
  title: '작업계획',
  state: 'draft',
  docType: 'WP',
  x: 0,
  y: 0,
  definition: { nodeType: 'document', docType: 'WP', paletteItemId: null, label: '작업계획', assignee: null, rootBound: false },
  document: { docId: WP_DOC, typeCode: 'WP', seq: 6, title: '작업계획', docReviewStatus: null, status: 'open', supersedes: [] },
  cardDocuments: [line('plan', 'WP', WP_DOC)],
  slot: null,
  nodeRun: null,
}

const GRAPH: FlowGraph = { flowId: FLOW, nodes: [WP_CARD], edges: [], ownership: 'graph', viewMode: 'draft', draft: null }

const targetWith = (fields: Partial<InspectorTarget> = {}): InspectorTarget => ({ ...toInspectorTarget({ projectId: PROJECT, graph: GRAPH, node: WP_CARD })!, ...fields })

/** The settings tab and the AI tab of one card side by side, with the card settings provided as the Inspector does. */
const SettingsPanels = defineComponent({
  props: { target: { type: Object as PropType<InspectorTarget>, required: true } },
  setup(props) {
    provideCardSettings(() => props.target.nodeType !== null && inspectorSettingsKind(props.target) !== 'test' ? props.target : null)
    return () => h('div', [h(SettingsTab, { target: props.target }), ...(props.target.nodeType !== null ? [h(SettingsTab, { target: props.target, panel: 'ai' })] : [])])
  },
})

type W = VueWrapper<any>
type Locale = 'ko' | 'en' | 'ja'

async function mountTab(target: InspectorTarget = targetWith(), locale: Locale = 'ko') {
  const { wrapper } = await mountApp(SettingsPanels, {
    props: { target },
    locale,
    provide: { [INSPECTOR_HOST as symbol]: { request: () => undefined } },
  })
  await settle(3)
  return wrapper as W
}

const toggle = (w: W) => w.get('[data-test="settings-pre-instruction-switch"]')
const isOn = (w: W) => toggle(w).attributes('aria-checked') === 'true'
const select = (w: W, field: string) => w.get(`select[data-test="inspector-run-settings-${field}"]`)
const shownOf = (w: W, field: string) => select(w, field).findAll('option').find((option) => (option.element as HTMLOptionElement).selected)?.text()
const rowLabels = (w: W) => w.findAll('[data-test="inspector-control-row"]').map((row) => row.attributes('data-label'))
const failureOf = (w: W, field: string) => {
  const icon = w.find(`[data-test="inspector-failure-icon"][data-field="${field}"]`)
  return icon.exists() ? (icon.attributes('title') ?? null) : null
}
const patches = () => apiFake.requests
  .filter((request) => request.method === 'PATCH')
  .map((request) => { const body = request.body as { field: string; value: unknown }; return [body.field, body.value] })
const reads = () => apiFake.requests.filter((request) => request.method === 'GET' && request.path === SETTINGS_PATH)
/** Every request that is not a card settings read or write, nor the AI choices read. */
const otherRequests = () => apiFake.requests.filter((request) => request.path !== SETTINGS_PATH && request.path !== '/api/v1/ai-invoke/providers')

async function flip(w: W) {
  await toggle(w).trigger('click')
  await settle(3)
}
async function pick(w: W, field: string, value: string) {
  await select(w, field).setValue(value)
  await settle(3)
}
async function openAdvanced(w: W) {
  await w.get('[data-test="inspector-run-settings-advanced"]').trigger('click')
  await settle(3)
}

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
  stored = {}
  locked = false
  refusal = null
  failRead = false
  apiFake.on(READ_ROUTE, read)
  apiFake.on(WRITE_ROUTE, write)
  apiFake.on(CHOICES_ROUTE, apiFake.ok(CHOICES))
})

describe('the plan card settings form', () => {
  it('a graph plan card is the plan settings kind, and a v0.1 plan node has no settings', () => {
    expect(inspectorSettingsKind(targetWith())).toBe('plan')
    expect(inspectorSettingsKind({ ...targetWith(), nodeType: null, cardDocType: null, slot: null })).toBeNull()
  })

  it('the pre-instruction switch comes first, then the run rows, and the advanced rows sit behind their button', async () => {
    const w = await mountTab()
    expect(w.get('[data-test="inspector-settings"]').attributes('data-kind')).toBe('plan')
    const lineOf = w.get('[data-test="settings-pre-instruction"]')
    const children = [...lineOf.get('.inspector-settings-switch').element.children]
    expect(children[0].getAttribute('role')).toBe('switch')
    expect(children[1].textContent).toBe('AI 사전 지시서 작성')
    expect(w.get('[data-test="settings-pre-instruction-label"]').attributes('title')).toBe(
      '카드에만 저장 · 자동 작성은 아직 연결되지 않음 · 꺼도 단계의 사전 지시서는 지워지지 않음',
    )
    expect(isOn(w)).toBe(false)
    // No instruction / instruction AI rows on a plan card.
    expect(w.find('[data-test="settings-instruction"]').exists()).toBe(false)
    expect(w.find('[data-test="settings-instruction-ai"]').exists()).toBe(false)
    expect(rowLabels(w)).toEqual(['작업 AI', '재시작', '검수 AI', '검수 횟수'])
    expect(w.get('[data-test="inspector-run-settings"]').attributes('data-layout')).toBe('run')
    await openAdvanced(w)
    expect(rowLabels(w)).toEqual(['작업 AI', '재시작', '검수 AI', '검수 횟수', '실행 제한 시간', '검수 기준'])
    expect(shownOf(w, 'run_ai')).toBe('담당 AI')
    expect(shownOf(w, 'review_ai')).toBe('기본 검수 AI')
    expect((w.get('[data-test="inspector-run-settings-time_limit_sec-amount"]').element as HTMLInputElement).value).toBe('4')
    expect((w.get('[data-test="inspector-run-settings-time_limit_sec-unit"]').element as HTMLSelectElement).value).toBe('hour')
    expect(shownOf(w, 'review_basis')).toBe('문서 타입 기본')
    // The run settings block and the switch are the shared Select and Toggle parts, not a copied drawing.
    expect(toggle(w).classes()).toContain('ui-toggle')
    expect(select(w, 'run_ai').classes()).toContain('ui-select')
  })

  it('the labels follow the English and Japanese locales', async () => {
    let w = await mountTab(targetWith(), 'en')
    expect(w.get('[data-test="settings-pre-instruction-label"]').text()).toBe('Write AI pre-instructions')
    expect(rowLabels(w)[0]).toBe('Work AI')
    w.unmount()
    w = await mountTab(targetWith(), 'ja')
    expect(w.get('[data-test="settings-pre-instruction-label"]').text()).toBe('AI事前指示書の作成')
    expect(rowLabels(w)[0]).toBe('作業AI')
  })

  it('the review count label says that a person-written plan is reviewed once per submission', async () => {
    const w = await mountTab()
    const label = (name: string) =>
      w.findAll('[data-test="inspector-control-row"]').find((row) => row.attributes('data-label') === name)!.get('.inspector-control-label')
    expect(label('검수 횟수').attributes('title')).toBe('사람이 쓴 작업 계획은 제출마다 검수 1회 · 1회 이상과 통과할 때까지가 같게 동작')
    expect(label('재시작').attributes('title')).toBeUndefined()
  })
})

describe('the pre-instruction switch is a card setting', () => {
  it('on: one PATCH of true, shown as answered and read again; off: one PATCH of false, and no other request', async () => {
    let w = await mountTab()
    await flip(w)
    expect(patches()).toEqual([['pre_instruction_auto', true]])
    expect(isOn(w)).toBe(true)
    expect(stored).toEqual({ pre_instruction_auto: true })
    w.unmount()
    w = await mountTab()
    expect(reads()).toHaveLength(2)
    expect(isOn(w)).toBe(true)
    await flip(w)
    expect(patches()).toEqual([
      ['pre_instruction_auto', true],
      ['pre_instruction_auto', false],
    ])
    expect(isOn(w)).toBe(false)
    expect(stored).toEqual({ pre_instruction_auto: false })
    // Off changes the card's setting only: nothing went to the plan document (no work-plan GET / PUT) or anywhere else.
    expect(otherRequests()).toEqual([])
  })

  it('a refused change (422 not_a_boolean, 409 locked) is the red ! beside the switch; the shown value stays the server’s', async () => {
    const w = await mountTab()
    refusal = httpError(422, invalidBody('not_a_boolean'))
    await flip(w)
    expect(failureOf(w, 'pre_instruction_auto')).toBe('켜기 / 끄기 값이 아닙니다')
    expect(isOn(w)).toBe(false)
    refusal = httpError(409, refusedBody('node_settings_locked'))
    await flip(w)
    expect(failureOf(w, 'pre_instruction_auto')).toBe('실행 중이라 바꿀 수 없습니다')
    expect(isOn(w)).toBe(false)
  })

  it('a running card (server lock / node_running), an unconfirmed run status, a read-only view, a card not saved yet: off, nothing sent', async () => {
    locked = true
    let w = await mountTab()
    expect(w.get('[data-test="inspector-lock-note"]').text()).toBe('🔒 실행 중')
    expect(toggle(w).attributes('disabled')).toBeDefined()
    await flip(w)
    w.unmount()
    locked = false
    const running = { nodeRun: { status: 'open', openedAt: null, finishedAt: null, resultDocId: null, nodeRunning: true } } as Partial<InspectorTarget>
    // An unconfirmed run status no longer holds a card whose settings the server answered (below).
    for (const fields of [running, { readOnly: 'revision' as const }, { readOnly: 'conflict' as const }, { nodeId: 'tmp_wp' }] as Partial<InspectorTarget>[]) {
      w = await mountTab(targetWith(fields))
      expect(toggle(w).attributes('disabled'), JSON.stringify(fields)).toBeDefined()
      // A card the server has not answered yet draws no AI rows at all: nothing is there to change, so nothing is sent.
      if (fields.nodeId === 'tmp_wp') expect(w.find('select[data-test="inspector-run-settings-run_ai"]').exists()).toBe(false)
      else expect(select(w, 'run_ai').attributes('disabled'), JSON.stringify(fields)).toBeDefined()
      await flip(w)
      w.unmount()
    }
    expect(patches()).toEqual([])
    // With the run status still unconfirmed, a card the server answered as not locked takes its settings.
    w = await mountTab(targetWith({ editLock: 'unknown' as const }))
    expect(toggle(w).attributes('disabled')).toBeUndefined()
    expect(select(w, 'run_ai').attributes('disabled')).toBeUndefined()
    w.unmount()
  })
})

describe('the run block of a plan card', () => {
  it('each item is its own card setting PATCH; review 0 keeps the review AI off', async () => {
    const w = await mountTab()
    expect(select(w, 'review_ai').attributes('disabled')).toBeDefined()
    await pick(w, 'run_ai', 'aip_opus')
    await pick(w, 'restart', '-1')
    await pick(w, 'review_count', '2')
    expect(select(w, 'review_ai').attributes('disabled')).toBeUndefined()
    await pick(w, 'review_ai', 'aip_sol')
    await openAdvanced(w)
    await w.get('[data-test="inspector-run-settings-time_limit_sec-amount"]').setValue('2')
    await w.get('[data-test="inspector-run-settings-time_limit_sec-amount"]').trigger('focusout')
    await settle(3)
    await pick(w, 'review_basis', 'last')
    expect(patches()).toEqual([
      ['run_ai', 'aip_opus'],
      ['restart', -1],
      ['review_count', 2],
      ['review_ai', 'aip_sol'],
      ['time_limit_sec', 7200],
      ['review_basis', 'last'],
    ])
    expect(shownOf(w, 'run_ai')).toBe('Claude Opus 5')
    expect(shownOf(w, 'restart')).toBe('끝날 때까지')
    expect(isOn(w)).toBe(false)
    expect(otherRequests()).toEqual([])
  })

  it('a stored AI no longer offered stays shown, marked; none is sent as null (the default)', async () => {
    stored = { run_ai: 'aip_gone' }
    const w = await mountTab()
    expect(shownOf(w, 'run_ai')).toBe('aip_gone (없는 AI)')
    await pick(w, 'run_ai', '')
    expect(patches()).toEqual([['run_ai', null]])
    expect(stored).toEqual({})
  })

  it('a failed first read is the read failure with a retry; the retry recovers the form', async () => {
    failRead = true
    const w = await mountTab()
    expect(w.find('[data-test="settings-pre-instruction"]').exists()).toBe(false)
    expect(w.find('[data-test="inspector-read-failure"]').exists()).toBe(true)
    await w.get('[data-test="inspector-read-retry"]').trigger('click')
    await settle(3)
    expect(w.find('[data-test="settings-pre-instruction"]').exists()).toBe(true)
  })
})

describe('the plan card settings tab in the real frame and registry', () => {
  it('a graph plan card has the settings tab with this form, and the AI tab has the run rows', async () => {
    const { wrapper: w } = await mountApp(DesignerInspector, { props: { selection: selectionOf(GRAPH, NODE) } })
    await settle(3)
    const tab = w.findAll('[data-test="designer-inspector-tabs"] [role="tab"]').find((item) => item.text() === '설정')
    expect(tab).toBeDefined()
    await tab!.trigger('click')
    await settle(3)
    expect(w.findAll('[data-test="designer-inspector-section"]').map((section) => section.attributes('data-key'))).toEqual(['settings'])
    expect(w.find('[data-test="settings-pre-instruction-switch"]').exists()).toBe(true)
    expect(rowLabels(w)).toEqual([])
    await w.findAll('[role="tab"]').find((item) => item.text() === 'AI')!.trigger('click')
    await settle(3)
    expect(w.find('[data-test="settings-pre-instruction-switch"]').exists()).toBe(false)
    expect(rowLabels(w)).toEqual(['작업 AI', '재시작', '검수 AI', '검수 횟수'])
  })
})
