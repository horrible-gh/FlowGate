// The test section when the Node changes or sits in the Inspector's Frame, and the card rules of its lines: a late answer
// of the previous Node covers nothing, the test section stands alone in the documents tab (none on a V document), a failed
// read stays in the section, and the lines are icon buttons with tooltips.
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
  OTHER_TS, el, otherTsTarget, tabTarget, testSpecTabServer, textOf, type Page, type TestSpecTabServer,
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
  })

  it('another TS reads its own view and keeps the scenario line', async () => {
    const w = await mountTab(tabTarget())
    await w.setProps({ target: otherTsTarget() })
    await settle(3)
    expect(reads().at(-1)!.path).toContain(OTHER_TS)
    expect(w.findAll('[data-slot]').map((row) => row.attributes('data-slot'))).toEqual(['scenario'])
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
})

// The test card lines follow the other cards' slot lines: a state badge without extra words and icon buttons whose names are
// their tooltips.
describe('test section — the card rules of its lines', () => {
  it('every line button is an icon button with a tooltip; no text button or summary', async () => {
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
    expect(el(w, 'test-card-scenario-summary').exists()).toBe(false)
    expect(textOf(w, 'test-card-scenario-state')).toBe('작성 완료')
  })

  it('the scenario line has no AI call and no history button; its download keeps its place hidden', async () => {
    const w = await mountTab(tabTarget())
    const scenario = w.get('[data-slot="scenario"]')
    expect(scenario.find('[data-test="test-card-scenario-ai"]').exists()).toBe(false)
    expect(scenario.find('[data-test="test-card-review-history"]').exists()).toBe(false)
    expect(scenario.find('[data-test="test-card-run-history"]').exists()).toBe(false)
    expect(scenario.get('[data-test="test-card-scenario-download"]').attributes('aria-hidden')).toBe('true')
  })
})
