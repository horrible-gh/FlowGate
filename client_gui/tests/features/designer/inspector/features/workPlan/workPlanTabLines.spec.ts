import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { WP_DOC, stepRow } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanInspectorData'
import { planServer, type PlanServer } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanTabServer'
import {
  emptyPlanCard,
  mountPlanTab,
  openedDocuments,
  openedHistories,
  openedWorkPlans,
  planFind,
  planLineOf,
  planPaneState,
  planTarget,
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

const NOT_DRAWN = ['work-plan-progress', 'work-plan-unassigned']

describe('the plan line of the work plan summary', () => {
  it('reads the plan once and draws the one plan line, with no progress, no unassigned warning, no details and no summary', async () => {
    const { wrapper } = await mountPlanTab(planTarget())
    expect(server.planReads().map((request) => request.path)).toEqual([`/api/v1/documents/${WP_DOC}/work-plan`])
    const section = planFind(wrapper, 'inspector-work-plan')
    expect(section.attributes('data-status')).toBe('ready')
    expect(wrapper.findAll('[data-test="inspector-slot-name"]').map((name) => name.text())).toEqual(['작업계획'])
    expect(planPaneState(wrapper).exists()).toBe(false)
    // The details of the earlier summary are gone: no rev, no totals, no assignment list, no per-card rows, no edit line, no open button.
    const details = ['work-plan-details', 'work-plan-rev', 'work-plan-totals', 'work-plan-assignments', 'work-plan-card', 'work-plan-edit', 'work-plan-open', 'work-plan-empty']
    for (const name of [...NOT_DRAWN, ...details]) expect(planFind(wrapper, name).exists(), name).toBe(false)
    expect(planLineOf(wrapper).find('[data-test="inspector-slot-summary"]').exists()).toBe(false)
    const text = section.text()
    for (const word of ['rev', 'Step 요약', '공급자', 'Claude', 'Codex', 'D#1', 'T#1', '편집기', '상세 정보']) expect(text).not.toContain(word)
  })

  it('opens the plan in its work plan edit window from the plan line, not in the document window, and reads nothing more', async () => {
    const { wrapper } = await mountPlanTab(planTarget())
    await planLineOf(wrapper).get('[data-test="inspector-slot-open"]').trigger('click')
    await settle()
    expect(openedWorkPlans()).toEqual([WP_DOC])
    expect(openedDocuments()).toEqual([])
    expect(server.planReads()).toHaveLength(1)
  })

  it('opens the review and rejection history window of the plan from the history button', async () => {
    const { wrapper } = await mountPlanTab(planTarget())
    const history = planLineOf(wrapper).get('[data-test="inspector-slot-history"]')
    expect(history.attributes('title')).toBe('검수·반려 이력')
    await history.trigger('click')
    await settle()
    expect(openedHistories()).toEqual([WP_DOC])
    expect(openedDocuments()).toEqual([])
  })

  it('reads a finally confirmed or locked plan the same way, with no edit line', async () => {
    Object.assign(server.plan(), { editable: false, lockedReason: 'final_approved' })
    const { wrapper } = await mountPlanTab(planTarget())
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    expect(planFind(wrapper, 'work-plan-edit').exists()).toBe(false)
    expect(planFind(wrapper, 'inspector-work-plan').text()).not.toContain('편집')
  })

  it('draws no warning for a fully assigned plan', async () => {
    Object.assign(server.plan(), {
      steps: [stepRow('AC', 1, { locked: true, locked_reason: 'server_assembled', origin: 'system' })],
      started: [],
      fields: { unassigned_step_count: 0, assignment_summary: [], totals: { design_sheets: 0, work_sets: 0, steps: 1 } },
    })
    const { wrapper } = await mountPlanTab(planTarget())
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    for (const name of NOT_DRAWN) expect(planFind(wrapper, name).exists(), name).toBe(false)
  })

  it('draws no progress placeholder for a plan without Steps', async () => {
    server.plan().steps = []
    const { wrapper } = await mountPlanTab(planTarget())
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
  })

  it('names the plan line in English and Japanese with no progress and no warning', async () => {
    const english = await mountPlanTab(planTarget(), 'en')
    expect(planLineOf(english.wrapper).get('[data-test="inspector-slot-name"]').text()).toBe('Work plan (WP)')
    for (const name of NOT_DRAWN) expect(planFind(english.wrapper, name).exists(), name).toBe(false)
    english.wrapper.unmount()
    const japanese = await mountPlanTab(planTarget(), 'ja')
    expect(planLineOf(japanese.wrapper).get('[data-test="inspector-slot-name"]').text()).toBe('作業計画')
    expect(planFind(japanese.wrapper, 'work-plan-progress').exists()).toBe(false)
  })

  it('draws a plan line without a document as empty with a write action, no status and no progress, and reads nothing', async () => {
    const { wrapper } = await mountPlanTab(emptyPlanCard())
    const line = planLineOf(wrapper)
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-has-document')).toBe('false')
    expect(line.classes()).toContain('is-empty')
    expect(line.attributes('data-empty')).toBe('true')
    expect(line.find('[data-test="inspector-slot-action"][data-action="write"]').exists()).toBe(true)
    expect(planFind(wrapper, 'work-plan-status').exists()).toBe(false)
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    expect(server.planReads()).toEqual([])
  })

  it('draws a plan without cards as a normal plan line in every language, with no text and no pane state', async () => {
    server.plan().steps = []
    const oldNoCards = ['계획에 카드가 없습니다', 'The plan has no cards', '計画にカードがありません']
    for (const locale of ['ko', 'en', 'ja'] as const) {
      const { wrapper } = await mountPlanTab(planTarget(), locale)
      const line = planLineOf(wrapper)
      expect(line.classes()).not.toContain('is-empty')
      expect(line.attributes('data-empty')).toBe('false')
      expect(line.get('[data-test="inspector-slot-name"]').text()).toBe(i18n.global.t('gui.inspector.workPlan.slot.plan'))
      for (const name of ['inspector-slot-open', 'inspector-slot-history', 'document-io-upload', 'document-io-download']) {
        expect(line.find(`[data-test="${name}"]`).exists(), name).toBe(true)
      }
      expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
      const text = planFind(wrapper, 'inspector-work-plan').text()
      for (const old of oldNoCards) expect(text).not.toContain(old)
      expect(planPaneState(wrapper).exists()).toBe(false)
      wrapper.unmount()
    }
    i18n.global.locale.value = 'ko'
    expect(i18n.global.te('gui.inspector.workPlan.no_cards')).toBe(false)
  })

  it('has no edit button on the plan line: the document icon and the name are the one way in', async () => {
    const { wrapper } = await mountPlanTab(planTarget())
    expect(planLineOf(wrapper).find('[data-test="inspector-slot-edit"]').exists()).toBe(false)
    expect(planLineOf(wrapper).find('[data-test="inspector-slot-open"]').exists()).toBe(true)
  })

  it.each(['graphRevision', 'conflict', 'graph', 'unassigned'] as const)('%s: shows the summary and opens the line, with queries only', async (flow) => {
    const { wrapper } = await mountPlanTab(planTarget(flow))
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    await planLineOf(wrapper).get('[data-test="inspector-slot-open"]').trigger('click')
    await settle()
    expect(openedWorkPlans()).toEqual([WP_DOC])
    expect(server.writes()).toEqual([])
  })
})
