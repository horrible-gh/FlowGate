// The scenario window: the case table and its summary, the review history, the whole rewrite's gate, the result marks, and
// the raw source editor (its saves, refusals, conflicts and the format errors it keeps).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { fullCases, savedWith, setView, testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { liveRun } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { documentHistoryWhen } from '@/features/documentWindow'
import i18n from '@shared/i18n'

installInspectorFeatureMessages()

let server: WindowServer
let ui: WindowsUi

beforeEach(() => {
  fakeClock()
  server = testCardWindowServer()
  ui = windowsUi()
})
afterEach(() => ui.dispose())

/** The card document POSTs since the test began (`revisions`, `test-spec/revisions`, …). */
const documentPosts = () => apiFake.requests
  .filter((request) => request.method === 'POST' && request.path.includes('/document/'))
  .map((request) => request.path.slice(request.path.indexOf('/document/') + '/document/'.length))

describe('the scenario list', () => {
  it('shows not-run results for cases with no result instead of empty cells', async () => {
    setView(server, { latest_result: null, effective_result: null, last_execution: null, active_run: null, run_history: [] })
    const w = await ui.render(['scenario'])
    const rows = w.findAll('[data-test="test-scenario-row"]')
    expect(rows).toHaveLength(2)
    for (const row of rows) {
      expect(row.attributes('data-result')).toBe('not_run')
      expect(row.get('[data-test="test-scenario-execution"]').text()).toBe('미실시')
      expect(row.get('[data-test="test-scenario-result"]').text()).toBe('미실시')
    }
    expect(ui.session().presentation.value.canFollow).toBe(false)
  })

  it('renders the shared case list without the obsolete author column and opens the selected case through the session', async () => {
    const w = await ui.render(['scenario'])
    expect(w.findAll('thead th').map(th => th.text())).toEqual(['케이스ID', '제목', '실시', '결과', '첨부', ''])
    expect(w.findAll('[data-test="test-scenario-row"]')).toHaveLength(2)
    expect(w.get('[data-case="TC-1"]').text()).toContain('Sort')
    expect(w.get('[data-case="TC-2"]').text()).toContain('Manual')
    await w.get('[data-case="TC-2"] [data-test="test-scenario-open"]').trigger('click')
    expect(ui.session().windows.case.open).toBe(true); expect(ui.session().windows.case.caseId).toBe('TC-2')
    expect(w.get('[data-test="scenario-add"]').attributes('disabled')).toBeUndefined()
  })

  it('shows a recorded AI check as executed with its recorder; its review result waits for the review', async () => {
    setView(server, {
      cases: [fullCases()[0], { ...fullCases()[1], execution_mode: 'ai', check: 'manual', checker: 'ai' }],
      scenario_report: { cases: [{ case_id: 'TC-2', title: 'Manual', check: 'manual', checker: 'ai', result: 'pass',
        result_by: { kind: 'ai', name: 'AI verifier' }, open_remarks: 0, resolved_remarks: 0,
        evidence: { input: 0, log: 1, output: 0, total: 1 } }] },
    })
    const w = await ui.render(['scenario'])
    const row = w.get('[data-case="TC-2"]')
    expect(row.attributes('data-result')).toBe('pass')
    expect(row.attributes('data-execution')).toBe('done')
    expect(row.get('[data-test="test-scenario-execution"]').text()).toBe('실시')
    expect(row.get('[data-test="test-scenario-execution"]').attributes('title')).toBe('AI verifier')
    expect(row.get('[data-test="test-scenario-result"]').text()).toBe('미실시')
    expect(row.get('[data-test="test-scenario-evidence"]').text()).toContain('1')
    expect(w.get('[data-test="test-scenario-tally-pass"]').text()).toBe('합격 0')
    expect(w.get('[data-test="test-scenario-tally-not_run"]').text()).toBe('미실시 2')
  })

  it.each(['ko', 'en', 'ja'] as const)('sums the review results with translated labels in %s; broken and skipped only when there are any', async (locale) => {
    setView(server, { cases: [fullCases()[0]], latest_result: null, effective_result: null, last_execution: null, run_history: [] })
    const w = await ui.render(['scenario'], null, locale)
    const key = 'gui.document_window.test.scenario.'
    const tally = (result: string) => w.get('[data-test="test-scenario-tally-' + result + '"]').text()
    expect(w.get('.tsl-count').text()).toBe(i18n.global.t(key + 'count', { n: 1 }))
    for (const result of ['pass', 'fail', 'not_run']) {
      expect(tally(result)).toBe(i18n.global.t(key + 'result_' + result) + (result === 'not_run' ? ' 1' : ' 0'))
    }
    expect(w.find('[data-test="test-scenario-tally-skip"]').exists()).toBe(false)
    expect(w.find('[data-test="test-scenario-tally-broken"]').exists()).toBe(false)
    expect(w.find('[data-test="test-scenario-tally-skipped"]').exists()).toBe(false)
    setView(server, { cases: fullCases(), scenario_report: { cases: [
      { case_id: 'TC-1', title: 'Sort', result: 'pass', review_result: 'pass' },
      { case_id: 'TC-2', title: 'Manual', result: 'skip', skip_reason: 'No device', review_result: 'fail' },
    ] } })
    await ui.session().reload(); await settle(3)
    expect(w.get('.tsl-count').text()).toBe(i18n.global.t(key + 'count', { n: 2 }))
    expect(tally('pass')).toBe(i18n.global.t(key + 'result_pass') + ' 1')
    expect(tally('fail')).toBe(i18n.global.t(key + 'result_fail') + ' 1')
    expect(tally('not_run')).toBe(i18n.global.t(key + 'result_not_run') + ' 0')
    expect(tally('skipped')).toBe(i18n.global.t(key + 'execution_skipped') + ' 1')
    expect(w.find('[data-test="test-scenario-tally-broken"]').exists()).toBe(false)
  })
})

describe('the review history of the scenario', () => {
  it('renders full review findings, rejections and their responses', async () => {
    server.history = {
      ai_review_history: [{ id: 1, verdict: 'issues', comment: 'Review detail', reviewed_at: '2026-10-01', findings: [{ locus: 'TC-1', note: 'Finding detail' }] }],
      rejection_history: [{ id: 2, reason: 'Rejected detail', ai_response: 'Response detail' }],
    }
    const w = await ui.render(['scenario'])
    await w.get('[data-test="scenario-history"]').trigger('click'); await settle(3)
    expect(w.text()).toContain('Review detail'); expect(w.text()).toContain('Finding detail')
    expect(w.text()).toContain('Rejected detail'); expect(w.text()).toContain('Response detail')
  })

  it.each(['ko', 'en', 'ja'] as const)('uses translated history verdicts and existing time formatting in %s', async (locale) => {
    const at = '2026-10-01T12:34:56+09:00'
    server.history = {
      ai_review_history: ['pass', 'hold', 'issues'].map((verdict, id) => ({ id, verdict, reviewed_at: at, findings: [] })),
      rejection_history: [{ id: 9, reason: 'Rejected detail', rejected_at: at }],
    }
    const w = await ui.render(['scenario'], null, locale)
    await w.get('[data-test="scenario-history"]').trigger('click'); await settle(3)
    expect(w.findAll('[data-test="scenario-history-verdict"]').map((item) => item.text())).toEqual(
      ['pass', 'hold', 'issues'].map((key) => i18n.global.t(`gui.document_window.history.verdict.${key}`, { n: 0 })))
    expect(w.findAll('[data-test="scenario-history-time"]').map((item) => item.text())).toEqual(Array(3).fill(documentHistoryWhen(at)))
    expect(w.text()).toContain(documentHistoryWhen(at)); expect(w.text()).not.toContain(at)
    expect(w.text()).not.toContain('gui.document_window.')
  })
})

describe('the whole rewrite and the result marks', () => {
  it('opens the implemented AI rewrite dialog directly', async () => {
    // Deviation: the AI window's own call is not observable from here; the rule is that no confirm step stands in front.
    const w = await ui.render(['scenario'])
    await w.get('[data-test="scenario-rewrite"]').trigger('click'); await settle(3)
    expect(w.find('[data-test="scenario-rewrite-confirm"]').exists()).toBe(false)
    expect(documentPosts()).toEqual([])
  })

  it('disables whole rewrite during case execution and retains the window with placeholders while writing', async () => {
    setView(server, { active_run: liveRun('retry', { selected_case_ids: ['TC-1'] }) })
    const w = await ui.render(['scenario'])
    expect(w.get('[data-test="scenario-rewrite"]').attributes('disabled')).toBeDefined()
    ui.session().writing.value = 'rewrite-all'; await settle(2)
    expect(w.find('[data-test="scenario-window"]').exists()).toBe(true); expect(w.findAll('[data-test="scenario-writing"]').length).toBeGreaterThan(0)
  })

  it('retains recorded stale observations and shows running only for code being executed', async () => {
    setView(server, {
      basis_valid: false, basis_verdict: { state: 'stale' },
      effective_result: { summary: { overall: 'PASS' }, cases: [{ case_id: 'TC-1', status: 'PASS' }] },
      scenario_report: { cases: [{ case_id: 'TC-1', title: 'Sort', result: 'pass' },
        { case_id: 'TC-2', title: 'Manual', result: 'not_run' }] },
    })
    const w = await ui.render(['scenario'])
    const execution = (id: string) => w.get('[data-case="' + id + '"] [data-test="test-scenario-execution"]')
    expect(ui.session().presentation.value.resultState.key).toBe('stale')
    expect(execution('TC-1').text()).toBe('실시')
    expect(execution('TC-2').text()).toBe('미실시')
    setView(server, { active_run: liveRun('running-all', { selected_case_ids: ['TC-1', 'TC-2'] }) })
    await ui.session().reload(); await settle(3)
    expect(execution('TC-1').text()).toBe('실행 중')
    expect(execution('TC-2').text()).toBe('미실시')
    expect(w.get('[data-case="TC-1"] [data-test="test-scenario-result"]').text()).toBe('미실시')
  })
})

describe('the raw source editor', () => {
  it('keeps the source unchanged on open, and sends the exact edited full body', async () => {
    const w = await ui.render(['scenario'])
    await w.get('[data-test="scenario-raw"]').trigger('click'); await settle(3)
    expect(w.get('[data-test="scenario-raw-save"]').attributes('disabled')).toBeDefined()
    const edited = server.source + '\n## Extra\nText  \n'
    await w.get('[data-test="scenario-raw-text"]').setValue(edited)
    await w.get('[data-test="scenario-raw-save"]').trigger('click'); await settle(3)
    expect(server.saved('raw').map((body) => body.content)).toEqual([edited])
    expect(w.find('[data-test="scenario-raw-overlay"]').exists()).toBe(true)
    expect(w.get('[data-test="scenario-raw-save"]').attributes('disabled')).toBeDefined()
  })

  it('keeps raw draft and displays normalized refusal on 422, then allows retry', async () => {
    server.next('raw', httpError(422, { ok: false, error: { code: 'not_editable', params: {} } }))
    const w = await ui.render(['scenario']); await w.get('[data-test="scenario-raw"]').trigger('click'); await settle(3)
    await w.get('[data-test="scenario-raw-text"]').setValue('keep draft')
    await w.get('[data-test="scenario-raw-save"]').trigger('click'); await settle(3)
    expect(w.get('[data-test="scenario-raw-text"]').element).toHaveProperty('value', 'keep draft')
    expect(w.get('[data-test="raw-refusal"]').text()).toBeTruthy(); expect(ui.session().refusal.value?.operation).toBe('rawSave')
  })

  it('retains format errors above the raw editor after a successful raw save', async () => {
    server.next('raw', savedWith(server, { errors: [{ code: 'missing', case_id: 'TC-1', field: 'title', message: 'Title required' }] }))
    const w = await ui.render(['scenario']); await w.get('[data-test="scenario-raw"]').trigger('click'); await settle(3)
    await w.get('[data-test="scenario-raw-text"]').setValue('invalid new raw')
    await w.get('[data-test="scenario-raw-save"]').trigger('click'); await settle(3)
    expect(w.get('[data-test="raw-errors"]').text()).toContain('TC-1 · title · Title required')
    expect(w.find('[data-test="scenario-raw-overlay"]').exists()).toBe(true)
  })

  it('keeps the raw editor repairable when malformed source produces errors and zero cases', async () => {
    server.next('raw', savedWith(server, { cases: [], errors: [{ code: 'invalid', field: 'cases', message: 'Invalid specification' }] }))
    const w = await ui.render(['scenario']); await w.get('[data-test="scenario-raw"]').trigger('click'); await settle(3)
    await w.get('[data-test="scenario-raw-text"]').setValue('malformed')
    await w.get('[data-test="scenario-raw-save"]').trigger('click'); await settle(3)
    expect(w.find('[data-test="scenario-raw-overlay"]').exists()).toBe(true)
    expect(w.get('[data-test="raw-errors"]').text()).toContain('Invalid specification')
    expect(ui.session().can('rawSave').enabled).toBe(true)
    expect(ui.session().openReason('scenario')).toBeNull()
    expect(ui.session().windows.case.open).toBe(false)
    ui.session().closeWindow('scenario'); await settle(3)
    expect(ui.session().openWindow('scenario')).toBe(true)
    expect(ui.session().can('rawSave').reason).toBeNull()
  })

  it('keeps the scenario available to repair a later malformed source', async () => {
    const w = await ui.render(['scenario']); await w.get('[data-test="scenario-raw"]').trigger('click'); await settle(3)
    await w.get('[data-test="scenario-raw-text"]').setValue('valid updated source')
    await w.get('[data-test="scenario-raw-save"]').trigger('click'); await settle(3)
    setView(server, { cases: [], errors: [{ code: 'invalid', message: 'Later external error' }] })
    await ui.session().reload(); await settle(3)
    expect(ui.session().windows.scenario.open).toBe(true)
    expect(ui.session().can('rawSave').reason).toBeNull()
  })

  it.each(['missing_spec_section', 'unsupported_contract'])('keeps source authoring available for %s', async (code) => {
    server.next('raw', savedWith(server, { cases: [], errors: [{ code, message: code }] }))
    const w = await ui.render(['scenario']); await w.get('[data-test="scenario-raw"]').trigger('click'); await settle(3)
    await w.get('[data-test="scenario-raw-text"]').setValue('instructions only')
    await w.get('[data-test="scenario-raw-save"]').trigger('click'); await settle(3)
    expect(ui.session().windows.scenario.open).toBe(true)
    expect(ui.session().can('rawSave').reason).toBeNull()
    expect((ui.session().drafts['t2:raw'] as { text: string }).text).toBe('instructions only')
  })

  it('a raw save on a stale base is a revision conflict: the draft and its base stay, the latest is shown apart, and only the explicit adoption of the merged text makes a new intent', async () => {
    const w = await ui.render(['scenario']); await w.get('[data-test="scenario-raw"]').trigger('click'); await settle(3)
    await w.get('[data-test="scenario-raw-text"]').setValue('my raw draft')
    server.source += 'Someone else'
    server.next('raw', httpError(409, { ok: false, error: { code: 'revision_conflict', params: {} } }))
    await w.get('[data-test="scenario-raw-save"]').trigger('click'); await settle(3)
    expect(server.saved('raw')).toHaveLength(1); expect(w.text()).toContain('내용이 변경되었습니다')
    expect(w.get('[data-test="scenario-raw-text"]').element).toHaveProperty('value', 'my raw draft')
    const latest = w.get('[data-test="raw-latest"]').element
    const area = (latest.tagName === 'TEXTAREA' ? latest : latest.querySelector('textarea')) as HTMLTextAreaElement
    expect(area.value).toBe(server.source)
    await w.get('[data-test="raw-adopt-merge"]').trigger('click'); await settle(3)
    expect(w.find('[data-test="raw-refusal"]').exists()).toBe(false)
    // the latest frontmatter / identity is adopted with the latest revision; only the merged body is the user's
    expect(w.get('[data-test="scenario-raw-text"]').element).toHaveProperty('value', '---\ntest_contract_version: 2\n---\nmy raw draft')
    ui.dispose()
    const c = await ui.render(['case'])
    expect(c.text()).not.toContain('gui.inspector.testSpec.')
  })
})
