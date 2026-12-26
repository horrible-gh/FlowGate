import { describe, expect, it } from 'vitest'
import type { TestScenarioRow } from '@/features/document'
import TestScenarioList from '@/features/documentWindow/TestScenarioList.vue'
import { mountApp } from '@testkit/mount/mountApp'

const row = (caseId: string, fields: Partial<TestScenarioRow> = {}): TestScenarioRow => ({
  caseId, title: `${caseId} 제목`, check: 'manual', checker: 'human', result: 'pass', resultBy: null, resultAt: null,
  skipReason: null, openRemarks: 0, resolvedRemarks: 0, evidence: { input: 0, log: 0, output: 0, total: 0 }, ...fields,
})

describe('scenario and report list columns', () => {
  it('draws id, title, execution, review result and attachments as the header row, with no remark column', async () => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows: [row('TC-1', { openRemarks: 2 }), row('TC-2')], interactive: true } })
    expect(wrapper.findAll('thead th').map((th) => th.text())).toEqual(['케이스ID', '제목', '실시', '결과', '첨부', ''])
    expect(wrapper.findAll('[data-test="test-scenario-remarks"]')).toHaveLength(0)
    expect(wrapper.find('[data-test="test-scenario-open"]').exists()).toBe(true)
  })

  it('reads execution from the recorded result unless given, the review result from the review, and counts the evidence as attachments', async () => {
    const rows = [
      row('TC-1', { evidence: { input: 1, log: 1, output: 0, total: 2 } }),
      row('TC-2', { result: 'skip', skipReason: 'No device', reviewResult: 'pass', reviewNote: '' }),
      row('TC-3', { result: 'skip' }),
      row('TC-4', { result: 'not_run', execution: 'done', reviewResult: 'fail', reviewNote: 'Wrong order' }),
    ]
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    const cell = (id: string, test: string) => wrapper.get(`[data-case="${id}"] [data-test="test-scenario-${test}"]`)
    expect(['TC-1', 'TC-2', 'TC-3', 'TC-4'].map((id) => [cell(id, 'execution').text(), cell(id, 'result').text()])).toEqual([
      ['실시', '미실시'], ['안함', '합격'], ['불량', '미실시'], ['실시', '불합격'],
    ])
    expect(cell('TC-2', 'execution').attributes('title')).toBe('No device')
    expect(cell('TC-4', 'result').attributes('title')).toBeUndefined()
    expect(cell('TC-1', 'evidence').text()).toBe('📎2')
    expect(wrapper.find('[data-case="TC-2"] [data-test="test-scenario-evidence"]').exists()).toBe(false)
  })

  it('sums the review results on the summary line and adds broken and skipped only when there are any', async () => {
    const tally = (wrapper: { findAll: (selector: string) => { text: () => string }[] }) => wrapper.findAll('[data-test^="test-scenario-tally-"]').map((item) => item.text())
    const plain = await mountApp(TestScenarioList, { props: { rows: [row('TC-1', { reviewResult: 'pass' }), row('TC-2')] } })
    expect(tally(plain.wrapper)).toEqual(['합격 1', '불합격 0', '실시 1'])
    expect(plain.wrapper.get('.tsl-count').text()).toBe('2 케이스')
    const more = await mountApp(TestScenarioList, { props: { rows: [row('TC-1', { reviewResult: 'fail' }), row('TC-2', { result: 'skip' }), row('TC-3', { result: 'skip', skipReason: 'n/a' })] } })
    expect(tally(more.wrapper)).toEqual(['합격 0', '불합격 1', '실시 2', '불량 1', '안함 1'])
  })

  it('counts a case without a review result as run when it ran and as not run when both columns are not run', async () => {
    const rows = [row('TC-1'), row('TC-2', { execution: 'skipped' }), row('TC-3', { result: 'not_run' }), row('TC-4', { result: 'not_run' }), row('TC-5', { result: 'not_run', reviewResult: 'fail' })]
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    const tally = wrapper.findAll('[data-test^="test-scenario-tally-"]').map((item) => item.text())
    expect(tally).toEqual(['합격 0', '불합격 1', '실시 2', '미실시 2', '안함 1'])
    expect(wrapper.get('[data-test="test-scenario-tally-done"]').classes()).toEqual(['tsl-result', 'tsl-result--done'])
    expect(wrapper.findAll('[data-test="test-scenario-result"]').map((item) => item.text())).toEqual(['미실시', '미실시', '미실시', '미실시', '불합격'])
  })

  it.each([['ko', ['합격 0', '불합격 0', '실시 1']], ['en', ['Pass 0', 'Fail 0', 'Run 1']], ['ja', ['合格 0', '不合格 0', '実施 1']]] as const)('leaves out a count of zero besides pass and fail in %s', async (locale, words) => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows: [row('TC-1')] }, locale })
    expect(wrapper.findAll('[data-test^="test-scenario-tally-"]').map((item) => item.text())).toEqual(words)
  })
})

describe('a pass after a fix', () => {
  const rows = [
    row('TC-1', { reviewResult: 'pass' }), row('TC-2', { reviewResult: 'pass', passedAfterFix: true }), row('TC-3', { reviewResult: 'fail' }),
    row('TC-4'), row('TC-5', { reviewResult: 'pass', passedAfterFix: true }), row('TC-6', { reviewResult: 'pass', passedAfterFix: false }),
  ]
  const words = (wrapper: { findAll: (selector: string) => { text: () => string }[] }) => wrapper.findAll('[data-test^="test-scenario-tally-"]').map((item) => item.text())

  it('is counted apart from the other passes, between pass and fail, and the numbers add up to the cases', async () => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    expect(words(wrapper)).toEqual(['합격 2', '수정 후 합격 2', '불합격 1', '실시 1'])
    expect(words(wrapper).reduce((sum, word) => sum + Number(word.split(' ').at(-1)), 0)).toBe(rows.length)
    expect(wrapper.get('.tsl-count').text()).toBe('6 케이스')
  })

  it('has no place on the summary line when there is none, or while the results are not known', async () => {
    const none = await mountApp(TestScenarioList, { props: { rows: rows.filter((item) => !item.passedAfterFix) } })
    expect(words(none.wrapper)).toEqual(['합격 2', '불합격 1', '실시 1'])
    const unknown = await mountApp(TestScenarioList, { props: { rows, reviews: 'loading' } })
    expect(words(unknown.wrapper)).toEqual(['합격 –', '불합격 –', '미실시 –'])
  })

  it('reads as a pass in the list and differs in its color only', async () => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    const cell = (id: string) => wrapper.get(`[data-case="${id}"] [data-test="test-scenario-result"]`)
    expect([cell('TC-1').text(), cell('TC-2').text()]).toEqual(['합격', '합격'])
    expect([cell('TC-1').classes(), cell('TC-2').classes()]).toEqual([['tsl-result', 'tsl-result--pass'], ['tsl-result', 'tsl-result--fixed']])
    expect(wrapper.get('[data-test="test-scenario-tally-fixed"]').classes()).toEqual(['tsl-result', 'tsl-result--fixed'])
  })

  it.each([['ko', '수정 후 합격 2', '합격'], ['en', 'Passed after fix 2', 'Pass'], ['ja', '修正後合格 2', '合格']] as const)('is named in %s', async (locale, tally, result) => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows }, locale })
    expect(wrapper.get('[data-test="test-scenario-tally-fixed"]').text()).toBe(tally)
    expect(wrapper.get('[data-case="TC-2"] [data-test="test-scenario-result"]').text()).toBe(result)
  })
})

describe('a case carried out again after a fail', () => {
  const rows = [
    row('TC-1', { retested: true }), row('TC-2', { retested: true, reviewResult: 'pass', passedAfterFix: true }), row('TC-3', { retested: true, reviewResult: 'pass' }),
    row('TC-4'), row('TC-5', { execution: 'broken', reviewResult: 'fail' }), row('TC-6', { result: 'not_run' }),
  ]
  const words = (wrapper: { findAll: (selector: string) => { text: () => string }[] }) => wrapper.findAll('[data-test^="test-scenario-tally-"]').map((item) => item.text())

  it('is counted apart from the other runs until it has a result, and the results add up to the cases', async () => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    expect(words(wrapper)).toEqual(['합격 1', '수정 후 합격 1', '불합격 1', '재실시 1', '실시 1', '미실시 1', '불량 1'])
    expect(words(wrapper).filter((word) => !word.startsWith('불량')).reduce((sum, word) => sum + Number(word.split(' ').at(-1)), 0)).toBe(rows.length)
    expect(wrapper.get('[data-test="test-scenario-tally-retested"]').classes()).toEqual(['tsl-result', 'tsl-result--retested'])
  })

  it('reads as run in the list and keeps its color after it passed', async () => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    const cell = (id: string) => wrapper.get(`[data-case="${id}"] [data-test="test-scenario-execution"]`)
    expect(['TC-1', 'TC-2', 'TC-3', 'TC-4', 'TC-5'].map((id) => [cell(id).text(), cell(id).classes().at(-1)])).toEqual([
      ['실시', 'tsl-result--retested'], ['실시', 'tsl-result--retested'], ['실시', 'tsl-result--retested'], ['실시', 'tsl-result--done'], ['불량', 'tsl-result--broken'],
    ])
  })

  it('has no place on the summary line when there is none, or while the results are not known', async () => {
    const none = await mountApp(TestScenarioList, { props: { rows: rows.slice(1) } })
    expect(none.wrapper.find('[data-test="test-scenario-tally-retested"]').exists()).toBe(false)
    const unknown = await mountApp(TestScenarioList, { props: { rows, reviews: 'loading' } })
    expect(unknown.wrapper.find('[data-test="test-scenario-tally-retested"]').exists()).toBe(false)
  })

  it.each([['ko', '재실시 1', '실시'], ['en', 'Rerun 1', 'Run'], ['ja', '再実施 1', '実施']] as const)('is named in %s', async (locale, tally, execution) => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows }, locale })
    expect(wrapper.get('[data-test="test-scenario-tally-retested"]').text()).toBe(tally)
    expect(wrapper.get('[data-case="TC-1"] [data-test="test-scenario-execution"]').text()).toBe(execution)
  })
})

describe('the reason of a broken case', () => {
  it.each([['ko', '사유: Wrong order'], ['en', 'Reason: Wrong order'], ['ja', '理由: Wrong order']] as const)('is under its title in %s', async (locale, line) => {
    const rows = [row('TC-1', { result: 'not_run', execution: 'broken', brokenReason: 'Wrong order' })]
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows, interactive: true }, locale })
    expect(wrapper.get('.tsl-title [data-test="test-scenario-broken-reason"]').text()).toBe(line)
  })

  it('has no line without a reason, or on a case that is not broken', async () => {
    const rows = [row('TC-1', { result: 'not_run', execution: 'broken', brokenReason: null }), row('TC-2', { execution: 'done', brokenReason: 'Wrong order' })]
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    expect(wrapper.find('[data-test="test-scenario-broken-reason"]').exists()).toBe(false)
  })
})

describe('the reason of a skipped case', () => {
  it('stays in the tooltip of its execution when a fail makes it read as broken', async () => {
    const skipped = { result: 'skip', resultBy: { kind: 'human', name: 'Kim' }, skipReason: 'No device' } as const
    const rows = [row('TC-1', { ...skipped, execution: 'skipped' }), row('TC-2', { ...skipped, execution: 'broken', reviewResult: 'fail' })]
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    const cell = (id: string) => wrapper.get(`[data-case="${id}"] [data-test="test-scenario-execution"]`)
    expect(['TC-1', 'TC-2'].map((id) => [cell(id).text(), cell(id).attributes('title')])).toEqual([['안함', 'Kim · No device'], ['불량', 'Kim · No device']])
    expect(wrapper.find('[data-test="test-scenario-broken-reason"]').exists()).toBe(false)
  })
})

describe('scenario and report list order', () => {
  const ids = (wrapper: { findAll: (selector: string) => { attributes: (name: string) => string | undefined }[] }) =>
    wrapper.findAll('[data-test="test-scenario-row"]').map((tr) => tr.attributes('data-case'))

  it('draws the rows in case-id order, not the document order', async () => {
    const rows = ['TC-001', 'TC-018', 'TC-038', 'TC-019', 'TC-032', 'TC-020', 'TC-039', 'TC-035'].map((id) => row(id))
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows, interactive: true } })
    expect(ids(wrapper)).toEqual(['TC-001', 'TC-018', 'TC-019', 'TC-020', 'TC-032', 'TC-035', 'TC-038', 'TC-039'])
    expect(rows.map((r) => r.caseId)[2]).toBe('TC-038')
  })

  it('compares the numbers as numbers and keeps one prefix together', async () => {
    const rows = ['TC-10', 'UI-2', 'TC-2', 'UI-1', 'TC-1'].map((id) => row(id))
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows } })
    expect(ids(wrapper)).toEqual(['TC-1', 'TC-2', 'TC-10', 'UI-1', 'UI-2'])
  })
})
