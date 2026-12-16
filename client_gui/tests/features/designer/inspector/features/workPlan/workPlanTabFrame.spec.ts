import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createInspectorRegistry, inspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import { workPlanEditWindowList } from '@/features/workPlanWindow'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { serverError } from '@testkit/network/httpErrors'
import { tabLabels } from '@testkit/seed/features/designer/inspector/frameFixtures'
import { SEQUENCE_TASK_NODE, registrationModules, selectionOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  PLAN_FLOWS,
  WP_DOC,
  WP_EMPTY_NODE,
  WP_NODE,
  planSelection,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanInspectorData'
import { planServer, type PlanServer } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanTabServer'
import {
  mountPlanFrame,
  openedDocuments,
  openedWorkPlans,
  planFind,
  planLineOf,
  planPaneState,
  resetPlanWindows,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanTabScreen'
import { settle } from '@testkit/time/settle'

let server: PlanServer
let tabs: WindowOpenCapture

beforeEach(() => {
  resetPlanWindows()
  tabs = windowOpenCapture()
  server = planServer()
})

// A browser tab is never opened: the lines open in-page windows.
afterEach(() => {
  expect(tabs.calls).toEqual([])
})

const workPlanEntry = () => inspectorRegistry.entries.find((candidate) => candidate.key === 'workPlan')!

/** The tab labels of a selection with the plan summary registered and without it. */
async function tabsWithAndWithoutSummary(selection: ReturnType<typeof planSelection>) {
  const { wrapper } = await mountPlanFrame(selection)
  const withSummary = tabLabels(wrapper)
  wrapper.unmount()
  const without = createInspectorRegistry(registrationModules(inspectorRegistry.entries.filter((entry) => entry.key !== 'workPlan')))
  const bare = await mountPlanFrame(selection, without)
  return { withSummary, withoutSummary: tabLabels(bare.wrapper), bare: bare.wrapper }
}

describe('the work plan summary in the Frame (the real registry)', () => {
  it('registers the summary for plan cards with or without a document, in the documents tab and with no header meta', () => {
    const entry = workPlanEntry()
    expect(entry).toMatchObject({ key: 'workPlan', order: 410, cardKinds: ['plan'], requiresDocument: false })
    expect(entry.tab?.key).toBe('documents')
    expect(entry.headerMeta).toBeUndefined()
    expect(entry.ownerships ?? []).toEqual([])
  })

  // The deploy buttons were moved to a header action that the registration no longer carries (WorkPlanActions is not drawn anywhere).
  it.fails('product bug: registers a header action for the deploy buttons', () => {
    expect(workPlanEntry().headerAction).toBeDefined()
  })

  it.each(['sequence', 'graph', 'unassigned', 'conflict'] as const)('a plan in a %s Flow: the documents tab shows the summary alone', async (flow) => {
    const { wrapper } = await mountPlanFrame(planSelection(flow, WP_NODE))
    expect(planFind(wrapper, 'inspector-work-plan').exists()).toBe(true)
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    // the common documents list is not repeated beneath the card.
    expect(wrapper.find('[data-test="inspector-documents"]').exists()).toBe(false)
    expect(server.planReads(WP_DOC)).toHaveLength(1)
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
  })

  it('opens the selected plan from its line in the Frame', async () => {
    const { wrapper } = await mountPlanFrame(planSelection('sequence', WP_NODE))
    await planLineOf(wrapper).get('[data-test="inspector-slot-open"]').trigger('click')
    await settle()
    expect(openedWorkPlans()).toEqual([WP_DOC])
    expect(openedDocuments()).toEqual([])
  })

  it('draws no summary and reads no plan on a task result card, and the tab row is the same as without the registration', async () => {
    const selection = selectionOf(PLAN_FLOWS.sequence, SEQUENCE_TASK_NODE.id)
    const { wrapper } = await mountPlanFrame(selection)
    expect(planFind(wrapper, 'designer-inspector-tabs').exists()).toBe(true)
    expect(planFind(wrapper, 'inspector-work-plan').exists()).toBe(false)
    expect(server.planReads()).toHaveLength(0)
    const withSummary = tabLabels(wrapper)
    wrapper.unmount()
    const without = createInspectorRegistry(registrationModules(inspectorRegistry.entries.filter((entry) => entry.key !== 'workPlan')))
    const bare = await mountPlanFrame(selection, without)
    expect(tabLabels(bare.wrapper)).toEqual(withSummary)
  })

  it('keeps the card shape for a plan Node without a document: the line empty, nothing read, no status line', async () => {
    const { wrapper } = await mountPlanFrame(planSelection('sequence', WP_EMPTY_NODE))
    const section = planFind(wrapper, 'inspector-work-plan')
    expect(section.exists()).toBe(true)
    expect(section.attributes('data-has-document')).toBe('false')
    expect(section.findAll('[data-test="inspector-slot"]').map((line) => line.attributes('data-empty'))).toEqual(['true'])
    expect(server.planReads()).toHaveLength(0)
    expect(planFind(wrapper, 'work-plan-status').exists()).toBe(false)
    expect(server.deployReads()).toHaveLength(0)
  })

  // The header action that drew the buttons is not registered (see the registration test above).
  it.fails('product bug: a plan Node without a document draws the deploy buttons disabled with the reason', async () => {
    const { wrapper } = await mountPlanFrame(planSelection('sequence', WP_EMPTY_NODE))
    expect(planFind(wrapper, 'work-plan-deploy').attributes('disabled')).toBeDefined()
    expect(planFind(wrapper, 'work-plan-deploy').attributes('title')).toBe('전개 — 작업계획 문서가 없습니다')
    expect(planFind(wrapper, 'work-plan-redeploy').attributes('disabled')).toBeDefined()
  })

  it('keeps a failed plan read inside the summary section', async () => {
    server.refuse(serverError('boom'))
    const { wrapper } = await mountPlanFrame(planSelection('sequence', WP_NODE))
    expect(planPaneState(wrapper).attributes('data-state')).toBe('error')
    expect(wrapper.find('[data-test="inspector-documents"]').exists()).toBe(false)
  })

  it('has the same tabs with or without the summary, which only adds to the documents tab', async () => {
    const { withSummary, withoutSummary, bare } = await tabsWithAndWithoutSummary(planSelection('sequence', WP_NODE))
    expect(withoutSummary).toEqual(withSummary)
    expect(planFind(bare, 'inspector-work-plan').exists()).toBe(false)
  })

  it('offers no Step editing in the summary: only the plan line name, its upload and download, its history and its open buttons', async () => {
    const { wrapper } = await mountPlanFrame(planSelection('sequence', WP_NODE))
    const section = planFind(wrapper, 'inspector-work-plan')
    for (const word of ['재계획', '⟳', '위임', '메모', 'AI 전달', '연동 전']) expect(section.text()).not.toContain(word)
    expect(section.findAll('input, select, textarea')).toHaveLength(0)
    expect(section.findAll('button').map((button) => button.attributes('data-test'))).toEqual([
      'inspector-slot-name',
      'document-io-upload',
      'document-io-download',
      'inspector-slot-history',
      'inspector-slot-open',
    ])
    // no type code in a name
    expect(section.findAll('[data-test="inspector-slot-name"]').map((name) => name.text())).toEqual(['작업계획'])
    expect(section.findAll('[data-test="inspector-slot-state"]').map((state) => state.text())).toEqual(['승인됨'])
    expect(section.text()).not.toContain('전개')
  })

  it('opens the plan window asking for its JSON import from the upload button, with no file pick and no save', async () => {
    const { wrapper } = await mountPlanFrame(planSelection('sequence', WP_NODE))
    const upload = planLineOf(wrapper).get('[data-test="document-io-upload"]')
    expect(upload.attributes('disabled')).toBeUndefined()
    expect(upload.attributes('title')).toBe('JSON 가져오기')
    await upload.trigger('click')
    await settle()
    expect(workPlanEditWindowList().map((win) => [win.docId, win.request.initialMode])).toEqual([[WP_DOC, 'import']])
    expect(server.writes()).toEqual([])
    expect(document.body.querySelector('input[type="file"]')).toBeNull()
    expect(openedDocuments()).toEqual([])
  })

  it('leaves the upload button off with the window reason while the Flow runs, and pressing it does nothing', async () => {
    const { wrapper } = await mountPlanFrame({ ...planSelection('sequence', WP_NODE), editLock: 'run' })
    const upload = planLineOf(wrapper).get('[data-test="document-io-upload"]')
    expect(upload.attributes('disabled')).toBeDefined()
    expect(upload.attributes('data-reason')).toBe('locked')
    expect(upload.attributes('title')).toBe('지금은 작업계획을 편집할 수 없어 가져올 수 없습니다.')
    await upload.trigger('click')
    await settle()
    expect(openedWorkPlans()).toEqual([])
    expect(server.writes()).toEqual([])
  })
})
