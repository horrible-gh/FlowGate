// What a verdict makes of a case's execution in the scenario window and the case window beside it: a case left broken by a
// fail, the reasons kept or not shown with it, and a case carried out again after a fail.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { testCardWindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { scenarioFixture, testScenarioServer, type TestScenarioFake } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let ui: WindowsUi
let fake: TestScenarioFake
beforeEach(() => { fakeClock(); testCardWindowServer(); ui = windowsUi() })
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

describe('a verdict and the execution it is on', () => {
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
})
