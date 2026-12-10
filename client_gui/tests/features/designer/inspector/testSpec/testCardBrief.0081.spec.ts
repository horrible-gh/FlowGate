// F81-22 (flowgate.v02test.0081.0043-T), F81-30: the TS card's short 지시서 line (slot `brief`) above the scenario. Omitted
// in the card's settings, there is no line and no Canvas button; used, it is 비어 있음 until it has text. ✎ writes it (the
// line's [작성] window without a document, the document editor with one). No approval.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { defineComponent, effectScope, h, ref } from 'vue'
import TestSpecTab from '@/features/designer/inspector/features/testSpec/TestSpecTab.vue'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { INSPECTOR_HOST } from '@/features/designer/inspector/inspectorHost'
import { cardDocumentButtons } from '@/features/designer/center/canvas/cardDocumentButtons'
import { noteTestBriefSetting, testBriefUsed, testBriefWritten } from '@/features/designer/center/graph/testCardLines'
import { testBriefLine } from '@/features/designer/inspector/features/testSpec/testBrief'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow/documentWindows'
import { closeSlotWriteWindow, slotWriteWindowList } from '@/features/documentWindow/slotWriteWindows'
import { useSlotWrite } from '@/features/documentWindow/useSlotWrite'
import { cardDocumentRevise, type CardDocumentContext } from '@/features/document'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { prepareInspectorI18n } from '../support/inspectorSupport'
import { installProjectEventStream, removeProjectEventStream } from '../support/projectEventStream'

const fixture = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), card: null as any }))
vi.mock('@shared/api', async original => ({ ...await original<typeof import('@shared/api')>(), getRequest: fixture.get, postRequest: fixture.post }))
vi.mock('@/features/designer/inspector/features/testSpec/useTestCard', async () => {
  const { shallowRef } = await import('vue')
  return { useTestCard: () => shallowRef(fixture.card) }
})

const i18n = prepareInspectorI18n()
const refresh = vi.fn()
let wrapper: VueWrapper<any> | null = null
const io = defineComponent({ setup: () => () => h('span') })

type Line = Partial<FlowGraphCardDocument> & { readonly slot: string }
const line = (slot: string, docId: string | null, docType: string | null, more: Partial<FlowGraphCardDocument> = {}): FlowGraphCardDocument =>
  ({ slot, docId, docType, author: 'human', title: slot, status: 'open', docReviewStatus: null, ...more })

function target(brief: Line | null, readOnly = false): InspectorTarget {
  const cardDocuments = [
    ...(brief ? [line('brief', brief.docId ?? null, brief.docType ?? 'TB', brief)] : []),
    line('scenario', 'doc_ts', 'TS', { hasBody: true }), line('report', 'doc_tsr', 'TSR'),
  ]
  const node: FlowGraphNode = { id: 'gn_ts', kind: 'test', title: 'Test', docType: 'TS', x: 0, y: 0,
    definition: { nodeType: 'document', docType: 'TS', paletteItemId: null, label: 'Test', assignee: null, rootBound: false }, cardDocuments }
  const graph: FlowGraph = { flowId: 'f_ts', nodes: [node], edges: [], ownership: readOnly ? 'conflict' : 'graph', viewMode: 'draft',
    draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null } }
  return toInspectorTarget({ projectId: 'p_ts', graph, node })!
}

async function open(selected: InspectorTarget) {
  wrapper = mount(TestSpecTab, { props: { target: selected }, global: { plugins: [i18n, createPinia()],
    stubs: { DocumentIoGroup: io }, provide: { [INSPECTOR_HOST as symbol]: { request: refresh } } } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  installProjectEventStream()
  i18n.global.locale.value = 'ko'
  const raw = { flow_id: 'f_ts', node_key: 'gn_ts', context: { run_id: null, graph_revision_no: null, draft_version: 1 }, decision_version: 1,
    documents: { scenario: { doc_id: 'doc_ts', revision_no: 1, doc_review_status: null }, report: { doc_id: 'doc_tsr', revision_no: 1, doc_review_status: null } },
    capabilities: Object.fromEntries(['scenario', 'report'].map(slot => [slot, { approve: { allowed: true }, reject: { allowed: true } }])) }
  fixture.get.mockImplementation(async () => ({ data: structuredClone(raw) }))
  fixture.post.mockImplementation(async () => ({ data: structuredClone(raw) }))
  fixture.card = {
    view: ref(null), presentation: ref({ stage: 3, hasScenario: true, canFollow: false, resultState: { key: 'ready' }, stateKey: 'state.ready', tone: 'info', pending: 0 }),
    writing: ref(null), reviewHistory: { data: ref({ reviews: [], rejections: [] }) },
    test: { status: ref('ready'), errorKey: ref(null), form: ref('graph'), runState: ref({ key: 'ready', done: 0, total: 1 }),
      counts: ref(null), availability: ref({ cancel: { visible: false, enabled: true, reason: null } }), history: ref([]), busy: ref(null), failure: ref(null) },
    can: () => ({ enabled: true, reason: null }), openReason: () => null, openWindow: vi.fn(), run: vi.fn(), cancel: vi.fn(), rewriteAll: vi.fn(),
    reload: vi.fn(), reportRecentlyConfirmed: ref(false), cases: ref([{ caseId: 'TC-1' }]),
  }
})
afterEach(() => {
  wrapper?.unmount(); wrapper = null
  removeProjectEventStream()
  closeAllDocumentWindows()
  for (const win of [...slotWriteWindowList()]) closeSlotWriteWindow(win.key)
})

const used = { instructionOmitted: false } as const

describe('F81-30 the 지시서 is used, written or blank', () => {
  it('is used only when the server\'s brief line says it is not omitted', () => {
    expect(testBriefUsed(null)).toBe(false)
    expect(testBriefUsed({ slot: 'brief', docId: null })).toBe(false)
    expect(testBriefUsed({ slot: 'brief', docId: null, instructionOmitted: true })).toBe(false)
    expect(testBriefUsed({ slot: 'brief', docId: null, instructionOmitted: false })).toBe(true)
  })
  it('is written only with a document whose body is not known empty', () => {
    expect(testBriefWritten(null)).toBe(false)
    expect(testBriefWritten({ slot: 'brief', docId: null })).toBe(false)
    expect(testBriefWritten({ slot: 'brief', docId: 'b', hasBody: false })).toBe(false)
    expect(testBriefWritten({ slot: 'brief', docId: 'b', hasBody: true })).toBe(true)
    expect(testBriefWritten({ slot: 'brief', docId: 'b' })).toBe(true)
  })
  it('the Canvas TS card: no 지시서 button when omitted; used, it comes before the 시나리오, dimmed while blank', () => {
    const lines = (brief: FlowGraphCardDocument) => [brief, line('scenario', 'ts', 'TS'), line('report', 'tsr', 'TSR')]
    const buttons = (brief: FlowGraphCardDocument) => cardDocumentButtons({ cardDocuments: lines(brief), document: null })
      .map(b => [b.docId, b.ownerSlot, !!b.brief, !!b.empty])
    expect(buttons(line('brief', null, 'T', { instructionOmitted: true }))).toEqual([['ts', 'scenario', false, false], ['tsr', 'report', false, false]])
    expect(buttons(line('brief', 'b', 'T', { hasBody: true, instructionOmitted: true }))).toEqual([['ts', 'scenario', false, false], ['tsr', 'report', false, false]])
    expect(buttons(line('brief', null, 'T', used))[0]).toEqual(['', 'brief', true, true])
    expect(buttons(line('brief', 'b', 'T', { hasBody: false, ...used }))[0]).toEqual(['b', 'brief', true, true])
    expect(buttons(line('brief', 'b', 'T', { hasBody: true, ...used }))).toEqual([['b', 'brief', true, false], ['ts', 'scenario', false, false], ['tsr', 'report', false, false]])
  })
  it('a saved setting turns the Canvas button and the Inspector line together, before the Canvas re-read', () => {
    const omittedLine = line('brief', null, 'T', { instructionOmitted: true })
    const node = (brief: FlowGraphCardDocument | null) => ({ id: 'gn_sync', cardDocuments: [...(brief ? [brief] : []), line('scenario', 'ts', 'TS')], document: null })
    const inspector = (brief: Line | null) => testBriefLine({ ...target(brief), nodeId: 'gn_sync' }, null)
    noteTestBriefSetting('f_ts', 'gn_sync', false)
    for (const brief of [omittedLine, null]) {
      expect(cardDocumentButtons(node(brief), 'f_ts').map(b => [b.ownerSlot, !!b.empty])).toEqual([['brief', true], ['scenario', false]])
      expect(inspector(brief)).toMatchObject({ shown: true, written: false, editable: true })
    }
    noteTestBriefSetting('f_ts', 'gn_sync', true)
    const usedLine = line('brief', null, 'T', used)
    expect(cardDocumentButtons(node(usedLine), 'f_ts').map(b => b.ownerSlot)).toEqual(['scenario'])
    expect(inspector(usedLine)).toMatchObject({ shown: false, editable: false })
    expect(cardDocumentButtons(node(usedLine), 'f_other').map(b => b.ownerSlot)).toEqual(['brief', 'scenario'])
  })
  it('the Canvas 지시서 button is a pencil; blank, its tooltip says it writes', () => {
    const pencil = 'M12 20h9 M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1l1-4z'
    const documents = [{ docId: '', docType: null, title: '', ownerSlot: 'brief', report: false, brief: true, empty: true }]
    const w = mount(FlowNodeCard, { props: { id: 'n', data: { kind: 'test', title: 'Card', selected: false, state: null, documents } }, global: { plugins: [i18n], stubs: { Handle: true } } })
    const button = w.get('[data-brief="true"]')
    expect(button.attributes('title')).toBe('지시서 · 비어 있음 — 눌러서 쓰기')
    expect(button.get('path').attributes('d')).toBe(pencil)
    w.unmount()
  })
})

describe('F81-30 the inspector 지시서 line', () => {
  it('omitted in settings: no 지시서 line, only the scenario and the report', async () => {
    for (const brief of [null, { slot: 'brief', docId: null, instructionOmitted: true }, { slot: 'brief', docId: 'doc_brief', hasBody: true, instructionOmitted: true }]) {
      const w = await open(target(brief))
      expect(w.findAll('[data-slot]').map(row => row.attributes('data-slot'))).toEqual(['scenario', 'report'])
      w.unmount(); wrapper = null
    }
  })
  it('the card\'s settings as read now decide before the Canvas re-read', async () => {
    fixture.card.settings = { node: ref({ fields: { instruction: { value: 'use' } } }) }
    let w = await open(target({ slot: 'brief', docId: null, instructionOmitted: true }))
    expect(w.get('[data-test="test-card-brief-state"]').attributes('data-state')).toBe('blank')
    w.unmount(); wrapper = null
    fixture.card.settings = { node: ref({ fields: { instruction: { value: 'omit' } } }) }
    w = await open(target({ slot: 'brief', docId: 'doc_brief', hasBody: true, ...used }))
    expect(w.find('[data-slot="brief"]').exists()).toBe(false)
  })
  it('used without a document: 지시서 above the scenario, 비어 있음, no open, no approval; ✎ opens the line\'s write window', async () => {
    fixture.card.settings = { node: ref({ fields: { scenario_pre_approval: { value: true } } }) }
    const w = await open(target({ slot: 'brief', docId: null, ...used }))
    expect(w.findAll('[data-slot]').map(row => row.attributes('data-slot'))).toEqual(['brief', 'scenario', 'report'])
    const brief = w.get('[data-slot="brief"]')
    expect(brief.get('[data-test="test-card-brief-state"]').text()).toBe('비어 있음')
    expect(brief.get('[data-test="test-card-brief-state"]').attributes('data-state')).toBe('blank')
    expect(brief.find('[data-test="test-card-brief-open"]').exists()).toBe(false)
    expect(brief.find('[data-test="inspector-document-decision"]').exists()).toBe(false)
    expect(w.findAll('[data-test="inspector-document-decision"]')).toHaveLength(2)
    await brief.get('[data-test="test-card-brief-edit"]').trigger('click')
    expect(slotWriteWindowList()).toHaveLength(1)
    expect(slotWriteWindowList()[0].request).toMatchObject({ flowId: 'f_ts', nodeKey: 'gn_ts', slot: 'brief', name: '지시서' })
    expect(documentWindowList()).toHaveLength(0)
  })
  it('without scenario_pre_approval the scenario line has no ✓; only the report line keeps one', async () => {
    const w = await open(target({ slot: 'brief', docId: null, ...used }))
    expect(w.get('[data-slot="scenario"]').find('[data-test="inspector-document-decision"]').exists()).toBe(false)
    expect(w.get('[data-slot="brief"]').find('[data-test="inspector-document-decision"]').exists()).toBe(false)
    expect(w.findAll('[data-test="inspector-document-decision"]')).toHaveLength(1)
    expect(w.get('[data-slot="report"]').get('[data-test="inspector-document-decision"]').attributes('title')).toBe('시나리오와 결과를 함께 확인한다')
  })
  it('used with an empty document: 비어 있음, ✎ opens its editor on the brief slot', async () => {
    const w = await open(target({ slot: 'brief', docId: 'doc_brief', hasBody: false, ...used }))
    expect(w.get('[data-test="test-card-brief-state"]').text()).toBe('비어 있음')
    await w.get('[data-test="test-card-brief-edit"]').trigger('click')
    expect(documentWindowList()).toHaveLength(1)
    expect(documentWindowList()[0]).toMatchObject({ docId: 'doc_brief', mode: 'edit', card: { flowId: 'f_ts', nodeKey: 'gn_ts', ownerSlot: 'brief', openedDocId: 'doc_brief' } })
    expect(slotWriteWindowList()).toHaveLength(0)
  })
  it('a written 지시서 shows 작성 완료 and opens; the scenario and report lines stay as they are', async () => {
    const w = await open(target({ slot: 'brief', docId: 'doc_brief', hasBody: true, ...used }))
    const brief = w.get('[data-slot="brief"]')
    expect(brief.get('[data-test="test-card-brief-state"]').text()).toBe('작성 완료')
    expect(brief.get('[data-test="test-card-brief-state"]').attributes('data-state')).toBe('written')
    await brief.get('[data-test="test-card-brief-open"]').trigger('click')
    expect(documentWindowList()[0]).toMatchObject({ docId: 'doc_brief', mode: 'view', card: { ownerSlot: 'brief' } })
    expect(w.get('[data-slot="scenario"]').find('[data-test="test-card-scenario-open"]').exists()).toBe(true)
    expect(w.get('[data-slot="report"]').find('[data-test="test-spec-open"]').exists()).toBe(true)
  })
  it('first save without a document: the line write POST on slot brief (0042-TR); after the Canvas re-read it is 작성 완료', async () => {
    fixture.post.mockImplementation(async () => ({ data: { flow_id: 'f_ts', node_key: 'gn_ts', slot: 'brief', doc_type: 'T', doc_id: 'doc_brief', bound_as_result: false, line: null } }))
    const w = await open(target({ slot: 'brief', docId: null, ...used }))
    await w.get('[data-test="test-card-brief-edit"]').trigger('click')
    const win = slotWriteWindowList()[0]
    const scope = effectScope()
    const write = scope.run(() => useSlotWrite(() => win))!
    write.text.value = '## 범위\n로그인만'
    await write.save()
    scope.stop()
    expect(fixture.post).toHaveBeenCalledWith('/api/v1/flows/f_ts/nodes/gn_ts/slots/brief/document', { content: '## 범위\n로그인만' })
    expect(fixture.post.mock.calls.some(([url]) => String(url).includes('/revisions'))).toBe(false)
    expect(refresh).toHaveBeenCalledWith({ kind: 'refresh-flow', flowId: 'f_ts' })
    expect(slotWriteWindowList()).toHaveLength(0)
    await w.setProps({ target: target({ slot: 'brief', docId: 'doc_brief', docType: 'T', hasBody: true, ...used }) })
    const brief = w.get('[data-slot="brief"]')
    expect(brief.get('[data-test="test-card-brief-state"]').attributes('data-state')).toBe('written')
    await brief.get('[data-test="test-card-brief-open"]').trigger('click')
    expect(documentWindowList()[0]).toMatchObject({ docId: 'doc_brief', mode: 'view', card: { ownerSlot: 'brief' } })
  })
  it('a written 지시서 cleared and saved goes through revisions on slot brief; the re-read line is 비어 있음 again', async () => {
    fixture.post.mockImplementation(async () => ({ data: { ok: true } }))
    const w = await open(target({ slot: 'brief', docId: 'doc_brief', docType: 'T', hasBody: true, ...used }))
    expect(w.get('[data-test="test-card-brief-state"]').attributes('data-state')).toBe('written')
    await w.get('[data-test="test-card-brief-edit"]').trigger('click')
    const card = documentWindowList()[0].card as CardDocumentContext
    await cardDocumentRevise(card, { expectedDocId: 'doc_brief', expectedRevision: 2, idempotencyKey: 'k1', content: '' })
    expect(fixture.post).toHaveBeenCalledWith('/api/v2/flows/f_ts/nodes/gn_ts/slots/brief/document/revisions',
      { expected_doc_id: 'doc_brief', expected_revision: 2, idempotency_key: 'k1', content: '' })
    const cleared = line('brief', 'doc_brief', 'T', { hasBody: false, ...used })
    await w.setProps({ target: target(cleared) })
    const brief = w.get('[data-slot="brief"]')
    expect(brief.get('[data-test="test-card-brief-state"]').text()).toBe('비어 있음')
    expect(brief.find('[data-test="test-card-brief-open"]').exists()).toBe(false)
    expect(cardDocumentButtons({ cardDocuments: [cleared, line('scenario', 'ts', 'TS')], document: null }).map(b => [b.ownerSlot, !!b.empty])).toEqual([['brief', true], ['scenario', false]])
  })
  it('a read-only card keeps ✎ off', async () => {
    const w = await open(target({ slot: 'brief', docId: null, ...used }, true))
    expect(w.get('[data-test="test-card-brief-edit"]').attributes('disabled')).toBeDefined()
  })
  it('names the line and its blank state in every locale', async () => {
    for (const [locale, name, blank] of [['en', 'Instructions', 'Empty'], ['ja', '指示書', '空']] as const) {
      i18n.global.locale.value = locale
      const w = await open(target({ slot: 'brief', docId: null, ...used }))
      expect(w.get('[data-slot="brief"] [data-test="inspector-slot-name"]').text()).toBe(name)
      expect(w.get('[data-test="test-card-brief-state"]').text()).toBe(blank)
      w.unmount(); wrapper = null
    }
  })
})
