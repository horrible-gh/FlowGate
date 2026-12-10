import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { type Reply } from '@testkit/network/apiFake'
import { forbidden, httpError, networkError, notFound, serverError, unprocessable } from '@testkit/network/httpErrors'
import { WP_DOC } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanInspectorData'
import {
  PLAN_FLOW_ID,
  passReadRetries,
  planServer,
  type PlanServer,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanTabServer'
import {
  mountPlanTab,
  openedWorkPlans,
  planFind,
  planLineOf,
  planPaneState,
  planTarget,
  resetPlanWindows,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanTabScreen'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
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

// [case, the server's refusal, the reason shown]
const REFUSALS: [string, Reply, string][] = [
  ['403', forbidden('Permission denied'), '작업계획을 볼 권한이 없습니다.'],
  ['404', notFound('Document not found'), '작업계획 문서를 찾을 수 없습니다.'],
  ['422 not a WP', unprocessable('not a work plan document.'), '작업계획 문서가 아닙니다.'],
  ['409 other', httpError(409, { detail: { code: 'busy' } }), '작업계획을 읽지 못했습니다.'],
  ['500', serverError('boom'), '작업계획을 읽지 못했습니다.'],
  ['network', networkError(), '서버에 연결하지 못했습니다.'],
]

describe('the work plan summary when the plan cannot be read', () => {
  it('shows the reason of a plan that cannot be read as a table with a retry, and the plan line still opens the document', async () => {
    Object.assign(server.plan(), { unreadable: true, revision: 4 })
    const { wrapper } = await mountPlanTab(planTarget())
    const pane = planPaneState(wrapper)
    expect(pane.attributes('data-state')).toBe('error')
    expect(pane.text()).toContain('이 작업계획은 표로 읽을 수 없습니다. 문서를 열어 원문을 확인하세요.')
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    expect(planFind(wrapper, 'inspector-work-plan').text()).not.toContain('rev 4')
    await planLineOf(wrapper).get('[data-test="inspector-slot-name"]').trigger('click')
    expect(openedWorkPlans()).toEqual([WP_DOC])
  })

  // Only a dropped connection waits: the shared API sends the read again after growing waits before it gives up.
  it.each(REFUSALS)('%s: shows the reason with a retry, the line still opens, and the retry reads again', async (_name, reply, message) => {
    const clock = fakeClock()
    server.refuse(reply)
    const { wrapper } = await mountPlanTab(planTarget())
    await passReadRetries(clock)
    await settle()
    const pane = planPaneState(wrapper)
    expect(pane.attributes('data-state')).toBe('error')
    expect(pane.text()).toContain(message)
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    await planLineOf(wrapper).get('[data-test="inspector-slot-open"]').trigger('click')
    expect(openedWorkPlans()).toEqual([WP_DOC])

    server.refuseNone()
    const readsBefore = server.planReads().length
    await planFind(wrapper, 'inspector-pane-retry').trigger('click')
    await settle()
    expect(server.planReads()).toHaveLength(readsBefore + 1)
    expect(planPaneState(wrapper).exists()).toBe(false)
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    // After a dropped connection the recovery probe is still pending: let it finish before the test ends.
    await restoreConnection(clock)
  })

  it('keeps the plan on show and says why when a read after a server event fails', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await mountPlanTab(planTarget())
    server.refuse(networkError())
    frames.emit('document_explorer_refresh', { docId: WP_DOC, groupId: PLAN_FLOW_ID })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
    expect(server.planReads()).toHaveLength(2)
    await passReadRetries(clock)
    await settle()
    const pane = planPaneState(wrapper)
    expect(pane.attributes('data-state')).toBe('error')
    expect(pane.text()).toContain('서버에 연결하지 못했습니다.')
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    server.refuseNone()
    await restoreConnection(clock)
  })

  it('shows the error with a retry and no dashed block for a failed read, and the plan line still opens', async () => {
    server.refuse(serverError('boom'))
    const { wrapper } = await mountPlanTab(planTarget())
    expect(planPaneState(wrapper).attributes('data-state')).toBe('error')
    expect(planFind(wrapper, 'inspector-pane-retry').exists()).toBe(true)
    expect(planFind(wrapper, 'work-plan-progress').exists()).toBe(false)
    await planLineOf(wrapper).get('[data-test="inspector-slot-open"]').trigger('click')
    await settle()
    expect(openedWorkPlans()).toEqual([WP_DOC])
  })
})
