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
    expect(cell('TC-4', 'result').attributes('title')).toBe('Wrong order')
    expect(cell('TC-1', 'evidence').text()).toBe('📎2')
    expect(wrapper.find('[data-case="TC-2"] [data-test="test-scenario-evidence"]').exists()).toBe(false)
  })

  it('sums the review results on the summary line and adds broken and skipped only when there are any', async () => {
    const tally = (wrapper: { findAll: (selector: string) => { text: () => string }[] }) => wrapper.findAll('[data-test^="test-scenario-tally-"]').map((item) => item.text())
    const plain = await mountApp(TestScenarioList, { props: { rows: [row('TC-1', { reviewResult: 'pass' }), row('TC-2')] } })
    expect(tally(plain.wrapper)).toEqual(['합격 1', '불합격 0', '미실시 1'])
    expect(plain.wrapper.get('.tsl-count').text()).toBe('2 케이스')
    const more = await mountApp(TestScenarioList, { props: { rows: [row('TC-1', { reviewResult: 'fail' }), row('TC-2', { result: 'skip' }), row('TC-3', { result: 'skip', skipReason: 'n/a' })] } })
    expect(tally(more.wrapper)).toEqual(['합격 0', '불합격 1', '미실시 2', '불량 1', '안함 1'])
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
