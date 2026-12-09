// Provider wiring tests: real provider templates, slot list, decision composable and API adapter.
// Auxiliary settings/test sessions and document IO are fixtures; browser acceptance remains separate.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { defineComponent, h, ref, type Component } from 'vue'
import DesignSlots from '@/features/designer/inspector/features/designCard/DesignSlots.vue'
import GateSlots from '@/features/designer/inspector/features/gateCard/GateSlots.vue'
import RequirementSlots from '@/features/designer/inspector/features/requirementCard/RequirementSlots.vue'
import WorkPlanTab from '@/features/designer/inspector/features/workPlan/WorkPlanTab.vue'
import TestSpecTab from '@/features/designer/inspector/features/testSpec/TestSpecTab.vue'
import InspectorSlotList from '@/features/designer/inspector/parts/InspectorSlotList.vue'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { INSPECTOR_HOST } from '@/features/designer/inspector/inspectorHost'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { prepareInspectorI18n } from './support/inspectorSupport'
import { installProjectEventStream, removeProjectEventStream } from './support/projectEventStream'

const fixture = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), card: null as any }))
vi.mock('@shared/api', async original => ({ ...await original<typeof import('@shared/api')>(), getRequest: fixture.get, postRequest: fixture.post }))
vi.mock('@/features/document', async original => ({
  ...await original<typeof import('@/features/document')>(),
  settingsNodeRead: vi.fn(async () => ({ fields: { instruction: { value: 'use' } } })),
}))
vi.mock('@/features/designer/inspector/features/workPlan/useWorkPlan', async () => {
  const { ref } = await import('vue')
  return { useWorkPlan: () => ({ view: ref(null), status: ref('ready'), errorKey: ref(null), reload: vi.fn() }) }
})
vi.mock('@/features/designer/inspector/features/testSpec/useTestCard', async () => {
  const { shallowRef } = await import('vue')
  return { useTestCard: () => shallowRef(fixture.card) }
})

const i18n = prepareInspectorI18n()
const refresh = vi.fn()
let wrapper: VueWrapper<any> | null = null
let raw: any
const io = defineComponent({
  props: { docId: String },
  setup: props => () => h('span', { 'data-test': 'provider-io', 'data-doc': props.docId }, [
    h('button', { 'data-test': 'provider-upload' }), h('button', { 'data-test': 'provider-download' }), h('span', { role: 'separator' }),
  ]),
})
function target(type: string, slots: string[], custom = false): InspectorTarget {
  const cardDocuments: FlowGraphCardDocument[] = slots.map(slot => ({
    slot, docId: `doc_${slot === 'scenario' ? 'instruction' : slot}`, docType: type,
    author: 'run', title: slot, status: 'open', docReviewStatus: null,
  }))
  const node: FlowGraphNode = { id: 'gn_provider', kind: custom ? 'custom' : 'task', title: 'Provider', docType: type, x: 0, y: 0,
    definition: { nodeType: custom ? 'custom' : 'document', docType: type, paletteItemId: null, label: 'Provider', assignee: null, rootBound: false }, cardDocuments }
  const graph: FlowGraph = { flowId: 'f_provider', nodes: [node], edges: [], ownership: 'graph', viewMode: 'draft',
    draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null } }
  raw = { flow_id: graph.flowId, node_key: node.id, context: { run_id: null, graph_revision_no: null, draft_version: 1 }, decision_version: 7,
    documents: Object.fromEntries(cardDocuments.filter(line => line.slot !== 'scenario' && line.slot !== 'delegation')
      .map(line => [line.slot, { doc_id: line.docId, revision_no: 2, doc_review_status: null }])),
    capabilities: Object.fromEntries(slots.map(slot => [slot, { approve: { allowed: true }, reject: { allowed: true } }])) }
  return toInspectorTarget({ projectId: 'p_provider', graph, node })!
}
async function open(component: Component, selected: InspectorTarget) {
  wrapper = mount(component, { props: { target: selected }, global: { plugins: [i18n, createPinia()],
    stubs: { DocumentIoGroup: io }, provide: { [INSPECTOR_HOST as symbol]: { request: refresh } } } })
  await flushPromises()
  return wrapper
}
beforeEach(() => {
  vi.clearAllMocks()
  installProjectEventStream()
  i18n.global.locale.value = 'ko'
  fixture.get.mockImplementation(async () => ({ data: structuredClone(raw) }))
  fixture.post.mockImplementation(async () => ({ data: structuredClone(raw) }))
  fixture.card = null
})
afterEach(() => { wrapper?.unmount(); wrapper = null; removeProjectEventStream() })

describe('0126 each provider forwards the selected card to the real decision rows', () => {
  it.each([
    { name: 'Design', component: DesignSlots, type: 'D', slots: ['instruction', 'report'], custom: false, rows: ['instruction', 'report'] },
    { name: 'Gate custom', component: GateSlots, type: 'X', slots: ['instruction', 'report'], custom: true, rows: ['instruction', 'report'] },
    { name: 'Requirement', component: RequirementSlots, type: 'R', slots: ['requirement', 'delegation'], custom: false, rows: ['document'] },
    { name: 'WorkPlan', component: WorkPlanTab, type: 'WP', slots: ['plan'], custom: false, rows: ['plan'] },
  ])('$name keeps target, row icons, and the clicked slot/doc identity', async ({ component, type, slots, custom, rows }) => {
    const selected = target(type, slots, custom)
    await open(component, selected)
    expect(wrapper!.getComponent(InspectorSlotList).props('decisions')).toBeDefined()
    expect(fixture.get).toHaveBeenCalledWith('/api/v1/flows/f_provider/nodes/gn_provider/documents/decisions')
    expect(wrapper!.findAll('[data-test="inspector-document-decision"]')).toHaveLength(rows.length)
    for (const key of rows) {
      const row = wrapper!.get(`[data-slot="${key}"]`)
      const button = row.get('[data-test="inspector-document-decision"]')
      expect(button.attributes('disabled')).toBeUndefined()
      expect(row.findAll('button').at(-1)!.attributes('data-test')).toBe('inspector-document-decision')
      expect(row.find('[data-test="inspector-slot-history"]').exists()).toBe(true)
      expect(row.find('[data-test="inspector-slot-open"]').exists()).toBe(true)
      await button.trigger('click'); await flushPromises()
      const slot = key === 'document' ? 'requirement' : key
      expect(fixture.post).toHaveBeenLastCalledWith(`/api/v1/flows/f_provider/nodes/gn_provider/documents/${slot}/decision`,
        expect.objectContaining({ doc_id: `doc_${slot}`, expected_revision: 2, expected_decision_version: 7 }))
    }
    if (slots.includes('delegation')) {
      expect(wrapper!.get('[data-slot="delegation"]').find('[data-test="inspector-document-decision"]').exists()).toBe(false)
    }
  })
})

// The card settings as `useTestCard` hands them over; the scenario line draws ✓ only with `scenario_pre_approval`.
const preApprovalSettings = (value: boolean) => ({ node: ref({ fields: { scenario_pre_approval: { value } } }) })

it('TestSpecTab (F81) with scenario_pre_approval shows ✓/✕ at the end of the scenario and report lines; the scenario line decides its TS in the instruction slot', async () => {
  const selected = target('TS', ['instruction', 'scenario', 'report'])
  const run = vi.fn(), cancel = vi.fn(), rewriteAll = vi.fn(), openWindow = vi.fn()
  const availability = ref({ cancel: { visible: false, enabled: true, reason: null } })
  fixture.card = {
    view: ref(null), presentation: ref({ stage: 3, hasScenario: true, canFollow: false, resultState: { key: 'ready' }, stateKey: 'state.ready', tone: 'info', pending: 0 }),
    instructionOmitted: ref(false), writing: ref(null), reviewHistory: { data: ref({ reviews: [], rejections: [] }) },
    test: { status: ref('ready'), errorKey: ref(null), form: ref('graph'), runState: ref({ key: 'ready', done: 0, total: 1 }),
      counts: ref(null), availability, history: ref([{ runId: 'old-run', statusKey: 'state.passed', at: '2026-11-04' }]), busy: ref(null), failure: ref(null) },
    can: () => ({ enabled: true, reason: null }), openReason: () => null, openWindow, run, cancel, rewriteAll, reload: vi.fn(), reportRecentlyConfirmed: ref(false),
    cases: ref([{ caseId: 'TC-1' }]),
    settings: preApprovalSettings(true),
  }
  await open(TestSpecTab, selected)
  // F81: two lines only (scenario, report); there is no instruction line and no brief button.
  expect(wrapper!.find('[data-slot="instruction"]').exists()).toBe(false)
  expect(wrapper!.find('[data-test="test-card-brief"]').exists()).toBe(false)
  const scenario = wrapper!.get('[data-slot="scenario"]'), report = wrapper!.get('[data-slot="report"]')
  expect(wrapper!.findAll('[data-test="inspector-document-decision"]')).toHaveLength(2)
  expect(report.get('[data-test="test-spec-run"]').text()).toBe('▶')
  expect(report.get('[data-test="test-card-run-history"]').text()).toBe('↺')
  expect(scenario.find('[data-test="test-card-review-history"]').exists()).toBe(true)
  expect(scenario.find('[data-test="test-card-scenario-open"]').exists()).toBe(true)
  await scenario.get('[data-test="test-card-scenario-ai"]').trigger('click')
  expect(rewriteAll).toHaveBeenCalledTimes(1)
  await report.get('[data-test="test-spec-run"]').trigger('click')
  expect(run).toHaveBeenCalledTimes(1)
  // The scenario line's ✓ goes to the server's instruction slot (the TS), the report line's to the report slot.
  for (const [slot, row] of [['instruction', scenario], ['report', report]] as const) {
    const b = row.get('[data-test="inspector-document-decision"]')
    expect(b.attributes('disabled')).toBeUndefined()
    expect(b.attributes('title')).toBe(b.attributes('aria-label'))
    expect(row.findAll('button').at(-1)!.attributes('data-test')).toBe('inspector-document-decision')
    await b.trigger('click'); await flushPromises()
    expect(fixture.post).toHaveBeenLastCalledWith(`/api/v1/flows/f_provider/nodes/gn_provider/documents/${slot}/decision`, expect.objectContaining({ doc_id: `doc_${slot}` }))
  }
  availability.value = { cancel: { visible: true, enabled: true, reason: null } }
  await flushPromises()
  expect(report.find('[data-test="test-spec-run"]').exists()).toBe(false)
  expect(report.get('[data-test="test-spec-cancel"]').text()).toBe('■')
  await report.get('[data-test="test-spec-cancel"]').trigger('click')
  expect(cancel).toHaveBeenCalledTimes(1)
  expect(report.find('[data-test="test-card-run-history"]').exists()).toBe(true)
  expect(scenario.find('[data-test="inspector-document-decision"]').exists()).toBe(true)
})

function testCard(cases: { caseId: string }[], hasScenario = cases.length > 0, preApproval = true) {
  return {
    view: ref(null), presentation: ref({ stage: hasScenario ? 3 : 1, hasScenario, canFollow: false, resultState: { key: 'none' }, stateKey: 'stage.waiting', tone: 'neutral', pending: 0 }),
    instructionOmitted: ref(false), writing: ref(null), reviewHistory: { data: ref({ reviews: [], rejections: [] }) },
    test: { status: ref('ready'), errorKey: ref(null), form: ref('graph'), runState: ref({ key: 'none', done: 0, total: 0 }),
      counts: ref(null), availability: ref({ cancel: { visible: false, enabled: true, reason: null } }), history: ref([]), busy: ref(null), failure: ref(null) },
    can: () => ({ enabled: true, reason: null }), openReason: () => null, openWindow: vi.fn(), run: vi.fn(), cancel: vi.fn(), rewriteAll: vi.fn(), reload: vi.fn(),
    reportRecentlyConfirmed: ref(false), cases: ref(cases), settings: preApprovalSettings(preApproval),
  }
}

describe('F81-9 scenario ✓ and the case count', () => {
  it('turns the scenario ✓ off with "no cases" when the scenario has 0 cases (the report ✓ is untouched)', async () => {
    fixture.card = testCard([])
    await open(TestSpecTab, target('TS', ['instruction', 'scenario', 'report']))
    const b = wrapper!.get('[data-slot="scenario"]').get('[data-test="inspector-document-decision"]')
    expect(b.attributes('data-action')).toBe('approve')
    expect(b.attributes('disabled')).toBeDefined()
    expect(b.attributes('title')).toContain('케이스가 없어 승인할 수 없습니다')
    await b.trigger('click'); await flushPromises()
    expect(fixture.post).not.toHaveBeenCalled()
    expect(wrapper!.get('[data-slot="report"]').get('[data-test="inspector-document-decision"]').attributes('disabled')).toBeUndefined()
  })
  it('keeps 0 cases off even if the presentation still says there is a scenario (cases are what the window lists)', async () => {
    fixture.card = testCard([], true)
    await open(TestSpecTab, target('TS', ['instruction', 'scenario', 'report']))
    expect(wrapper!.get('[data-slot="scenario"]').get('[data-test="inspector-document-decision"]').attributes('disabled')).toBeDefined()
  })
  it('a ✕ (reject) of an approved scenario stays available with 0 cases', async () => {
    fixture.card = testCard([])
    const selected = target('TS', ['instruction', 'scenario', 'report'])
    raw.documents.instruction.doc_review_status = 'approved'
    await open(TestSpecTab, selected)
    const b = wrapper!.get('[data-slot="scenario"]').get('[data-test="inspector-document-decision"]')
    expect(b.attributes('data-action')).toBe('reject')
    expect(b.attributes('disabled')).toBeUndefined()
  })
  it('shows the server\'s 409 refusal (0 cases) as an error', async () => {
    fixture.card = testCard([{ caseId: 'TC-1' }])
    await open(TestSpecTab, target('TS', ['instruction', 'scenario', 'report']))
    fixture.post.mockRejectedValueOnce({ response: { status: 409, data: { error: { code: 'scenario_has_no_cases', message: '케이스가 없어 승인할 수 없습니다' } } } })
    await wrapper!.get('[data-slot="scenario"]').get('[data-test="inspector-document-decision"]').trigger('click'); await flushPromises()
    expect(wrapper!.get('[data-test="document-decision-failure"]').text()).toContain('케이스가 없어 승인할 수 없습니다')
  })
  it('decides the scenario in the `scenario` slot once the server\'s decision read names it', async () => {
    fixture.card = testCard([{ caseId: 'TC-1' }])
    const selected = target('TS', ['scenario', 'report'])
    raw.documents.scenario = { doc_id: 'doc_instruction', revision_no: 2, doc_review_status: null }
    await open(TestSpecTab, selected)
    await wrapper!.get('[data-slot="scenario"]').get('[data-test="inspector-document-decision"]').trigger('click'); await flushPromises()
    expect(fixture.post).toHaveBeenLastCalledWith('/api/v1/flows/f_provider/nodes/gn_provider/documents/scenario/decision', expect.objectContaining({ doc_id: 'doc_instruction' }))
  })
})

describe('F172-4 without scenario_pre_approval the scenario line has no ✓ and the report ✓ confirms both', () => {
  const lines = ['instruction', 'scenario', 'report']
  const decisionOn = (slot: string) => wrapper!.get(`[data-slot="${slot}"]`).find('[data-test="inspector-document-decision"]')
  it.each([
    { name: 'the setting is false', settings: preApprovalSettings(false) },
    { name: 'the card settings are not read yet', settings: undefined },
    { name: 'the setting field is absent', settings: { node: ref({ fields: { instruction: { value: 'use' } } }) } },
  ])('$name: no scenario ✓ (and no "no cases" tooltip), one report ✓ with the "both" tooltip that decides the report slot', async ({ settings }) => {
    fixture.card = { ...testCard([]), settings }
    await open(TestSpecTab, target('TS', lines))
    expect(decisionOn('scenario').exists()).toBe(false)
    expect(wrapper!.findAll('[data-test="inspector-document-decision"]')).toHaveLength(1)
    const b = decisionOn('report')
    expect(b.attributes('data-action')).toBe('approve')
    expect(b.attributes('title')).toBe('시나리오와 결과를 함께 확인한다')
    expect(b.attributes('aria-label')).toBe('시나리오와 결과를 함께 확인한다')
    expect(b.attributes('disabled')).toBeUndefined()
    await b.trigger('click'); await flushPromises()
    expect(fixture.post).toHaveBeenCalledTimes(1)
    expect(fixture.post).toHaveBeenLastCalledWith('/api/v1/flows/f_provider/nodes/gn_provider/documents/report/decision', expect.objectContaining({ doc_id: 'doc_report' }))
  })
  it('the report ✕ (reject) of an approved report keeps its usual tooltip, not the "both" text', async () => {
    fixture.card = testCard([{ caseId: 'TC-1' }], true, false)
    const selected = target('TS', lines)
    raw.documents.report.doc_review_status = 'approved'
    await open(TestSpecTab, selected)
    const b = decisionOn('report')
    expect(b.attributes('data-action')).toBe('reject')
    expect(b.attributes('title')).not.toContain('시나리오와 결과를 함께 확인한다')
  })
  it('with scenario_pre_approval the scenario ✓ is back and the report ✓ keeps "<name> approve", not the "both" text', async () => {
    fixture.card = testCard([{ caseId: 'TC-1' }], true, true)
    await open(TestSpecTab, target('TS', lines))
    expect(decisionOn('scenario').exists()).toBe(true)
    expect(wrapper!.findAll('[data-test="inspector-document-decision"]')).toHaveLength(2)
    expect(decisionOn('report').attributes('title')).not.toContain('시나리오와 결과를 함께 확인한다')
  })
})
