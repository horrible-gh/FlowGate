// The case window on the scenario API (F198-4 design 6): the list with each case's current state, its previous result
// and review kept muted, the approval line and what changed since, the runs it starts, the removed cases, and the case
// detail with its definition, histories, evidence and remarks. Every write goes to the scenario API only.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { testCardWindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { SCENARIO_AT, testScenarioServer, type TestScenarioFake } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { documentHistoryWhen } from '@/features/documentWindow'

installInspectorFeatureMessages()

let ui: WindowsUi
let fake: TestScenarioFake
beforeEach(() => {
  fakeClock()
  testCardWindowServer()
  ui = windowsUi()
})
afterEach(() => ui.dispose())

const open = async (initial: Parameters<typeof testScenarioServer>[0] = {}, locale: 'ko' | 'en' | 'ja' = 'ko') => {
  fake = testScenarioServer(initial)
  return ui.render(['scenario'], null, locale)
}
const row = (w: VueWrapper, label: string) => w.get(`[data-test="cw-row"][data-case="${label}"]`)
const cell = (w: VueWrapper, label: string, name: string) => row(w, label).get(`[data-test="cw-${name}"]`)
const click = async (w: VueWrapper, selector: string) => { await w.get(selector).trigger('click'); await settle(4) }
const openCase = async (w: VueWrapper, label: string) => { await row(w, label).get('[data-test="cw-open"]').trigger('click'); await settle(4) }
/** Every write since the test began: none may go to the document-era routes. */
const documentWrites = () => apiFake.requests.filter(request => request.method !== 'GET' && /\/documents?\//.test(request.path))
const at = documentHistoryWhen(SCENARIO_AT)

describe('the case list', () => {
  it('shows a card without a scenario only the create button, which secures it through the scenario API', async () => {
    const w = await open({ scenario: null })
    expect(w.findAll('[data-test="cw-row"]')).toHaveLength(0)
    expect(w.find('[data-test="cw-add"]').exists()).toBe(false)
    expect(w.get('[data-test="cw-create"]').text()).toBe('시나리오 만들기')
    await click(w, '[data-test="cw-create"]')
    expect(fake.writes().map(write => write.route)).toEqual([expect.stringMatching(/^POST \/api\/v1\/flows\/[^/]+\/nodes\/[^/]+\/test-scenario$/)])
    expect(w.get('[data-test="cw-title"]').text()).toBe('시나리오: Login')
    expect(w.find('[data-test="cw-create"]').exists()).toBe(false)
  })

  it('has the columns of the design and each case\'s run state, result and review as the server computed them', async () => {
    const w = await open()
    expect(w.get('.ui-modeless-title').text()).toBe('시나리오')
    expect(w.findAll('thead th').map(th => th.text())).toEqual(['', '번호', '제목', '필수', '실행 상태', '결과', '검수', '마지막 실행', '증빙', '리마크'])
    expect(w.findAll('[data-test="cw-row"]').map(r => r.attributes('data-case'))).toEqual(['TC-001', 'TC-002', 'TC-003'])
    expect(cell(w, 'TC-001', 'run').text()).toBe('완료')
    expect(cell(w, 'TC-001', 'outcome').text()).toBe('pass')
    expect(cell(w, 'TC-001', 'review').text()).toBe(`합격 · AI · ${at}`)
    expect(cell(w, 'TC-001', 'evidence').text()).toBe('2')
    expect(cell(w, 'TC-001', 'last').text()).toBe(at)
    expect(cell(w, 'TC-003', 'run').text()).toBe('미실행')
    expect(cell(w, 'TC-003', 'review').text()).toBe(`불합격(미실행) · AI · ${at}`)
    expect(row(w, 'TC-001').text()).toContain('●'); expect(row(w, 'TC-003').text()).not.toContain('●')
    expect(cell(w, 'TC-002', 'remarks').text()).toBe('1')
  })

  it('keeps a case to run again with its previous result and review, muted as previous', async () => {
    const w = await open()
    expect(cell(w, 'TC-002', 'run').text()).toBe('다시 실행 필요(정의 변경)')
    expect(cell(w, 'TC-002', 'outcome').text()).toBe('이전: fail')
    expect(cell(w, 'TC-002', 'review').text()).toBe('이전: 불합격')
    expect(cell(w, 'TC-002', 'outcome').classes()).toContain('cw-prev')
    expect(cell(w, 'TC-002', 'review').classes()).toContain('cw-prev')
    expect(cell(w, 'TC-001', 'review').classes()).not.toContain('cw-prev')
  })

  it('shows the approval and lists the cases changed since it', async () => {
    const w = await open()
    expect(w.get('[data-test="cw-approval"]').text()).toBe(`승인: ✓ ${at} (검수 통과)`)
    expect(w.get('[data-test="cw-changed"]').text()).toBe('승인 이후 변경 1건')
    await click(w, '[data-test="cw-changed"]')
    expect(w.get('[data-test="cw-changed-list"]').text()).toBe('TC-002')
  })

  it('runs the checked cases, and every required case not finished, with a key per press', async () => {
    const w = await open()
    expect(w.get('[data-test="cw-run-selected"]').attributes('disabled')).toBeDefined()
    await row(w, 'TC-003').get('[data-test="cw-select"]').setValue(true)
    await click(w, '[data-test="cw-run-selected"]')
    await click(w, '[data-test="cw-run-open"]')
    const runs = fake.writes().filter(write => write.route === 'POST /api/v1/test-scenarios/tsn_1/runs')
    expect(runs.map(write => ({ ...write.body, idempotency_key: typeof write.body.idempotency_key }))).toEqual([
      { case_ids: ['tc_3'], idempotency_key: 'string' }, { open_cases: true, idempotency_key: 'string' }])
    expect(runs[0]!.body.idempotency_key).not.toBe(runs[1]!.body.idempotency_key)
    expect(cell(w, 'TC-003', 'run').text()).toBe('실행 중')
    expect(documentWrites()).toEqual([])
  })

  it('lists the removed cases from the scenario API, also one in no approval, read only', async () => {
    const w = await open({ approvals: [] })
    expect(w.get('[data-test="cw-removed"]').text()).toBe('제거된 케이스 보기 (1)')
    await click(w, '[data-test="cw-removed"]')
    expect(w.get('[data-test="cw-removed-list"]').text()).toContain('TC-009 · Gone')
    expect(apiFake.requests.filter(request => request.method === 'GET' && /\/(removed-cases|approvals)$/.test(request.path)).map(request => request.path))
      .toEqual(['/api/v1/test-scenarios/tsn_1/removed-cases'])
    await click(w, '[data-test="cw-removed-open"]')
    expect(w.get('[data-test="cw-field-title"] input, input[data-test="cw-field-title"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-test="cw-start"]').exists()).toBe(false)
    expect(w.find('[data-test="cw-remove"]').exists()).toBe(false)
  })

  it.each([['en', 'Scenario: Login', 'Rerun needed (definition changed)'], ['ja', 'シナリオ: Login', '再実行が必要(定義変更)']] as const)('speaks %s', async (locale, title, rerun) => {
    const w = await open({}, locale)
    expect(w.get('[data-test="cw-title"]').text()).toBe(title)
    expect(cell(w, 'TC-002', 'run').text()).toBe(rerun)
  })
})

describe('the case detail', () => {
  it('shows the definition with its working directory and run target, and the histories, evidence and remarks', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    const detail = w.get('[data-test="cw-detail"]')
    expect(detail.get('[data-test="cw-detail-title"]').text()).toBe('TC-001 · Sort')
    expect(detail.text()).toContain('실행 작업 디렉터리'); expect(detail.text()).toContain('실행 대상')
    expect((detail.get('[data-test="cw-field-cwd"] input, input[data-test="cw-field-cwd"]').element as HTMLInputElement).value).toBe('server')
    expect((detail.get('[data-test="cw-field-target"] input, input[data-test="cw-field-target"]').element as HTMLInputElement).value).toBe('tests/test_sort.py')
    expect(detail.findAll('[data-test="cw-run-row"]')).toHaveLength(1)
    expect(detail.get('[data-test="cw-run-row"]').text()).toContain('abcdef1')
    expect(detail.findAll('[data-test="cw-evidence-file"]').map(file => file.text())).toEqual(['output', 'log'])
    await openCase(w, 'TC-002')
    expect(w.get('[data-test="cw-versions"]').text()).toContain('r1–2')
    expect(w.get('[data-test="cw-unrestored"]').text()).toContain('복원 불가')
    expect(w.get('[data-test="cw-unbound"]').text()).toContain('screenshot')
    expect(w.text()).toContain('이전 증빙(실행 미특정)')
    expect(w.get('[data-test="cw-remark-list"]').text()).toContain('Check the order')
    await openCase(w, 'TC-003')
    expect(w.get('[data-test="cw-reviews"]').text()).toContain('불합격(미실행)')
  })

  it('has no result entry for a code case: it starts a run, and a running one can only be cancelled', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    expect(w.find('[data-test="cw-record-open"]').exists()).toBe(false)
    await click(w, '[data-test="cw-start"]')
    expect(fake.writes().map(write => write.route)).toEqual(['POST /api/v1/test-cases/tc_1/runs'])
    expect(w.find('[data-test="cw-start"]').exists()).toBe(false)
    expect(w.find('[data-test="cw-record-open"]').exists()).toBe(false)
    await click(w, '[data-test="cw-cancel"]')
    expect(fake.writes().at(-1)!.route).toBe('POST /api/v1/test-case-runs/tcx_new0/cancel')
  })

  it('records a manual case\'s result on the run it started', async () => {
    const w = await open()
    await openCase(w, 'TC-003')
    await click(w, '[data-test="cw-start"]')
    await click(w, '[data-test="cw-record-open"]')
    await w.get('[data-test="cw-record-state"] [data-value="fail"], [data-test="cw-record-state"] button:nth-child(2)').trigger('click'); await settle(2)
    await click(w, '[data-test="cw-record-submit"]')
    const result = fake.writes().find(write => write.route.endsWith('/result'))!
    expect(result.route).toBe('POST /api/v1/test-case-runs/tcx_new0/result')
    expect(result.body).toMatchObject({ state: 'done', outcome: 'fail' })
    expect(cell(w, 'TC-003', 'run').text()).toBe('완료')
    expect(documentWrites()).toEqual([])
  })

  it('saves only the changed fields with the definition version it was read at', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    await w.get('[data-test="cw-field-cwd"] input, input[data-test="cw-field-cwd"]').setValue('server/tests')
    await click(w, '[data-test="cw-save"]')
    expect(fake.writes()).toEqual([{ route: 'PATCH /api/v1/test-cases/tc_1', body: { run_cwd: 'server/tests', expected_definition_version: 1 } }])
  })

  it('adds a case with the next free number and opens it', async () => {
    const w = await open()
    await click(w, '[data-test="cw-add"]')
    const input = (name: string) => w.get(`[data-test="cw-field-${name}"] input, [data-test="cw-field-${name}"] textarea, input[data-test="cw-field-${name}"], textarea[data-test="cw-field-${name}"]`)
    expect((input('label').element as HTMLInputElement).value).toBe('TC-004')
    await input('title').setValue('Logout'); await input('procedure').setValue('Press it'); await input('expected').setValue('Signed out')
    await click(w, '[data-test="cw-save"]')
    const write = fake.writes()[0]!
    expect(write.route).toBe('POST /api/v1/test-scenarios/tsn_1/cases')
    expect(write.body.cases).toEqual([expect.objectContaining({ case_label: 'TC-004', title: 'Logout', procedure: 'Press it', expected: 'Signed out', check_method: 'manual', checker: 'human', required: true })])
    expect(w.findAll('[data-test="cw-row"]').map(r => r.attributes('data-case'))).toContain('TC-004')
    expect(w.get('[data-test="cw-detail-title"]').text()).toBe('TC-004 · Logout')
  })

  it('adds a remark to the case', async () => {
    const w = await open()
    await openCase(w, 'TC-001')
    await w.get('[data-test="cw-remark-text"] textarea, textarea[data-test="cw-remark-text"]').setValue('Too slow')
    await click(w, '[data-test="cw-remark-submit"]')
    expect(fake.writes()).toEqual([{ route: 'POST /api/v1/test-cases/tc_1/remarks', body: { text: 'Too slow', phase: 'test_run' } }])
    expect(w.get('[data-test="cw-remark-list"]').text()).toContain('Too slow')
  })
})
