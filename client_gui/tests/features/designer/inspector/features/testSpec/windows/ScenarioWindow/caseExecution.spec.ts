import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { testCardWindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { testScenarioServer, type TestScenarioFake } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { row, cell, click, openCase, pick, option, documentCalls } from '@testkit/seed/features/designer/inspector/features/testSpec/scenarioWindowChecks'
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
})
