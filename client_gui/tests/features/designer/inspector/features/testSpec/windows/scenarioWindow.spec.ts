// The scenario window and its case windows as they were before F198-9 (commit 1ec2635), on the scenario API: one
// [＋ 케이스 추가], the 결과 tally and the six-column list, a case in its own window beside the list ([작업] · [검수]),
// the first case of a card without a scenario, and the remark window. Every read and write goes to the scenario API only.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { SCENARIO_AT, scenarioFixture, testScenarioServer, type TestScenarioFake } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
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
type Raw = Record<string, unknown>
/** The fixture with some cases' current state replaced (by case id). */
const withCurrent = (states: Record<string, Raw>) => {
  const base = scenarioFixture()
  base.cases = base.cases.map(row => (states[String(row.case_id)] ? { ...row, current: { ...(row.current as Raw), ...states[String(row.case_id)] } } : row))
  return base
}
const row = (w: VueWrapper, label: string) => w.get(`[data-test="test-scenario-row"][data-case="${label}"]`)
const cell = (w: VueWrapper, label: string, name: string) => row(w, label).get(`[data-test="test-scenario-${name}"]`)
const click = async (w: VueWrapper, selector: string) => { await w.get(selector).trigger('click'); await settle(4) }
const openCase = async (w: VueWrapper, label: string) => { await row(w, label).get('[data-test="test-scenario-title"]').trigger('click'); await settle(4) }
const pick = async (w: VueWrapper, name: string, label: string) => {
  await w.get(`[data-test="${name}"]`).findAll('button').find(button => button.text() === label)!.trigger('click'); await settle(4)
}
const option = (w: VueWrapper, name: string, label: string) => w.get(`[data-test="${name}"]`).findAll('button').find(button => button.text() === label)!
async function fillText(w: VueWrapper, field: string, value: string) {
  if (!w.find(`[data-test="case-${field}"]`).exists()) { await w.get(`[data-test="case-edit-${field}"]`).trigger('click'); await settle(2) }
  await w.get(`[data-test="case-${field}"]`).setValue(value)
}
/**
 * Every call of the document era's TS document API: any write of a document, and any request (reads too) of its case
 * routes — `/documents/{ts}/test-spec/…` (case reviews, remarks, evidence, runs) and `/documents/test-results`. The
 * card session's own reads are counted too; a card on the scenario API sends none (its TS answers 409 scenario_is_api_only).
 */
const documentCalls = () => apiFake.requests.filter(request => (request.method !== 'GET' && /\/documents?\//.test(request.path))
  || /\/api\/v1\/documents\/[^/]+\/test-spec\/|\/documents\/test-results/.test(request.path))
const caseReviewCalls = () => apiFake.requests.filter(request => /\/test-spec\/case-reviews/.test(request.path))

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

  it('shows a case the server says is left broken as failed, in the list and its window, and a pass on the same run takes it back', async () => {
    const w = await open(withCurrent({ tc_1: { review_result: 'fail', left_broken: true } }))
    expect([cell(w, 'TC-001', 'execution').text(), cell(w, 'TC-001', 'result').text()]).toEqual(['불량', '불합격'])
    expect(w.get('[data-test="test-scenario-tally-broken"]').text()).toBe('불량 2')
    await openCase(w, 'TC-001')
    expect(option(w, 'case-execution', '불량').attributes('aria-checked')).toBe('true')
    expect(w.get('[data-test="case-result-by"]').text()).toMatch(/^Runner( · |$)/)
    await click(w, '[data-test="case-tab-review"]')
    expect(option(w, 'case-review', '합격').attributes('disabled')).toBeUndefined()
    await pick(w, 'case-review', '합격')
    expect(fake.writes().at(-1)!.body).toMatchObject({ results: [{ case_id: 'tc_1', exec_id: 'tcx_1', verdict: 'pass' }] })
    expect([cell(w, 'TC-001', 'execution').text(), cell(w, 'TC-001', 'result').text()]).toEqual(['실시', '합격'])
  })

  it('a case failed by its verdict can still be recorded as failed with a reason', async () => {
    const w = await open(withCurrent({ tc_1: { review_result: 'fail', left_broken: true } }))
    await openCase(w, 'TC-001')
    await pick(w, 'case-execution', '불량')
    await w.get('[data-test="case-broken-reason"]').setValue('Wrong order')
    await click(w, '[data-test="case-broken-submit"]')
    expect(fake.writes().map(write => write.route)).toEqual(['POST /api/v1/test-cases/tc_1/result'])
    expect(w.get('[data-test="case-broken-shown"]').text()).toBe('Wrong order')
  })

  it('keeps the reason of a skipped case its verdict fails, in the list and its window', async () => {
    const w = await open()
    await openCase(w, 'TC-003')
    await pick(w, 'case-execution', '안함')
    await w.get('[data-test="case-skip-reason"]').setValue('No device')
    await click(w, '[data-test="case-skip-submit"]')
    await click(w, '[data-test="case-tab-review"]')
    await pick(w, 'case-review', '불합격')
    expect([cell(w, 'TC-003', 'execution').text(), cell(w, 'TC-003', 'result').text()]).toEqual(['불량', '불합격'])
    expect(cell(w, 'TC-003', 'execution').attributes('title')).toBe('Runner · No device')
    await click(w, '[data-test="case-tab-work"]')
    expect(option(w, 'case-execution', '불량').attributes('aria-checked')).toBe('true')
    expect(w.get('[data-test="case-skip-shown"]').text()).toBe('No device')
    expect(w.find('[data-test="case-broken-shown"]').exists()).toBe(false)
  })

  it('shows no recorder and no reason of an earlier run on a case failed without a run', async () => {
    const base = scenarioFixture()
    base.runs = { ...base.runs, tc_3: [{ ...base.runs.tc_1![0]!, exec_id: 'tcx_old', case_id: 'tc_3', actor_kind: 'human', state: 'broken', outcome: null, broken_reason: 'No list' }] }
    const w = await open(base)
    await openCase(w, 'TC-003')
    expect(cell(w, 'TC-003', 'execution').text()).toBe('불량')
    expect(row(w, 'TC-003').find('[data-test="test-scenario-broken-reason"]').exists()).toBe(false)
    expect(w.find('[data-test="case-result-by"]').exists()).toBe(false)
    expect(w.find('[data-test="case-broken-shown"]').exists()).toBe(false)
  })

  it('shows a case carried out again after a fail in its own color, in the list and its window', async () => {
    const w = await open(withCurrent({ tc_1: { review_result: 'waiting', review: null, retested: true } }))
    expect(w.findAll('[data-test^="test-scenario-tally-"]').map(item => item.text())).toEqual(['합격 0', '불합격 1', '재실시 1', '미실시 1', '불량 1'])
    expect(cell(w, 'TC-001', 'execution').text()).toBe('실시')
    expect(cell(w, 'TC-001', 'execution').classes()).toContain('tsl-result--retested')
    await openCase(w, 'TC-001')
    expect(option(w, 'case-execution', '실시').attributes('aria-checked')).toBe('true')
    expect(w.get('[data-test="case-execution"]').classes()).toContain('execution--retested')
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

describe('the case window beside the list', () => {
  it('opens from the title, the row and ✎ in a window of its own; the list stays', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    expect(ui.session().windows.case.caseId).toBe('tc_1')
    expect(w.get('[data-test="case-window-id"]').text()).toBe('TC-001 · Sort')
    expect(w.find('[data-test="scenario-window"]').exists()).toBe(true)
    expect(w.findAll('[data-test="case-tabs"] button').map(button => button.text())).toEqual(['작업', '검수'])
    await row(w, 'TC-002').trigger('click'); await settle(4)
    expect(w.get('[data-test="case-window-id"]').text()).toBe('TC-002 · Manual')
    await row(w, 'TC-003').get('[data-test="test-scenario-open"]').trigger('click'); await settle(4)
    expect(w.get('[data-test="case-window-id"]').text()).toBe('TC-003 · Optional')
    // the fields the original window never had (working folder, run target, required) are not drawn.
    expect(w.get('[data-test="case-window"]').text()).not.toMatch(/실행 작업 디렉터리|실행 대상|필수/)
    expect(documentCalls()).toEqual([])
  })

  it('📎 opens the case with its evidence windows, the run shown\'s files by kind', async () => {
    const w = await open()
    await cell(w, 'TC-001', 'evidence').trigger('click'); await settle(6)
    expect(ui.session().windows.case.caseId).toBe('tc_1')
    expect(w.get('[data-test="case-evidence-count-output"]').text()).toBe('1')
    expect(w.get('[data-test="case-evidence-count-log"]').text()).toBe('1')
    expect(w.find('[data-test="case-evidence-window-output"]').exists()).toBe(true)
    expect(w.find('[data-test="case-evidence-window-log"]').exists()).toBe(true)
    expect(documentCalls()).toEqual([])
  })

  it('save sends only the changed fields with the definition version it was read at, and is off while nothing changed', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    expect(w.get('[data-test="case-save"]').attributes('disabled')).toBeDefined()
    await w.get('[data-test="case-title"]').setValue('Sort by date')
    await click(w, '[data-test="case-save"]')
    expect(fake.writes()).toEqual([{ route: 'PATCH /api/v1/test-cases/tc_1', body: { title: 'Sort by date', expected_definition_version: 1 } }])
    expect(cell(w, 'TC-001', 'title').text()).toBe('Sort by date')
  })

  it('the check is run code or direct check; a code case made a direct one is saved as the AI\'s to check', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    expect(w.get('[data-test="case-mode"]').findAll('button').map(button => button.text())).toEqual(['코드 실행', '직접 확인'])
    await pick(w, 'case-mode', '직접 확인')
    await click(w, '[data-test="case-save"]')
    expect(fake.writes()).toEqual([{ route: 'PATCH /api/v1/test-cases/tc_1', body: { check_method: 'manual', checker: 'ai', expected_definition_version: 1 } }])
  })

  it('the run button runs a saved code case through the case run', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    await click(w, '[data-test="case-run"]')
    expect(fake.writes().map(write => write.route)).toEqual(['POST /api/v1/test-cases/tc_1/runs'])
    expect(cell(w, 'TC-001', 'execution').text()).toBe('실행 중')
  })

  it('a code case\'s execution is its run\'s: every button but failed is off, why is their tooltip only', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    for (const name of ['미실시', '실시', '안함']) {
      expect(option(w, 'case-execution', name).attributes('disabled')).toBeDefined()
      expect(option(w, 'case-execution', name).attributes('title')).toBe('서버가 실행한 케이스의 결과는 직접 입력할 수 없습니다')
    }
    expect(option(w, 'case-execution', '불량').attributes('disabled')).toBeUndefined()
    expect(option(w, 'case-execution', '불량').attributes('title')).toBeUndefined()
    expect(w.find('[data-test="case-result-reason"]').exists()).toBe(false)
    // a server run (▶) reads as its starter and time, never as 「AI」.
    expect(w.get('[data-test="case-result-by"]').text()).toMatch(/^Runner( · |$)/)
  })

  it('a manual case\'s execution is recorded on a run started for it: execution as done and passed', async () => {
    const w = await open()
    await openCase(w, 'TC-003')
    expect(w.get('[data-test="case-execution"]').findAll('button').map(button => button.text())).toEqual(['미실시', '실시', '불량', '안함'])
    await pick(w, 'case-execution', '실시')
    expect(fake.writes().map(write => write.route)).toEqual(['POST /api/v1/test-cases/tc_3/runs', 'POST /api/v1/test-case-runs/tcx_new0/result'])
    expect(fake.writes()[1]!.body).toMatchObject({ state: 'done', outcome: 'pass' })
    expect(cell(w, 'TC-003', 'execution').text()).toBe('실시')
  })

  it('failed and not done ask their one-line reason first', async () => {
    const w = await open()
    await openCase(w, 'TC-002')
    await pick(w, 'case-execution', '안함')
    expect(fake.writes()).toEqual([])
    await w.get('[data-test="case-skip-reason"]').setValue('Not on this device')
    await click(w, '[data-test="case-skip-submit"]')
    expect(fake.writes()[1]!.body).toMatchObject({ state: 'skipped', skip_reason: 'Not on this device' })
    await openCase(w, 'TC-003')
    await pick(w, 'case-execution', '불량')
    expect(fake.writes()).toHaveLength(2)
    await w.get('[data-test="case-broken-reason"]').setValue('Wrong order')
    await click(w, '[data-test="case-broken-submit"]')
    expect(fake.writes().at(-1)!.body).toMatchObject({ state: 'broken', broken_reason: 'Wrong order' })
  })

  it('delete asks first, then removes the case and closes its window', async () => {
    const w = await open()
    await openCase(w, 'TC-003')
    await click(w, '[data-test="case-delete"]')
    expect(w.get('[data-test="case-delete-confirm"]').text()).toContain('TC-003')
    await click(w, '[data-test="case-delete-submit"]')
    expect(fake.writes().map(write => write.route)).toEqual(['POST /api/v1/test-cases/tc_3/remove'])
    expect(ui.session().windows.case.open).toBe(false)
    expect(w.findAll('[data-test="test-scenario-row"]').map(r => r.attributes('data-case'))).toEqual(['TC-001', 'TC-002'])
  })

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
