import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { WORK_PLAN_EVENTS } from '@/features/designer/inspector/features/workPlan/useWorkPlan'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'
import {
  OTHER_WP_DOC,
  OTHER_WP_NODE,
  WP_DOC,
  pairRows,
  planSteps,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanInspectorData'
import { NEW_TASK_DOC, PLAN_FLOW_ID, planServer, type PlanServer } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanTabServer'
import {
  mountPlanTab,
  openedWorkPlans,
  planFind,
  planLineOf,
  planTarget,
  resetPlanWindows,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanTabScreen'
import { fakeClock } from '@testkit/time/fakeClock'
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

/** The summary on screen with a clock, and a way to let a server frame through the coalescing window. */
async function openTab() {
  const clock = fakeClock()
  const screen = await mountPlanTab(planTarget())
  const receive = async (type: string, docId: string | null, groupId: string | null = PLAN_FLOW_ID) => {
    screen.frames.emit(type, { docId, groupId })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
  }
  return { ...screen, clock, receive }
}

describe('the work plan summary following the server events', () => {
  it('listens to the plan refresh and review events only', () => {
    expect([...WORK_PLAN_EVENTS].sort()).toEqual(['doc_review_status_changed', 'document_explorer_refresh', 'group_view_refresh'])
  })

  it('reads the plan again when it was saved elsewhere', async () => {
    const { wrapper, receive } = await openTab()
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    Object.assign(server.plan(), { revision: 4, steps: [...planSteps(), ...pairRows('T', 'TR', 3)] })
    await receive('document_explorer_refresh', WP_DOC)
    expect(server.planReads()).toHaveLength(2)
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
  })

  it('reads the plan again after a group view refresh of the plan', async () => {
    const { receive } = await openTab()
    await receive('group_view_refresh', WP_DOC)
    expect(server.planReads()).toHaveLength(2)
  })

  it('reads the plan again when a document of the same Flow is added, since a card may have started', async () => {
    const { wrapper, receive } = await openTab()
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    server.plan().started = ['D#1', 'T#1']
    await receive('document_explorer_refresh', NEW_TASK_DOC)
    expect(server.planReads()).toHaveLength(2)
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
  })

  it('reads the plan again when the plan was reviewed', async () => {
    const { receive } = await openTab()
    await receive('doc_review_status_changed', WP_DOC)
    expect(server.planReads()).toHaveLength(2)
  })

  it('reads once for two frames within the window, and not before the window has passed', async () => {
    const { frames, clock } = await openTab()
    frames.emit('document_explorer_refresh', { docId: WP_DOC, groupId: PLAN_FLOW_ID })
    frames.emit('group_view_refresh', { docId: WP_DOC, groupId: PLAN_FLOW_ID })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS - 1)
    await settle()
    expect(server.planReads()).toHaveLength(1)
    await clock.advance(1)
    await settle()
    expect(server.planReads()).toHaveLength(2)
  })

  it('ignores the review of another document, the refresh of another Flow and events the summary does not hear', async () => {
    const { wrapper, receive } = await openTab()
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    await receive('doc_review_status_changed', NEW_TASK_DOC)
    await receive('document_explorer_refresh', 'flowgate.v02.0049.0002-T', 'flowgate.v02.0049')
    await receive('group_view_refresh', null, 'flowgate.v02.0049')
    await receive('ai_invoke_finished', WP_DOC)
    await receive('qna_q_registered', WP_DOC)
    expect(server.planReads()).toHaveLength(1)
  })

  it('reads the plan again after a Flow-level refresh without a document id', async () => {
    const { receive } = await openTab()
    await receive('group_view_refresh', null)
    expect(server.planReads()).toHaveLength(2)
  })

  it('reads the plan again after a reconnect of the event stream', async () => {
    const { frames, clock } = await openTab()
    frames.reconnect()
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
    expect(server.planReads()).toHaveLength(2)
  })

  it('does not let a late answer of the previous Node cover the new Node', async () => {
    const release = server.holdNextRead(WP_DOC)
    const { wrapper } = await mountPlanTab(planTarget())
    await wrapper.setProps({ target: planTarget('sequence', OTHER_WP_NODE) })
    await settle()
    expect(planLineOf(wrapper).attributes('data-doc')).toBe(OTHER_WP_DOC)
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    release()
    await settle()
    expect(planLineOf(wrapper).attributes('data-doc')).toBe(OTHER_WP_DOC)
    expect(planFind(wrapper, 'inspector-work-plan').attributes('data-status')).toBe('ready')
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    await planLineOf(wrapper).get('[data-test="inspector-slot-open"]').trigger('click')
    expect(openedWorkPlans()).toEqual([OTHER_WP_DOC])
    expect([server.planReads(WP_DOC).length, server.planReads(OTHER_WP_DOC).length]).toEqual([1, 1])
  })
})
