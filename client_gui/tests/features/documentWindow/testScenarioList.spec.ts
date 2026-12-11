import { describe, expect, it } from 'vitest'
import type { TestScenarioRow } from '@/features/document'
import TestScenarioList from '@/features/documentWindow/TestScenarioList.vue'
import { mountApp } from '@testkit/mount/mountApp'

const row = (caseId: string, openRemarks = 0): TestScenarioRow => ({
  caseId, title: `${caseId} 제목`, check: 'manual', checker: 'human', result: 'pass', resultBy: null, resultAt: null,
  skipReason: null, openRemarks, resolvedRemarks: 0, evidence: { input: 0, log: 0, output: 0, total: 0 },
})

describe('scenario and report list column titles', () => {
  it('draws the Remark title as a th of the header row, with no remark in any row', async () => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows: [row('TC-1'), row('TC-2')], interactive: true } })
    const titles = wrapper.findAll('thead th').map((th) => th.text())
    expect(titles.slice(0, 4)).toEqual(['케이스ID', '제목', '결과', '지적'])
    expect(wrapper.findAll('[data-test="test-scenario-remarks"]')).toHaveLength(0)
  })

  it('shows the remark count as a button and an open button for a case with remarks', async () => {
    const { wrapper } = await mountApp(TestScenarioList, { props: { rows: [row('TC-1', 2)], interactive: true } })
    expect(wrapper.find('[data-test="test-scenario-remarks"]').text()).toBe('💬 2')
    expect(wrapper.find('[data-test="test-scenario-open"]').exists()).toBe(true)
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
