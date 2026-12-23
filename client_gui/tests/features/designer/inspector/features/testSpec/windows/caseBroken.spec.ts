// A case recorded as broken with its reason: a code case by one request on the case itself, a direct check on its run; the
// reason under the execution and under the title in the list; and a direct check that keeps the checker it is stored with.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { testCardWindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { scenarioFixture, testScenarioServer, type TestScenarioFake } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

type Raw = Record<string, unknown>
let ui: WindowsUi
let fake: TestScenarioFake
beforeEach(() => { fakeClock(); testCardWindowServer(); ui = windowsUi() })
afterEach(() => ui.dispose())

const row = (w: VueWrapper, label: string) => w.get(`[data-test="test-scenario-row"][data-case="${label}"]`)
const listReason = (w: VueWrapper, label: string) => { const line = row(w, label).find('[data-test="test-scenario-broken-reason"]'); return line.exists() ? line.text() : null }
const option = (w: VueWrapper, name: string, label: string) => w.get(`[data-test="${name}"]`).findAll('button').find(button => button.text() === label)!
const pick = async (w: VueWrapper, name: string, label: string) => { await option(w, name, label).trigger('click'); await settle(4) }
const click = async (w: VueWrapper, selector: string) => { await w.get(selector).trigger('click'); await settle(4) }
/** The scenario window with the case of `label` opened beside it. */
async function openCase(label: string, initial: Parameters<typeof testScenarioServer>[0] = {}, locale: 'ko' | 'en' | 'ja' = 'ko') {
  fake = testScenarioServer(initial)
  const w = await ui.render(['scenario'], null, locale)
  await row(w, label).get('[data-test="test-scenario-title"]').trigger('click'); await settle(4)
  return w
}
/** The fixture with the case of `label` broken on a run of these fields; `more` changes the case's own fields. */
function brokenBy(label: string, run: Raw, more: Raw = {}) {
  const base = scenarioFixture(), found = base.cases.find(item => item.case_label === label)!, caseId = String(found.case_id)
  base.runs = { ...base.runs, [caseId]: [{ ...base.runs.tc_1![0]!, exec_id: 'tcx_broken', case_id: caseId, evidence: [], state: 'broken', outcome: null, ...run }] }
  base.cases = base.cases.map(item => (item === found
    ? { ...item, ...more, current: { ...(item.current as Raw), run_state: 'broken', exec_id: 'tcx_broken', review_result: 'waiting', review: null } } : item))
  return base
}

describe('a person records a code case as broken', () => {
  it('asks the reason first, records it by one request on the case and drops the earlier pass', async () => {
    const w = await openCase('TC-001')
    expect(row(w, 'TC-001').get('[data-test="test-scenario-result"]').text()).toBe('합격')
    await pick(w, 'case-execution', '불량')
    expect(fake.writes()).toEqual([])
    expect(option(w, 'case-execution', '불량').attributes('aria-checked')).toBe('true')
    expect(w.get('[data-test="case-broken-field"]').text()).toContain('불량 사유')
    await w.get('[data-test="case-broken-reason"]').setValue('  Wrong order ')
    await click(w, '[data-test="case-broken-submit"]')
    expect(fake.writes()).toEqual([{ route: 'POST /api/v1/test-cases/tc_1/result', body: { state: 'broken', broken_reason: 'Wrong order', idempotency_key: expect.any(String) } }])
    expect(w.get('[data-test="case-result-by"]').text()).toMatch(/^사람 · Me · /)
    expect(w.get('[data-test="case-broken-shown"]').text()).toBe('Wrong order')
    expect(w.find('[data-test="case-broken-reason"]').exists()).toBe(false)
    expect(row(w, 'TC-001').get('[data-test="test-scenario-execution"]').text()).toBe('불량')
    expect(row(w, 'TC-001').get('[data-test="test-scenario-result"]').text()).toBe('미실시')
    expect(listReason(w, 'TC-001')).toBe('사유: Wrong order')
  })

  it.each(['output_evidence_missing', '불량'])('shows the reason as written, whatever it reads: %s', async (reason) => {
    const w = await openCase('TC-001')
    await pick(w, 'case-execution', '불량')
    await w.get('[data-test="case-broken-reason"]').setValue(reason)
    await click(w, '[data-test="case-broken-submit"]')
    expect(w.get('[data-test="case-broken-shown"]').text()).toBe(reason)
    expect(listReason(w, 'TC-001')).toBe(`사유: ${reason}`)
  })

  it('records nothing without a reason, or when it is cancelled', async () => {
    const w = await openCase('TC-001')
    await pick(w, 'case-execution', '불량')
    await w.get('[data-test="case-broken-reason"]').setValue('   ')
    expect(w.get('[data-test="case-broken-submit"]').attributes('disabled')).toBeDefined()
    await w.get('[data-test="case-broken-reason"]').trigger('keydown', { key: 'Enter' }); await settle(4)
    await click(w, '[data-test="case-broken-cancel"]')
    expect(w.find('[data-test="case-broken-field"]').exists()).toBe(false)
    expect(option(w, 'case-execution', '실시').attributes('aria-checked')).toBe('true')
    expect(fake.writes()).toEqual([])
  })

  it('keeps the written reason when the server refuses it', async () => {
    const w = await openCase('TC-001')
    apiFake.on('POST /api/v1/test-cases/:case/result', () => httpError(409, { error: 'run_in_progress' }))
    await pick(w, 'case-execution', '불량')
    await w.get('[data-test="case-broken-reason"]').setValue('Wrong order')
    await click(w, '[data-test="case-broken-submit"]')
    expect(w.get('[data-test="case-result-failure"]').text()).toContain('run_in_progress')
    expect((w.get('[data-test="case-broken-reason"]').element as HTMLInputElement).value).toBe('Wrong order')
  })

  it('is off while the case runs', async () => {
    const w = await openCase('TC-001')
    await click(w, '[data-test="case-run"]')
    expect(option(w, 'case-execution', '불량').attributes('disabled')).toBeDefined()
  })
})

it('a direct check is recorded as broken on its run with the reason written', async () => {
  const w = await openCase('TC-003')
  await pick(w, 'case-execution', '불량')
  expect(fake.writes()).toEqual([])
  await w.get('[data-test="case-broken-reason"]').setValue('No list')
  await click(w, '[data-test="case-broken-submit"]')
  expect(fake.writes().map(write => write.route)).toEqual(['POST /api/v1/test-cases/tc_3/runs', 'POST /api/v1/test-case-runs/tcx_new0/result'])
  expect(fake.writes()[1]!.body).toMatchObject({ state: 'broken', broken_reason: 'No list' })
  expect(w.get('[data-test="case-broken-shown"]').text()).toBe('No list')
  expect(listReason(w, 'TC-003')).toBe('사유: No list')
})

describe('the reason shown', () => {
  const shows = async (label: string, reason: string | null, run: Raw, more: Raw = {}) => {
    const w = await openCase(label, brokenBy(label, run, more))
    expect(row(w, label).get('[data-test="test-scenario-execution"]').text()).toBe('불량')
    expect(listReason(w, label)).toBe(reason && `사유: ${reason}`)
    const shown = w.find('[data-test="case-broken-shown"]')
    expect(shown.exists() ? shown.text() : null).toBe(reason)
  }

  it.each([
    ['a person on a code case', 'TC-001', 'human', 'Wrong order'],
    ['a person on a code case, in a server code\'s name', 'TC-001', 'human', 'output_evidence_missing'],
    ['a person on a direct check', 'TC-003', 'human', 'No list'],
    ['a person on a direct check, in a server code\'s name', 'TC-003', 'human', 'definition_changed'],
    ['an AI on a direct check', 'TC-003', 'ai', 'blocked'],
  ])('is the one written by %s', async (_by, label, kind, reason) => {
    await shows(label, reason, { actor_kind: kind, broken_reason: reason })
  })

  it.each(['output_evidence_missing', 'no_exit_code', 'engine_job_lost', 'definition_changed', 'blocked', 'command refused: git'])(
    'is not the server\'s on a code case it ran: %s', async (reason) => {
      await shows('TC-001', null, { actor_kind: 'server', broken_reason: reason })
    })

  it('is not the server\'s on a direct check it closed because the definition changed', async () => {
    await shows('TC-003', null, { actor_kind: 'human', broken_reason: 'definition_changed', definition_version: 1 }, { definition_version: 2 })
  })

  it('is not an external tool\'s', async () => {
    await shows('TC-003', null, { actor_kind: 'external', actor_name: 'Device lab', broken_reason: 'No device' }, { checker: 'external' })
  })

  it.each(['불량', 'Broken', '不良'])('is not the word the button once recorded by itself: %s', async (reason) => {
    await shows('TC-003', null, { actor_kind: 'human', broken_reason: reason })
  })

  it('is a moved record\'s own words, not the code it got for having none', async () => {
    const moved = { actor_kind: 'ai', broken_reason: 'blocked', legacy_record: { run_id: 'tsr_1' } }
    await shows('TC-003', null, { ...moved, actual: null })
  })

  it('is a moved record\'s words when it had some', async () => {
    await shows('TC-003', 'No device', { actor_kind: 'ai', broken_reason: 'No device', actual: 'No device', legacy_record: { run_id: 'tsr_1' } })
  })
})

describe('the check of a direct-check case', () => {
  it('a case stored as a person\'s reads as direct check, and saving its title sends no checker', async () => {
    const w = await openCase('TC-002')
    expect(option(w, 'case-mode', '직접 확인').attributes('aria-checked')).toBe('true')
    await w.get('[data-test="case-title"]').setValue('Manual again')
    await click(w, '[data-test="case-save"]')
    expect(fake.writes()).toEqual([{ route: 'PATCH /api/v1/test-cases/tc_2', body: { title: 'Manual again', expected_definition_version: 2 } }])
  })

  it('going to run code and back changes nothing', async () => {
    const w = await openCase('TC-002')
    await pick(w, 'case-mode', '코드 실행'); await pick(w, 'case-mode', '직접 확인')
    expect(w.get('[data-test="case-save"]').attributes('disabled')).toBeDefined()
  })

  it('an external check keeps its own word beside the two', async () => {
    const base = scenarioFixture()
    base.cases = base.cases.map(item => (item.case_id === 'tc_3' ? { ...item, checker: 'external' } : item))
    const w = await openCase('TC-003', base)
    expect(w.get('[data-test="case-mode"]').findAll('button').map(button => button.text())).toEqual(['코드 실행', '직접 확인', '외부 확인'])
    await pick(w, 'case-mode', '직접 확인')
    await click(w, '[data-test="case-save"]')
    expect(fake.writes()[0]!.body).toEqual({ checker: 'ai', expected_definition_version: 1 })
  })

  it.each([['en', ['Run code', 'Direct check'], 'Broken', 'Broken reason'], ['ja', ['コード実行', '直接確認'], '不良', '不良理由']] as const)(
    'is named in %s, as is the broken reason', async (locale, names, broken, reason) => {
      const w = await openCase('TC-001', {}, locale)
      expect(w.get('[data-test="case-mode"]').findAll('button').map(button => button.text())).toEqual(names)
      await pick(w, 'case-execution', broken)
      expect(w.get('[data-test="case-broken-field"]').text()).toContain(reason)
    })
})
