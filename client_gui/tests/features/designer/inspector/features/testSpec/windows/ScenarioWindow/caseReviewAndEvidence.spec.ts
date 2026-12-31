import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { testCardWindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { SCENARIO_AT, scenarioFixture, testScenarioServer, type TestScenarioFake } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { withCurrent, cell, click, openCase, pick, option, documentCalls } from '@testkit/seed/features/designer/inspector/features/testSpec/scenarioWindowChecks'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let ui: WindowsUi
let fake: TestScenarioFake
beforeEach(() => {
  fakeClock()
  testCardWindowServer()
  ui = windowsUi()
})
afterEach(() => ui.dispose())

const open = async (initial: Parameters<typeof testScenarioServer>[0] = {}) => {
  fake = testScenarioServer(initial)
  return ui.render(['scenario'], null)
}

describe('the case window beside the list', () => {
  it('review: pass is a verdict on the latest run; fail of a case not run is recorded at once with no note', async () => {
    const w = await open(withCurrent({ tc_1: { review_result: 'waiting', review: null } }))
    await openCase(w, 'TC-001')
    await click(w, '[data-test="case-tab-review"]')
    await pick(w, 'case-review', '합격')
    expect(fake.writes()).toEqual([{ route: 'POST /api/v1/test-scenarios/tsn_1/reviews', body: { results: [{ case_id: 'tc_1', exec_id: 'tcx_1', verdict: 'pass', note: null }] } }])
    expect(cell(w, 'TC-001', 'result').text()).toBe('합격')
    await openCase(w, 'TC-002')
    await click(w, '[data-test="case-tab-review"]')
    expect(option(w, 'case-review', '합격').attributes('disabled')).toBeDefined()
    await pick(w, 'case-review', '불합격')
    expect(w.find('[data-test="case-review-note"]').exists()).toBe(false)
    expect(fake.writes().at(-1)!.body).toEqual({ results: [{ case_id: 'tc_2', exec_id: null, verdict: 'fail', note: null }] })
    expect(cell(w, 'TC-002', 'result').text()).toBe('불합격')
  })

  it('the 💬 line opens the remark window on the case\'s remarks: resolve one, add one', async () => {
    const w = await open()
    await openCase(w, 'TC-002')
    await click(w, '[data-test="case-tab-review"]')
    await click(w, '[data-test="case-remarks"]')
    expect(ui.session().windows.remark.caseId).toBe('tc_2')
    expect(w.get('[data-test="remark-window-case"]').text()).toBe('TC-002 · Manual')
    expect(w.get('[data-test="remark-open"]').text()).toContain('Check the order')
    await click(w, '[data-test="remark-resolve"]')
    expect(fake.writes()).toEqual([{ route: 'PATCH /api/v1/test-case-remarks/tcr_1', body: { state: 'resolved' } }])
    await w.get('[data-test="remark-text"]').setValue('Too slow')
    await w.get('form.entry').trigger('submit'); await settle(4)
    expect(fake.writes().at(-1)).toEqual({ route: 'POST /api/v1/test-cases/tc_2/remarks', body: { text: 'Too slow', phase: 'test_run' } })
    expect(w.get('[data-test="remark-open"]').text()).toContain('Too slow')
    expect(documentCalls()).toEqual([])
  })

  it('review shows who judged the current verdict and when, no note and no list of earlier review records', async () => {
    const base = scenarioFixture()
    const earlier = (reviewId: string, verdict: string, note: string | null, at: string) => ({ review_id: reviewId, case_id: 'tc_3', exec_id: null,
      definition_version: 1, verdict, note, reviewer_kind: 'ai', reviewer_name: 'Codex', created_at: at })
    base.reviews = { ...base.reviews, tc_3: [earlier('tcrv_a', 'pass', null, '2026-12-17T01:00:00Z'), earlier('tcrv_b', 'fail', 'Steps missing', '2026-12-18T01:00:00Z'), ...base.reviews.tc_3!] }
    const w = await open(base)
    await openCase(w, 'TC-003')
    await click(w, '[data-test="case-tab-review"]')
    // the current verdict (a 「no run」 fail): who judged it and when; its stored note is not shown.
    expect(w.get('[data-test="case-review-line"]').text()).toMatch(/^Reviewer · /)
    expect(w.text()).not.toContain('Wrong order')
    expect(w.find('[data-test="case-review-history"]').exists()).toBe(false)
    expect(w.text()).not.toContain('Steps missing')
    // TC-001 judged again as 불합격: the new verdict is the line.
    await openCase(w, 'TC-001')
    await click(w, '[data-test="case-tab-review"]')
    await pick(w, 'case-review', '불합격')
    expect(w.get('[data-test="case-review-line"]').text()).toMatch(/^Me · /)
    expect(w.find('[data-test="case-review-record"]').exists()).toBe(false)
    expect(documentCalls()).toEqual([])
  })

  it('save sends what the window changed against the case as first read: a value saved meanwhile elsewhere stays', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    await w.get('[data-test="case-title"]').setValue('Sort by date')
    // meanwhile someone else makes TC-001 optional: a display field, so its definition version stays 1 (no conflict)…
    const sorted = fake.cases.find(item => item.case_id === 'tc_1')!
    sorted.required = 0
    // …and the list is read again (another case recorded as done here) while TC-001's draft stays open.
    await openCase(w, 'TC-003')
    await pick(w, 'case-execution', '실시')
    await openCase(w, 'TC-001')
    expect((w.get('[data-test="case-title"]').element as HTMLInputElement).value).toBe('Sort by date')
    expect(w.find('[data-test="case-conflict"]').exists()).toBe(false)
    await click(w, '[data-test="case-save"]')
    expect(fake.writes().at(-1)).toEqual({ route: 'PATCH /api/v1/test-cases/tc_1', body: { title: 'Sort by date', expected_definition_version: 1 } })
    expect(sorted.required).toBe(0)
  })

  it('the attachment count covers every evidence kind the server keeps, and each file is in one of the three rows (screenshot, file, link → output; note → log)', async () => {
    const base = scenarioFixture()
    const file = (evidenceId: string, execId: string, kind: string) => ({ evidence_id: evidenceId, exec_id: execId, kind, created_by_kind: 'human', state: 'active', created_at: SCENARIO_AT })
    base.runs = { ...base.runs, tc_1: [{ ...base.runs.tc_1![0]!, evidence: [file('tce_s', 'tcx_1', 'screenshot')] }],
      tc_2: [{ ...base.runs.tc_2![0]!, evidence: [file('tce_n', 'tcx_2', 'manual_note'), file('tce_u', 'tcx_2', 'url'), file('tce_f', 'tcx_2', 'file'), file('tce_i', 'tcx_2', 'input')] }] }
    const w = await open(base)
    // a run with a screenshot only: 📎 1, and the case opens with that file in its 출력 window.
    expect(cell(w, 'TC-001', 'evidence').text()).toBe('📎 1')
    await cell(w, 'TC-001', 'evidence').trigger('click'); await settle(6)
    expect(w.get('[data-test="case-evidence-count-output"]').text()).toBe('1')
    expect(w.find('[data-test="case-evidence-window-output"]').exists()).toBe(true)
    expect(w.findAll('[data-test="case-evidence-file"]').some(row => row.text().includes('screenshot_tce_s'))).toBe(true)
    expect(cell(w, 'TC-002', 'evidence').text()).toBe('📎 4')
    await cell(w, 'TC-002', 'evidence').trigger('click'); await settle(6)
    expect(ui.session().windows.case.caseId).toBe('tc_2')
    expect(['input', 'log', 'output'].map(kind => w.get(`[data-test="case-evidence-count-${kind}"]`).text())).toEqual(['1', '1', '2'])
    expect(['input', 'log', 'output'].every(kind => w.find(`[data-test="case-evidence-window-${kind}"]`).exists())).toBe(true)
    expect(documentCalls()).toEqual([])
  })
})
