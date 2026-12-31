import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { scenarioFixture, testScenarioServer, type TestScenarioFake } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { withCurrent, row, cell, click, openCase, fillText, documentCalls, caseReviewCalls } from '@testkit/seed/features/designer/inspector/features/testSpec/scenarioWindowChecks'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let ui: WindowsUi
let fake: TestScenarioFake
let server: WindowServer
beforeEach(() => {
  fakeClock()
  server = testCardWindowServer()
  ui = windowsUi()
})
afterEach(() => ui.dispose())

const open = async (initial: Parameters<typeof testScenarioServer>[0] = {}) => {
  fake = testScenarioServer(initial)
  return ui.render(['scenario'], null)
}

describe('the scenario window', () => {
  it('has the add-case button alone on top, the result tally and the six columns, and nothing more', async () => {
    const w = await open()
    expect(w.get('.ui-modeless-title').text()).toBe('시나리오')
    expect(w.findAll('.window-actions button').map(button => button.attributes('data-test'))).toEqual(['scenario-add'])
    expect(w.get('[data-test="scenario-add"]').text()).toBe('＋ 케이스 추가')
    expect(w.get('[data-test="test-scenario-tally"]').text()).toContain('3 케이스')
    expect(w.get('[data-test="test-scenario-tally-pass"]').text()).toBe('합격 1')
    expect(w.get('[data-test="test-scenario-tally-fail"]').text()).toBe('불합격 1')
    expect(w.get('[data-test="test-scenario-tally-not_run"]').text()).toBe('미실시 1')
    expect(w.findAll('thead th').map(th => th.text())).toEqual(['케이스ID', '제목', '실시', '결과', '첨부', ''])
    expect(w.findAll('[data-test="test-scenario-row"]').map(r => r.attributes('data-case'))).toEqual(['TC-001', 'TC-002', 'TC-003'])
    expect(cell(w, 'TC-001', 'execution').text()).toBe('실시')
    expect(cell(w, 'TC-001', 'result').text()).toBe('합격')
    expect(cell(w, 'TC-001', 'evidence').text()).toBe('📎 2')
    // ⏱ beside a code case's title (TC-001 has no limit of its own: the card's, else the default); a manual case has none.
    expect(cell(w, 'TC-001', 'timeout').text()).toContain('⏱')
    expect(row(w, 'TC-002').find('[data-test="test-scenario-timeout"]').exists()).toBe(false)
    // a case to run again shows 미실시, never 「다시 실행 필요」 or its previous 「이전:」 result.
    expect(cell(w, 'TC-002', 'execution').text()).toBe('미실시')
    expect(cell(w, 'TC-002', 'result').text()).toBe('미실시')
    expect(cell(w, 'TC-003', 'result').text()).toBe('불합격')
    expect(w.text()).not.toMatch(/승인|이전:|다시 실행 필요|제거된 케이스|선택 실행|필수 미완료 실행|원문 보기|전체 다시 작성|검수 · 반려/)
    expect(w.findAll('input[type="checkbox"]')).toHaveLength(0)
    expect(w.find('[data-test="case-window"]').exists()).toBe(false)
    expect(documentCalls()).toEqual([])
  })

  it('reads the execution from the run state (broken → failed, skipped → not done, running) and shows a code case\'s own time limit', async () => {
    const base = withCurrent({ tc_1: { run_state: 'broken', review_result: 'waiting', review: null }, tc_2: { run_state: 'skipped', rerun_reason: null, review_result: 'pass' }, tc_3: { run_state: 'running', review_result: 'waiting', review: null, left_broken: false } })
    base.cases[0] = { ...base.cases[0], timeout_sec: 120 }
    const w = await open(base)
    expect(cell(w, 'TC-001', 'execution').text()).toBe('불량')
    expect(cell(w, 'TC-002', 'execution').text()).toBe('안함')
    expect(cell(w, 'TC-003', 'execution').text()).toBe('실행 중')
    expect(cell(w, 'TC-002', 'result').text()).toBe('합격')
    expect(cell(w, 'TC-001', 'timeout').text()).toContain('⏱')
    expect(w.get('[data-test="test-scenario-tally-broken"]').text()).toBe('불량 1')
    expect(w.get('[data-test="test-scenario-tally-skipped"]').text()).toBe('안함 1')
  })

  it('counts a pass the server says came after a fix apart, and lists it as a pass', async () => {
    const w = await open(withCurrent({ tc_1: { passed_after_fix: true }, tc_2: { run_state: 'done', rerun_reason: null, review_result: 'pass', passed_after_fix: false } }))
    expect(w.findAll('[data-test^="test-scenario-tally-"]').map(item => item.text())).toEqual(['합격 1', '수정 후 합격 1', '불합격 1', '불량 1'])
    expect([cell(w, 'TC-001', 'result').text(), cell(w, 'TC-002', 'result').text()]).toEqual(['합격', '합격'])
    expect(cell(w, 'TC-001', 'result').classes()).toContain('tsl-result--fixed')
    expect(cell(w, 'TC-002', 'result').classes()).toContain('tsl-result--pass')
  })

  it('a card without a scenario has no create button: an empty list, a zero tally, and the add-case button', async () => {
    const w = await open({ scenario: null })
    expect(w.find('[data-test="cw-create"]').exists()).toBe(false)
    expect(w.text()).not.toContain('시나리오 만들기')
    expect(w.get('[data-test="test-scenario-empty"]').text()).toBe('케이스가 없습니다')
    expect(w.get('[data-test="test-scenario-tally"]').text()).toContain('0 케이스')
    expect(w.get('[data-test="scenario-add"]').attributes('disabled')).toBeUndefined()
    expect(fake.writes()).toEqual([])
  })

  it('the first add-case press makes the scenario first, then saves that case', async () => {
    const w = await open({ scenario: null })
    await click(w, '[data-test="scenario-add"]')
    expect(w.get('[data-test="case-window-id"]').text()).toBe('TC-001')
    expect(w.find('[data-test="case-delete"]').exists()).toBe(false)
    await w.get('[data-test="case-title"]').setValue('Login')
    await fillText(w, 'procedure', 'Sign in'); await fillText(w, 'expected', 'Signed in'); await fillText(w, 'command', 'pytest -q tests/test_login.py')
    await click(w, '[data-test="case-save"]')
    expect(fake.writes().map(write => write.route)).toEqual([expect.stringMatching(/^POST \/api\/v1\/flows\/[^/]+\/nodes\/[^/]+\/test-scenario$/), 'POST /api/v1/test-scenarios/tsn_1/cases'])
    expect(fake.writes()[1]!.body.cases).toEqual([expect.objectContaining({ case_label: 'TC-001', title: 'Login', procedure: 'Sign in', expected: 'Signed in',
      check_method: 'code', run_command: 'pytest -q tests/test_login.py', timeout_sec: null })])
    expect(ui.session().windows.case.open).toBe(false)
    expect(w.findAll('[data-test="test-scenario-row"]').map(r => r.attributes('data-case'))).toEqual(['TC-001'])
  })

  it('a refused create says so with its code under the list, and saves no case', async () => {
    const w = await open({ scenario: null })
    apiFake.on('POST /api/v1/flows/:flow/nodes/:node/test-scenario', httpError(409, { error: 'node_not_test_card' }))
    await click(w, '[data-test="scenario-add"]')
    await w.get('[data-test="case-title"]').setValue('Login')
    await fillText(w, 'procedure', 'Sign in'); await fillText(w, 'expected', 'Signed in'); await fillText(w, 'command', 'pytest')
    await click(w, '[data-test="case-save"]')
    expect(w.get('[data-test="scenario-failure"]').text()).toBe('시나리오를 만들지 못했습니다 · node_not_test_card')
    expect(fake.writes().some(write => write.route.endsWith('/cases'))).toBe(false)
    expect(ui.session().windows.case.open).toBe(true)
  })

  it('⏱ is the limit a code case runs with: its own, else the card\'s ⚙ time per verification (one rule with the case window)', async () => {
    server.stored.set(ui.target.value.nodeId, { verify_run_sec: 300 })
    const base = scenarioFixture()
    base.cases[1] = { ...base.cases[1], check_method: 'code', checker: null, run_command: 'pytest -q', timeout_sec: 120 }
    base.cases[2] = { ...base.cases[2], check_method: 'code', checker: null, run_command: 'pytest -q', timeout_sec: 300 }
    const w = await open(base)
    // TC-001 has no limit of its own and runs with the card's 300 s: the same words as TC-003's own 300 s, not TC-002's 120 s.
    expect(cell(w, 'TC-001', 'timeout').text()).toContain('⏱')
    expect(cell(w, 'TC-001', 'timeout').text()).toBe(cell(w, 'TC-003', 'timeout').text())
    expect(cell(w, 'TC-001', 'timeout').text()).not.toBe(cell(w, 'TC-002', 'timeout').text())
  })

  it('a card on the scenario API: neither its windows nor the card session read its TS document\'s case reviews (409) or remarks', async () => {
    const w = await open()
    await openCase(w, 'TC-002')
    await click(w, '[data-test="case-tab-review"]')
    await click(w, '[data-test="case-remarks"]')
    await ui.session().reload(); await settle(4)
    expect(caseReviewCalls()).toEqual([])
    expect(documentCalls()).toEqual([])
    expect(ui.session().caseReviews.status.value).toBe('idle')
    expect(ui.session().remarks.status.value).toBe('idle')
  })

  it('a card without a scenario still reads them (the document era) until its first case makes the scenario', async () => {
    const w = await open({ scenario: null })
    expect(caseReviewCalls().map(request => request.method)).toContain('GET')
    await click(w, '[data-test="scenario-add"]')
    await w.get('[data-test="case-title"]').setValue('Login')
    await fillText(w, 'procedure', 'Sign in'); await fillText(w, 'expected', 'Signed in'); await fillText(w, 'command', 'pytest')
    await click(w, '[data-test="case-save"]')
    const before = documentCalls().length
    await ui.session().reload(); await settle(4)
    expect(documentCalls()).toHaveLength(before)
    expect(ui.session().caseReviews.status.value).toBe('idle')
  })
})
