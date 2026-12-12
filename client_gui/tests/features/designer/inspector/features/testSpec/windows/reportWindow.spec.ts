// The report counts all current results and lists only failures and skips; the scenario window lists all cases.
// Case commands and run history remain in their respective windows.
import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { cardUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'
import { REPORT_ROWS, STORED, confirmView, staleView } from '@testkit/seed/features/designer/inspector/features/testSpec/reportFixtures'
import { setView, testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { counts, liveRun, runRow, TS_DOC } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let server: WindowServer
let ui: WindowsUi

beforeEach(() => {
  fakeClock()
  server = testCardWindowServer()
  server.views.set(TS_DOC, confirmView())
  ui = windowsUi()
})
afterEach(() => ui.dispose())

const key = (keyName: string, target: EventTarget = document.body) => target.dispatchEvent(new KeyboardEvent('keydown', { key: keyName, bubbles: true, cancelable: true }))
const row = (w: VueWrapper, id: string) => w.get('[data-test="test-scenario-row"][data-case="' + id + '"]')
const result = (w: VueWrapper, id: string) => row(w, id).get('[data-test="test-scenario-result"]').text()
const results = (w: VueWrapper) => w.findAll('[data-test="test-scenario-row"]').map(r => r.attributes('data-result'))
const tally = (w: VueWrapper, kind: string) => w.get('[data-test="test-scenario-tally-' + kind + '"]').text()
async function openCase(w: VueWrapper, id: string) {
  await row(w, id).get('[data-test="test-scenario-open"]').trigger('click'); await settle(3)
  expect(ui.session().windows.case.caseId).toBe(id)
}

/** The server's recorded results, including the report rows' remark and evidence counts. */
const recorded = (first = 'fail', second = 'skip', third = 'not_run') => ({
  run_id: 'tr_2',
  overall_comment: 'Check the expiry notice',
  cases: [
    { case_id: 'TC-1', title: 'Expiry notice', check: 'code', result: first, open_remarks: 1, evidence: { input: 0, log: 1, output: 0, total: 1 } },
    { case_id: 'TC-2', title: 'Other device', check: 'code', result: second, open_remarks: 0, evidence: { total: 0 } },
    { case_id: 'TC-3', title: 'Mobile layout', check: 'manual', checker: 'human', result: third, open_remarks: 0, evidence: { total: 0 } },
  ],
})

describe('the report window and case commands', () => {
  it('renders recorded case results and counts, and opens the requested case or remark', async () => {
    setView(server, { scenario_report: recorded() })
    server.remarks = [{ remark_id: 'r1', case_id: 'TC-1', text: 'No notice', phase: 'test_run', state: 'open', author: { kind: 'human', name: 'Kim' } }]
    const w = await ui.render(['scenario', 'report'], null)
    expect(results(w)).toEqual(['fail', 'skip', 'not_run'])
    expect(w.findAll('[data-test="report-case"]').map(r => r.attributes('data-result'))).toEqual(['fail', 'skip'])
    expect(tally(w, 'fail')).toBe('불합격 1'); expect(tally(w, 'skip')).toBe('스킵 1')
    expect(tally(w, 'not_run')).toBe('미실시 1'); expect(tally(w, 'pass')).toBe('합격 0')
    for (const kind of ['pass', 'fail', 'skip', 'not_run']) expect(w.get('[data-test="report-tally-' + kind + '"]').text()).toBe(tally(w, kind))
    expect(row(w, 'TC-1').get('[data-test="test-scenario-evidence"]').text()).toContain('1')
    await row(w, 'TC-1').get('[data-test="test-scenario-remarks"]').trigger('click'); await settle(3)
    expect(ui.session().windows.remark.caseId).toBe('TC-1')
    await w.get('[data-test="report-case"][data-case="TC-2"] [data-test="report-case-title"]').trigger('click'); await settle(3)
    expect(w.get('[data-test="case-window-id"]').text()).toContain('Other device')
    expect(w.find('[data-test="report-gate"]').exists()).toBe(false)
  })

  it('opens cases by their row instead of the retired selection list and keyboard shortcuts', async () => {
    const w = await ui.render(['scenario', 'report'], null)
    key('j'); key('k'); await settle(2)
    expect(ui.session().windows.case.open).toBe(false)
    await w.get('[data-test="report-case"][data-case="TC-2"]').trigger('click'); await settle(3)
    expect(ui.session().windows.case.caseId).toBe('TC-2')
    ui.session().windows.report.minimized = true; await settle(2)
    key('j'); await settle(2)
    expect(ui.session().windows.case.caseId).toBe('TC-2')
  })

  it('Enter does not submit a result or execute a case from the report', async () => {
    const w = await ui.render(['scenario', 'report'], null)
    expect(w.find('[data-test="report-confirm"]').exists()).toBe(false)
    key('Enter'); await settle(2)
    key('Enter', w.get('[data-test="report-case"][data-case="TC-1"] [data-test="report-case-title"]').element); await settle(2)
    expect(server.requests('POST', '/cases/')).toHaveLength(0)
    expect(server.requests('POST', '/test-results')).toHaveLength(0)
    expect(server.requests('PATCH', '/settings')).toHaveLength(0)
  })

  it('hides retired cause decisions but retains case execution in human mode', async () => {
    server.stored.set('gn_a', { result_cause: 'human' })
    const w = await ui.render(['scenario', 'report'], null)
    for (const name of ['report-causes', 'report-confirm', 'report-reopen', 'report-reason', 'report-record']) {
      expect(w.find('[data-test="' + name + '"]').exists()).toBe(false)
    }
    await openCase(w, 'TC-1')
    expect(w.get('[data-test="case-run"]').attributes('disabled')).toBeUndefined()
    expect(w.text()).not.toContain('연결 예정')
  })

  it('reruns a selectable case from its case window while a suite-only case stays disabled', async () => {
    const w = await ui.render(['scenario', 'report'], null)
    await openCase(w, 'TC-1')
    await w.get('[data-test="case-run"]').trigger('click'); await settle(3)
    expect(server.requests('POST', '/cases/TC-1/run')).toHaveLength(1)
    await openCase(w, 'TC-2')
    const run = w.get('[data-test="case-run"]')
    expect(run.attributes('disabled')).toBeDefined()
    expect(run.attributes('title')).toBe('이 케이스는 개별 코드 실행을 지원하지 않습니다')
    await run.trigger('click'); await settle(2)
    expect(server.requests('POST', '/cases/TC-2/run')).toHaveLength(0)
  })

  it('a retried case shows its rerun in progress and keeps the stage', async () => {
    setView(server, { active_run: liveRun('retry', { selected_case_ids: ['TC-1'], reported_case_ids: [], created_at: '2026-10-11T10:00:00Z' }) })
    const w = await ui.render(['scenario', 'report'], null)
    expect(ui.session().presentation.value.stage).toBe(5)
    expect(result(w, 'TC-1')).toBe('실행 중')
    expect(result(w, 'TC-2')).toBe('스킵')
    expect(result(w, 'TC-3')).toBe('미실시')
  })

  it('records a human pass through the case window and refreshes the report tally', async () => {
    setView(server, { scenario_report: recorded() })
    server.next('enter', () => {
      setView(server, { scenario_report: recorded('fail', 'skip', 'pass'), effective_result: { summary: { overall: 'FAIL', counts: counts(1, 1, 1) }, cases: [...REPORT_ROWS, { case_id: 'TC-3', status: 'PASS' }] } })
      return apiFake.ok({ ok: true })
    })
    const w = await ui.render(['scenario', 'report'], null)
    await openCase(w, 'TC-3')
    await w.get('[data-test="case-result"]').findAll('button').find(b => b.text() === '합격')!.trigger('click'); await settle(3)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toMatchObject({ doc_id: TS_DOC, results: [{ case_id: 'TC-3', result: 'pass' }] })
    expect(result(w, 'TC-3')).toBe('합격'); expect(tally(w, 'pass')).toBe('합격 1')
    expect(w.get('[data-test="report-tally-pass"]').text()).toBe('합격 1')
    expect(w.find('[data-test="report-case"][data-case="TC-3"]').exists()).toBe(false)
    expect(result(w, 'TC-1')).toBe('불합격')
  })

  it('retains the recorded results after cancellation without permitting premature follow-up', async () => {
    setView(server, { scenario_report: recorded(), last_execution: runRow('tr_3', { status: 'cancelled', overall: null, created_at: '2026-10-11T10:00:00Z' }) })
    const w = await ui.render(['scenario', 'report'], null)
    expect(ui.session().presentation.value.stage).toBe(3)
    expect(ui.session().test.runState.value.key).toBe('cancelled')
    expect(results(w)).toEqual(['fail', 'skip', 'not_run'])
    expect(w.findAll('[data-test="report-case"]').map(r => r.attributes('data-result'))).toEqual(['fail', 'skip'])
    expect(w.find('[data-test="report-decision"]').exists()).toBe(false)
    expect(ui.session().openWindow('follow')).toBe(false)
  })

  it('a full run shows running cases without gate or decisions', async () => {
    setView(server, { active_run: liveRun('run-all', { selected_case_ids: ['TC-1', 'TC-2'], reported_case_ids: ['TC-1'], created_at: '2026-10-11T10:00:00Z' }) })
    const w = await ui.render(['scenario', 'report'], null)
    expect(ui.session().test.runState.value).toMatchObject({ active: true, done: 1, total: 2 })
    expect(w.find('[data-test="report-gate"]').exists()).toBe(false)
    expect(w.find('[data-test="report-decision"]').exists()).toBe(false)
    expect(result(w, 'TC-2')).toBe('실행 중')
    expect(result(w, 'TC-3')).toBe('미실시')
  })
})

describe('the recorded report and its comment', () => {
  it('uses the stored observations of stale results, not the effective not-run projection', async () => {
    server.views.set(TS_DOC, staleView({ scenario_report: recorded('fail', 'pass', 'not_run') }))
    const w = await ui.render(['scenario', 'report'], null)
    expect(ui.session().test.runState.value.key).toBe('stale')
    expect(results(w)).toEqual(['fail', 'pass', 'not_run'])
    expect(w.findAll('[data-test="report-case"]').map(r => r.attributes('data-result'))).toEqual(['fail'])
    expect(row(w, 'TC-1').get('[data-test="test-scenario-evidence"]').text()).toContain('1')
  })

  it('projects observations onto current cases and omits deleted cases while preserving the stored run history', async () => {
    server.views.set(TS_DOC, staleView({
      cases: [{ case_id: 'TC-1', title: 'New expiry', category: 'normal', requirement: 'R §9', execution_mode: 'automated', required: true, procedure: 'Run', expected: 'New notice', check_points: 'c', automation_ref: 'tests/new.py::test_9' }],
      scenario_report: { cases: [{ case_id: 'TC-1', title: 'New expiry', result: 'fail' }] },
    }))
    const w = await ui.render(['scenario', 'report'], null)
    expect(w.findAll('[data-test="test-scenario-row"]').map(r => r.attributes('data-case'))).toEqual(['TC-1'])
    expect(row(w, 'TC-1').text()).toContain('New expiry')
    expect(result(w, 'TC-1')).toBe('불합격')
    expect(w.text()).not.toContain('Old deleted case')
    expect(server.views.get(TS_DOC)!.latest_result).toMatchObject({ cases: STORED })
  })

  it('a new run shows running state for selected cases without displaying old execution text or filenames', async () => {
    setView(server, {
      effective_result: { summary: { overall: 'FAIL', counts: counts(1, 1, 0, 1) }, cases: [
        { case_id: 'TC-1', status: 'FAIL', actual: 'Old failure', evidence: [{ kind: 'log', value: 'old.log' }] },
        { case_id: 'TC-2', status: 'PASS', actual: 'Old pass', evidence: [{ kind: 'log', value: 'pass.log' }] }] },
      active_run: liveRun('run-all', { selected_case_ids: ['TC-1', 'TC-2'], reported_case_ids: [], created_at: '2026-10-11T10:00:00Z' }),
    })
    const w = await ui.render(['scenario', 'report'], null)
    expect(ui.session().test.runState.value).toMatchObject({ done: 0, total: 2 })
    expect(result(w, 'TC-1')).toBe('실행 중'); expect(result(w, 'TC-2')).toBe('실행 중')
    for (const old of ['Old failure', 'Old pass', 'old.log', 'pass.log']) expect(w.text()).not.toContain(old)
  })

  for (const [name, ended] of [
    ['cancelled', { status: 'cancelled', overall: null }],
    ['prepare_failed', { status: 'failed', overall: null, prepare_refused: { error: 'runner_missing' } }],
    ['execution_failed', { status: 'failed', overall: null, error: 'runner_crashed' }],
  ] as const) {
    it(`after a valid result and a later ${name} run, the Inspector reports the attempt and preserves history numbering`, async () => {
      const at = '2026-10-10T10:02:00Z'
      const stored = runRow('tr_2', { overall: 'FAIL', summary: { counts: counts(0, 1, 1, 1) }, created_at: '2026-10-10T10:00:00Z', finished_at: at })
      const later = runRow('tr_3', { ...ended, created_at: '2026-10-11T10:00:00Z', finished_at: '2026-10-11T10:01:00Z' })
      setView(server, { scenario_report: recorded(), latest_result: { ...stored, cases: STORED }, last_execution: later, run_history: [later, stored, runRow('tr_1')] })
      const card = cardUi()
      const w = await card.render()
      expect(card.contexts.one.presentation.value.stage).toBe(3)
      expect(card.contexts.one.test.runState.value).toMatchObject({ key: name, runId: 'tr_3' })
      expect(card.contexts.one.scenarioRows.value.map(row => row.result)).toEqual(['fail', 'skip', 'not_run'])
      await w.get('[data-test="test-card-run-history"]').trigger('click'); await settle(3)
      expect(Array.from(document.querySelectorAll('[data-test="test-spec-history-row"]')).map(r => [r.getAttribute('data-run'), r.getAttribute('data-number')])).toEqual([['tr_3', '3'], ['tr_2', '2'], ['tr_1', '1']])
    })
  }

  it('saves only the changed overall comment and reloads the result list', async () => {
    setView(server, { scenario_report: recorded() })
    server.next('enter', () => {
      setView(server, { scenario_report: { ...recorded(), overall_comment: 'Reviewed again' } })
      return apiFake.ok({ ok: true })
    })
    const w = await ui.render(['scenario', 'report'], null)
    const input = w.get('[data-test="report-comment-input"]'), save = w.get('[data-test="report-comment-save"]')
    expect(input.element).toHaveProperty('value', 'Check the expiry notice')
    expect(save.attributes('disabled')).toBeDefined()
    await input.setValue('Reviewed again'); await settle(2)
    expect(w.get('[data-test="report-comment-save"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="report-comment-save"]').trigger('click'); await settle(3)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toEqual({ doc_id: TS_DOC, results: [], overall_comment: 'Reviewed again' })
    expect(results(w)).toEqual(['fail', 'skip', 'not_run'])
    expect(w.findAll('[data-test="report-case"]').map(r => r.attributes('data-result'))).toEqual(['fail', 'skip'])
    expect(w.get('[data-test="report-comment-save"]').attributes('disabled')).toBeDefined()
  })

  it('keeps an unsaved overall comment and shows refusal when the server rejects it', async () => {
    setView(server, { scenario_report: recorded() })
    server.next('enter', httpError(409, { error: 'conflict' }))
    const w = await ui.render(['scenario', 'report'], null)
    await w.get('[data-test="report-comment-input"]').setValue('My unsaved comment')
    await w.get('[data-test="report-comment-save"]').trigger('click'); await settle(3)
    expect(w.get('[data-test="report-comment-input"]').element).toHaveProperty('value', 'My unsaved comment')
    expect(w.get('[data-test="report-comment-failed"]').exists()).toBe(true)
    expect(w.get('[data-test="report-comment-save"]').attributes('disabled')).toBeUndefined()
  })
})
