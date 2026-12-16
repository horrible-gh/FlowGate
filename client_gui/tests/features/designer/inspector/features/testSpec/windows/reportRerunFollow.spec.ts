// A rerun of a confirmation target, judged when the run-finished event reloads the result (the pass, the failing rerun
// and the cancelled one), and the follow-up window: it opens only after confirmation is complete, shows the result line
// and the scope, writes the shared scope setting, and stays locked for a read-only card.
import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cardUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { RERUN_ROWS, completeView, confirmView, rerunView } from '@testkit/seed/features/designer/inspector/features/testSpec/reportFixtures'
import { testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { counts, liveRun, runRow, TS_DOC } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'

installInspectorFeatureMessages()

let server: WindowServer
let ui: WindowsUi
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  server = testCardWindowServer()
  server.views.set(TS_DOC, confirmView())
  ui = windowsUi()
})
afterEach(() => ui.dispose())

const caseRow = (w: VueWrapper, id: string) => w.get('[data-test="test-scenario-row"][data-case="' + id + '"]')
const result = (w: VueWrapper, id: string) => caseRow(w, id).get('[data-test="test-scenario-result"]').text()

/** The rerun of one case: the run is live until the run-finished event reloads the result. */
const startRun = (caseId: string) => () => {
  const run = liveRun('retry', { selected_case_ids: [caseId], reported_case_ids: [], created_at: '2026-10-11T10:00:00Z' })
  const view = server.views.get(TS_DOC)!
  Object.assign(view, { active_run: run, last_execution: run, run_history: [run, ...(view.run_history as unknown[])] })
  return apiFake.ok({ run_id: 'retry', status: 'running' })
}

describe('a rerun of a confirmation target, judged when the run-finished event reloads the result', () => {
  let frames: ProjectEventFrames
  beforeEach(() => {
    server.views.set(TS_DOC, rerunView())
    frames = projectEventFrames()
  })

  async function rerunTc2() {
    server.next('retry', startRun('TC-2'))
    const w = await ui.render(['scenario', 'report'], null); frames.open()
    await w.get('[data-test="report-case"][data-case="TC-2"] [data-test="report-case-title"]').trigger('click'); await settle(3)
    expect(ui.session().windows.case.caseId).toBe('TC-2')
    await w.get('[data-test="case-run"]').trigger('click'); await settle(3)
    expect(server.requests('POST', '/cases/TC-2/run')).toHaveLength(1)
    expect(ui.session().windows.case.caseId).toBe('TC-2')
    expect(result(w, 'TC-2')).toBe('실행 중')
    expect(result(w, 'TC-1')).toBe('불합격')
    return w
  }

  async function finish(status: string, tc2: string) {
    const ended = runRow('retry', { status, overall: status === 'cancelled' ? null : tc2, selected_case_ids: ['TC-2'], reported_case_ids: status === 'cancelled' ? [] : ['TC-2'], created_at: '2026-10-11T10:00:00Z' })
    const view = server.views.get(TS_DOC)!
    Object.assign(view, { active_run: null, last_execution: ended, run_history: [ended, ...(view.run_history as unknown[]).slice(1)] })
    if (status !== 'cancelled') {
      Object.assign(view, { effective_result: { summary: { overall: 'FAIL', counts: counts(tc2 === 'PASS' ? 1 : 0, tc2 === 'PASS' ? 1 : 2, 0, 1) },
        cases: [RERUN_ROWS[0], { ...RERUN_ROWS[1], status: tc2, actual: tc2 === 'PASS' ? 'ok' : 'Still failing' }] } })
    }
    frames.emit('test_run_finished', { docId: TS_DOC, groupId: ui.target.value.flowId })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS); await settle(3)
  }

  it('a passed rerun updates only its case result while unchecked cases remain available', async () => {
    const w = await rerunTc2()
    await finish('passed', 'PASS')
    expect(ui.session().presentation.value.stage).toBe(5)
    expect(result(w, 'TC-2')).toBe('합격')
    expect(w.find('[data-test="report-case"][data-case="TC-2"]').exists()).toBe(false)
    expect(result(w, 'TC-1')).toBe('불합격')
    expect(result(w, 'TC-3')).toBe('미실시')
    expect(ui.session().windows.case.caseId).toBe('TC-2')
    await caseRow(w, 'TC-3').get('[data-test="test-scenario-open"]').trigger('click'); await settle(3)
    expect(ui.session().windows.case.caseId).toBe('TC-3')
  })

  it('a passed rerun refreshes the shared list counts without sending a result entry', async () => {
    const w = await rerunTc2()
    await finish('passed', 'PASS')
    expect(w.get('[data-test="test-scenario-tally-pass"]').text()).toBe('합격 1')
    expect(w.get('[data-test="test-scenario-tally-not_run"]').text()).toBe('미실시 1')
    expect(w.get('[data-test="test-scenario-tally-fail"]').text()).toBe('불합격 1')
    expect(w.get('[data-test="report-tally-pass"]').text()).toBe('합격 1')
    expect(w.get('[data-test="report-tally-fail"]').text()).toBe('불합격 1')
    expect(server.requests('POST', '/test-results')).toHaveLength(0)
  })

  it('a failing rerun keeps the case open and the recorded failure visible', async () => {
    const w = await rerunTc2()
    await finish('passed', 'FAIL')
    expect(ui.session().windows.case.caseId).toBe('TC-2')
    expect(result(w, 'TC-2')).toBe('불합격')
    expect(ui.session().rows.value.find(row => row.caseId === 'TC-2')?.actual).toBe('Still failing')
  })

  it('a cancelled rerun removes the running mark and retains the recorded failure', async () => {
    const w = await rerunTc2()
    await finish('cancelled', 'FAIL')
    expect(ui.session().windows.case.caseId).toBe('TC-2')
    expect(ui.session().view.value?.lastExecution?.status).toBe('cancelled')
    expect(result(w, 'TC-2')).toBe('불합격')
    expect(ui.session().presentation.value.stage).toBe(5)
  })
})

describe('the follow-up window', () => {
  it('opens after report confirmation and shows the result line and scope', async () => {
    server.views.set(TS_DOC, completeView())
    const w = await ui.render(['report'], null)
    expect(w.get('[data-test="report-tally-pass"]').text()).toBe('합격 3')
    expect(ui.session().presentation.value.canFollow).toBe(true)
    expect(ui.session().openWindow('follow')).toBe(true); await settle(3)
    expect(ui.session().windows.follow.open).toBe(true)
    expect(w.get('[data-test="follow-result"]').text()).toContain('통과 3 · 실패 0 · 막힘 0 · 미실행 0')
    expect(w.get('[data-test="follow-scope"] [aria-checked="true"]').text()).toBe('결함 요약')
    expect(w.find('[data-test="follow-empty"]').exists()).toBe(true)
  })

  it('a scope change writes the shared card setting and the session holds the new value', async () => {
    server.views.set(TS_DOC, completeView())
    const w = await ui.render(['follow'], null)
    await w.get('[data-test="follow-scope"] [data-value="full"]').trigger('click'); await settle(3)
    expect(server.requests('PATCH', '/nodes/gn_a/settings').at(-1)!.body).toMatchObject({ field: 'follow_scope', value: 'full' })
    expect(ui.session().settings.node.value?.fields.follow_scope.value).toBe('full')
    expect(w.get('[data-test="follow-scope"] [aria-checked="true"]').text()).toBe('요약 + 로그 · 증거')
  })

  it('a refused scope change returns to the server value and shows the failure icon', async () => {
    server.views.set(TS_DOC, completeView())
    server.next('setting', httpError(409, { detail: { code: 'conflict', message: 'Server says no' } }))
    const w = await ui.render(['follow'], null)
    await w.get('[data-test="follow-scope"] [data-value="full"]').trigger('click'); await settle(3)
    expect(w.get('[data-test="follow-scope"] [aria-checked="true"]').text()).toBe('결함 요약')
    expect(w.get('[data-test="follow-scope-failure"]').attributes('title')).toContain('범위를 저장하지 못했습니다')
  })

  it('a read-only card keeps the scope locked with its reason and sends nothing', async () => {
    server.views.set(TS_DOC, completeView())
    ui.target.value = { ...ui.target.value, readOnly: 'revision', viewsLatest: false }
    const w = await ui.render(['follow'], null)
    expect(w.get('[data-test="follow-scope"] [data-value="full"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-test="follow-scope-reason"]').text()).toContain('읽기 전용')
    await w.get('[data-test="follow-scope"] [data-value="full"]').trigger('click'); await settle(2)
    expect(server.requests('PATCH', '/settings')).toHaveLength(0)
  })

  it('the report section card opens the follow-up window once confirmation is complete', async () => {
    server.views.set(TS_DOC, completeView())
    const card = cardUi()
    const w = await card.render()
    await w.get('[data-test="test-card-follow"]').trigger('click'); await settle(3)
    expect(card.contexts.one.windows.follow.open).toBe(true)
  })

  it('cannot open before confirmation is complete', async () => {
    await ui.render([], null)
    expect(ui.session().openReason('follow')).toBe('guard.no_result'); expect(ui.session().openWindow('follow')).toBe(false)
  })
})
