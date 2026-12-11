// The report window: the result bar, the cases and their keys, the decisions a cause offers (rerun, confirm, a human pass)
// and what stays unimplemented, the previous result (stale, rewritten, cancelled, failed runs) and a full run in progress.
import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { documentHistoryWhen } from '@/features/documentWindow'
import { apiFake } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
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
const detailCase = (w: VueWrapper) => w.get('[data-test="report-detail"]').attributes('data-case')

describe('the report window: the confirmation list', () => {
  it('renders the result bar, legend, gate and the confirmation list with the first pending case selected', async () => {
    const w = await ui.render(['report'], null)
    expect(w.get('[data-test="report-tag"]').text()).toBe('확인 필요 3')
    expect(w.get('[data-test="report-big"]').text()).toContain('3')
    expect(w.findAll('[data-test="report-cell"]').map((cell) => cell.attributes('data-state'))).toEqual(['fail', 'blocked', 'not_run'])
    expect(w.get('[data-test="report-gate"]').text()).toContain('다음 단계 중단')
    expect(w.findAll('[data-test="report-gate-case"]').map((item) => item.text())).toEqual(['TC-1', 'TC-2'])
    expect(w.get('[data-test="report-filter"] [aria-checked="true"]').text()).toContain('확인 필요')
    expect(detailCase(w)).toBe('TC-1'); expect(w.get('[data-test="report-actual"]').text()).toContain('No notice')
    expect(w.get('[data-test="report-command"]').text()).toBe('—'); expect(w.get('[data-test="report-detail"]').text()).not.toContain('실행 대상')
    expect(w.get('[data-test="report-evidence"]').text()).toContain('log_tc1.txt')
    await w.findAll('[data-test="report-gate-case"]')[1].trigger('click')
    expect(detailCase(w)).toBe('TC-2')
  })

  it('J/K move inside the current list, and keys are ignored while minimized', async () => {
    const w = await ui.render(['report'], null)
    key('j'); await settle(2); expect(detailCase(w)).toBe('TC-2')
    key('j'); key('j'); await settle(2); expect(detailCase(w)).toBe('TC-3')
    key('k'); await settle(2); expect(detailCase(w)).toBe('TC-2')
    ui.session().windows.report.minimized = true; await settle(2)
    key('k'); ui.session().windows.report.minimized = false; await settle(2); expect(detailCase(w)).toBe('TC-2')
  })

  it('Enter sends nothing while its primary action is disabled (AI confirmation is not connected), nor from a focused button', async () => {
    const w = await ui.render(['report'], null)
    expect(w.find('[data-test="report-confirm"]').exists()).toBe(false)
    expect(w.text()).not.toContain('연결 예정')
    key('Enter'); await settle(2)
    key('Enter', w.get('[data-test="report-runs"]').element); await settle(2)
    expect(server.requests('POST', '/cases/')).toHaveLength(0)
    expect(server.requests('POST', '/test-results')).toHaveLength(0)
    expect(server.requests('PATCH', '/settings')).toHaveLength(0)
  })

  it('hides unimplemented decisions and keeps the implemented retry in human mode', async () => {
    server.stored.set('gn_a', { result_cause: 'human' })
    const w = await ui.render(['report'], null)
    const options = w.findAll('[data-test="report-causes"] [data-test="inspector-segment-option"]')
    expect(options.map((option) => option.text())).toEqual(['환경 문제'])
    expect(options[0].attributes('disabled')).toBeUndefined()
    for (const name of ['report-confirm', 'report-reopen', 'report-reason', 'report-record']) {
      expect(w.find(`[data-test="${name}"]`).exists()).toBe(false)
    }
    expect(w.text()).not.toContain('연결 예정')
  })

  it('Environment issue reruns a case_selectable case through the session; a suite_only case stays disabled and sends nothing', async () => {
    const w = await ui.render(['report'], null)
    await w.get('[data-test="report-other"]').trigger('click')
    await w.get('[data-test="report-cause"][data-cause="env"]').trigger('click'); await settle(3)
    expect(server.requests('POST', '/cases/TC-1/run')).toHaveLength(1)
    await w.findAll('[data-test="report-row"]')[1].trigger('click')
    await w.get('[data-test="report-other"]').trigger('click')
    const env = w.get('[data-test="report-cause"][data-cause="env"]')
    expect(env.attributes('disabled')).toBeDefined(); expect(env.attributes('title')).toBe('이 케이스는 개별 코드 실행을 지원하지 않습니다')
    await env.trigger('click'); await settle(2)
    expect(server.requests('POST', '/cases/TC-2/run')).toHaveLength(0)
  })

  it('a retried case shows its rerun in progress and keeps the stage', async () => {
    setView(server, { active_run: liveRun('retry', { selected_case_ids: ['TC-1'], reported_case_ids: [], created_at: '2026-10-11T10:00:00Z' }) })
    const w = await ui.render(['report'], null)
    expect(ui.session().presentation.value.stage).toBe(5)
    expect(w.get('[data-test="report-decision"]').text()).toContain('이 케이스 재실행 중')
  })

  it('a human check passes through the existing result path and selects the next pending case', async () => {
    server.next('enter', (request) => {
      setView(server, { effective_result: { summary: { overall: 'FAIL', counts: counts(1, 1, 1) }, cases: [...REPORT_ROWS, { case_id: 'TC-3', status: 'PASS' }] } })
      return apiFake.ok({ ok: true })
    })
    const w = await ui.render(['report'], 'TC-3')
    expect(detailCase(w)).toBe('TC-3'); expect(w.find('[data-test="report-attach"]').exists()).toBe(false)
    await w.get('[data-test="report-manual-pass"]').trigger('click'); await settle(3)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toMatchObject({ doc_id: TS_DOC, results: [{ case_id: 'TC-3', status: 'PASS' }] })
    expect(detailCase(w)).toBe('TC-1')
  })

  it('a previous result after a cancelled run is read only: no decision area and no follow-up', async () => {
    setView(server, { last_execution: runRow('tr_3', { status: 'cancelled', overall: null, created_at: '2026-10-11T10:00:00Z' }) })
    const w = await ui.render(['report'], null)
    expect(ui.session().presentation.value.stage).toBe(3)
    expect(w.get('[data-test="report-tag"]').text()).toBe('이전 결과 · 마지막 실행 취소됨')
    expect(w.find('[data-test="report-read-only"]').exists()).toBe(true)
    expect(w.find('[data-test="report-decision"]').exists()).toBe(false); expect(w.find('[data-test="report-follow"]').exists()).toBe(false)
    expect(ui.session().openWindow('follow')).toBe(false)
  })

  it('a full run shows progress without gate or decisions', async () => {
    setView(server, { active_run: liveRun('run-all', { selected_case_ids: ['TC-1', 'TC-2'], reported_case_ids: ['TC-1'], created_at: '2026-10-11T10:00:00Z' }) })
    const w = await ui.render(['report'], null)
    expect(w.get('[data-test="report-tag"]').text()).toBe('실행 중 1/2')
    expect(w.find('[data-test="report-gate"]').exists()).toBe(false); expect(w.find('[data-test="report-decision"]').exists()).toBe(false)
    expect(w.findAll('[data-test="report-cell"]').map((cell) => cell.attributes('data-state'))).toEqual(['running', 'running', 'queued'])
  })
})

describe('the report window: a previous result and a run in progress', () => {
  it('a stale previous result shows the stored failure, actual, evidence and gate, not the effective NOT_RUN rows', async () => {
    server.views.set(TS_DOC, staleView())
    const w = await ui.render(['report'], null)
    expect(w.get('[data-test="report-tag"]').text()).toBe('이전 결과 · 소스 변경')
    expect(w.findAll('[data-test="report-cell"]').map((cell) => cell.attributes('data-state'))).toEqual(['fail', 'pass', 'not_run'])
    expect(w.get('[data-test="report-gate"]').text()).toContain('다음 단계 중단')
    expect(w.findAll('[data-test="report-gate-case"]').map((item) => item.text())).toEqual(['TC-1'])
    expect(detailCase(w)).toBe('TC-1')
    expect(w.get('[data-test="report-actual"]').text()).toContain('Old failure'); expect(w.get('[data-test="report-evidence"]').text()).toContain('old.log')
    expect(w.find('[data-test="report-decision"]').exists()).toBe(false)
  })

  it('a rewritten scenario does not lend its title, requirement or code to the previous result; deleted cases stay listed', async () => {
    server.views.set(TS_DOC, staleView({ cases: [{ case_id: 'TC-1', title: 'New expiry', category: 'normal', requirement: 'R §9', execution_mode: 'automated', required: true, procedure: 'Run', expected: 'New notice', check_points: 'c', automation_ref: 'tests/new.py::test_9' }] }))
    const w = await ui.render(['report'], null)
    expect(w.findAll('[data-test="report-row"]').map((row) => row.attributes('data-case'))).toEqual(['TC-1', 'TC-2', 'TC-3'])
    const detail = w.get('[data-test="report-detail"]').text()
    expect(detail).toContain('Old expiry'); expect(detail).toContain('Old notice')
    expect(detail).not.toContain('New expiry'); expect(detail).not.toContain('R §9'); expect(detail).not.toContain('tests/new.py::test_9')
  })

  it('a new full run over an earlier FAIL / PASS with evidence shows running and queued cells with no earlier actual or evidence', async () => {
    setView(server, {
      effective_result: { summary: { overall: 'FAIL', counts: counts(1, 1, 0, 1) }, cases: [
        { case_id: 'TC-1', status: 'FAIL', actual: 'Old failure', evidence: [{ kind: 'log', value: 'old.log' }] },
        { case_id: 'TC-2', status: 'PASS', actual: 'Old pass', evidence: [{ kind: 'log', value: 'pass.log' }] }] },
      active_run: liveRun('run-all', { selected_case_ids: ['TC-1', 'TC-2'], reported_case_ids: [], created_at: '2026-10-11T10:00:00Z' }),
    })
    const w = await ui.render(['report'], null)
    expect(w.get('[data-test="report-tag"]').text()).toBe('실행 중 0/2')
    for (const id of ['TC-1', 'TC-2']) {
      await w.get(`[data-test="report-row"][data-case="${id}"]`).trigger('click')
      expect(detailCase(w)).toBe(id)
      expect(w.get('[data-test="report-actual"]').text()).toContain('실행 중')
      expect(w.find('[data-test="report-evidence"]').exists()).toBe(false)
    }
    expect(w.text()).not.toContain('Old failure'); expect(w.text()).not.toContain('Old pass')
    expect(w.text()).not.toContain('old.log'); expect(w.text()).not.toContain('pass.log')
  })

  // A run that ended without a valid result: the title, the result head and the highlighted run name the shown result.
  for (const [name, ended] of [
    ['cancelled', { status: 'cancelled', overall: null }],
    ['prepare_failed', { status: 'failed', overall: null, prepare_refused: { error: 'runner_missing' } }],
    ['execution_failed', { status: 'failed', overall: null, error: 'runner_crashed' }],
  ] as const) {
    it(`after a valid result and a later ${name} run, the title, result head and highlighted run name the shown result`, async () => {
      const at = '2026-10-10T10:02:00Z'
      const result = runRow('tr_2', { overall: 'FAIL', summary: { counts: counts(0, 1, 1, 1) }, created_at: '2026-10-10T10:00:00Z', finished_at: at })
      const later = runRow('tr_3', { ...ended, created_at: '2026-10-11T10:00:00Z', finished_at: '2026-10-11T10:01:00Z' })
      setView(server, { latest_result: { ...result, cases: STORED }, last_execution: later, run_history: [later, result, runRow('tr_1')] })
      const w = await ui.render(['report'], null)
      expect(ui.session().presentation.value.stage).toBe(3)
      expect(w.get('[data-test="report-tag"]').text()).toBe(`이전 결과 · 마지막 실행 ${{ cancelled: '취소됨', prepare_failed: '준비 실패', execution_failed: '실패' }[name]}`)
      const when = documentHistoryWhen(at)
      expect(w.get('[data-test="report-runs"]').text()).toBe(`↺ 실행 #2 · ${when} ▾`)
      expect(w.get('[data-test="report-summary"]').text().startsWith(`#2 · ${when} · `)).toBe(true)
      await w.get('[data-test="report-runs"]').trigger('click')
      const rows = w.findAll('[data-test="report-run-row"]')
      expect(rows.map((row) => row.text().split(' · ')[0])).toEqual(['#3', '#2', '#1'])
      const current = rows.filter((row) => row.classes('current'))
      expect(current).toHaveLength(1); expect(current[0].text().startsWith('#2 · ')).toBe(true); expect(current[0].text()).toContain(when)
    })
  }
})
