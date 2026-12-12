// The test section when the Node changes or sits in the Inspector's Frame, and the card rules of its lines: a late answer
// of the previous Node covers nothing, a refusal belongs to its document, the test section stands alone in the documents
// tab (none on a V document), a failed read stays in the section, and the lines are icon buttons with tooltips.
import { beforeEach, describe, expect, it } from 'vitest'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import TestSpecTab from '@/features/designer/inspector/features/testSpec/TestSpecTab.vue'
import { createInspectorRegistry, inspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { closeAllDocumentWindows } from '@/features/documentWindow'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages, registrationModules } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  LEGACY_TS_NODE, TSR_DOC, TSR_NODE, TS_DOC, TS_NODE, V_NODE, testSelection,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import {
  click, el, otherTsTarget, stateOfPage, tabTarget, testSpecTabServer, textOf, type Page, type TestSpecTabServer,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecTabServer'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

const VIEW_ROUTE = `GET /api/v1/documents/${TS_DOC}/test-document`
let server: TestSpecTabServer

beforeEach(() => {
  server = testSpecTabServer()
  closeAllDocumentWindows()
})

async function mountTab(target: InspectorTarget): Promise<Page> {
  const { wrapper } = await mountApp(TestSpecTab, { props: { target } })
  await settle(3)
  return wrapper as unknown as Page
}
async function mountFrame(selection: ReturnType<typeof testSelection>, registry = inspectorRegistry): Promise<Page> {
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection, registry } })
  await settle(3)
  return wrapper as unknown as Page
}
const reads = (): RecordedRequest[] => server.calls('GET', '/test-document')
const runsOf = (): RecordedRequest[] => server.calls('POST', '/test-spec/runs')
const tabLabels = (w: Page) => w.findAll('[data-test="designer-inspector-tabs"] [role="tab"]').map((tab) => tab.text())

describe('test section — the Node changes', () => {
  it('a late answer of the previous Node does not cover the new Node', async () => {
    const release = server.hold(`read:${TS_DOC}`)
    const w = await mountTab(tabTarget())
    await w.setProps({ target: tabTarget('v01', LEGACY_TS_NODE) })
    await settle(3)
    expect(el(w, 'inspector-test-spec').attributes('data-form')).toBe('legacy')
    release()
    await settle(3)
    expect(el(w, 'inspector-test-spec').attributes('data-form')).toBe('legacy')
    expect(el(w, 'test-spec-run').exists()).toBe(false)
  })

  it('a refusal draws no sentence on its document nor on another Node', async () => {
    server.refuse('start', httpError(409, { error: 'failure_origin_pending' }))
    const w = await mountTab(tabTarget())
    await click(w, 'test-spec-run')
    expect(el(w, 'test-spec-failure').exists()).toBe(false)
    await w.setProps({ target: otherTsTarget() })
    await settle(3)
    expect(el(w, 'test-spec-failure').exists()).toBe(false)
  })

  it('a start answered after the Node changed leaves no refusal on the new Node and no read of the old one', async () => {
    const w = await mountTab(tabTarget())
    const release = server.hold('start')
    server.refuse('start', httpError(409, { error: 'run_in_progress' }))
    await el(w, 'test-spec-run').trigger('click')
    await settle(3)
    await w.setProps({ target: otherTsTarget() })
    await settle(3)
    const readsBefore = reads().length
    release()
    await settle(3)
    expect(el(w, 'test-spec-failure').exists()).toBe(false)
    expect(reads()).toHaveLength(readsBefore)
    expect(el(w, 'test-spec-run').attributes('disabled')).toBeUndefined()
    expect(runsOf()).toHaveLength(1)
  })
})

describe('test section in the Frame (real registry)', () => {
  it.each(['v01', 'graph', 'unassigned'] as const)('TS in a %s Flow: the documents tab shows the test section alone', async (flow) => {
    const w = await mountFrame(testSelection(flow, TS_NODE))
    expect(el(w, 'inspector-test-spec').exists()).toBe(true)
    // the common documents list is not repeated beneath the card.
    expect(w.find('[data-test="inspector-documents"]').exists()).toBe(false)
    expect(reads().some((request) => request.path.includes(TS_DOC))).toBe(true)
  })

  it('TSR: the section too', async () => {
    const w = await mountFrame(testSelection('graph', TSR_NODE))
    expect(el(w, 'inspector-test-spec').exists()).toBe(true)
    expect(reads().some((request) => request.path.includes(TSR_DOC))).toBe(true)
  })

  it('V: no test section, no empty place, no read; the tab row is the same as without the registration', async () => {
    const w = await mountFrame(testSelection('v01', V_NODE))
    expect(el(w, 'inspector-test-spec').exists()).toBe(false)
    expect(reads()).toHaveLength(0)
    const withSection = tabLabels(w)
    w.unmount()
    const modules = registrationModules(inspectorRegistry.entries.filter((entry) => entry.key !== 'testSpec'))
    const w2 = await mountFrame(testSelection('v01', V_NODE), createInspectorRegistry(modules))
    expect(tabLabels(w2)).toEqual(withSection)
    expect(w2.find('[data-test="inspector-documents"]').exists()).toBe(true)
  })

  it('a failed test read stays in the test section', async () => {
    apiFake.on(VIEW_ROUTE, httpError(500, { detail: 'boom' }))
    const w = await mountFrame(testSelection('v01', TS_NODE))
    expect(el(w, 'inspector-test-spec').find('[data-test="inspector-pane-state"]').attributes('data-state')).toBe('error')
    expect(w.find('[data-test="inspector-documents"]').exists()).toBe(false)
  })

  it('▶ Run in the Frame starts the run of the selected TS', async () => {
    const w = await mountFrame(testSelection('unassigned', TS_NODE))
    await click(w, 'test-spec-run')
    expect(runsOf()[0]!.path).toContain(TS_DOC)
    expect(stateOfPage(w)).toBe('queued')
  })
})

// The test card lines follow the other cards' slot lines: a state badge without extra words, icon buttons whose names are
// their tooltips, and no reason line under the report.
describe('test section — the card rules of its lines', () => {
  it('every line button is an icon button with a tooltip; no text button, summary or reason line', async () => {
    const w = await mountTab(tabTarget())
    const buttons = w.findAll('[data-test="inspector-slot-buttons"] button')
    expect(buttons.length).toBeGreaterThan(0)
    for (const button of buttons) {
      expect(button.classes(), button.attributes('data-test')).toContain('ui-icon-btn')
      expect(button.attributes('title'), button.attributes('data-test')).toBeTruthy()
      expect(button.attributes('aria-label'), button.attributes('data-test')).toBeTruthy()
    }
    // This document-only target has no stored card brief slot.
    expect(el(w, 'test-card-brief-edit').exists()).toBe(false)
    expect(el(w, 'test-spec-run').text()).toBe('▶')
    expect(el(w, 'test-spec-run').attributes('title')).toBe('테스트 코드 실행')
    expect(el(w, 'test-card-run-history').attributes('title')).toBe('실행 #1')
    expect(el(w, 'test-card-instruction-summary').exists()).toBe(false)
    expect(el(w, 'test-card-scenario-summary').exists()).toBe(false)
    expect(textOf(w, 'test-card-scenario-state')).toBe('작성 완료')
    expect(el(w, 'test-spec-reason').exists()).toBe(false)
  })

  it("the Scenario line's AI writing is the cards' [Invoke AI] robot button (the Instruction window only saves)", async () => {
    const w = await mountTab(tabTarget())
    const ai = el(w, 'test-card-scenario-ai')
    expect(ai.attributes('data-icon')).toBe('robot')
    expect(ai.classes()).toEqual(expect.arrayContaining(['ui-icon-btn', 'inspector-slot-ai']))
    expect(ai.attributes('aria-label')).toBe('AI 호출')
    expect(ai.attributes('title')).toBe('AI 호출')
    expect(ai.attributes('disabled')).toBeUndefined()
    expect(w.find('[data-slot="instruction"] [data-test="test-card-scenario-ai"]').exists()).toBe(false)
  })
})
