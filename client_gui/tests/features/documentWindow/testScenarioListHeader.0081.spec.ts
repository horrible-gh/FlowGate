import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import type { TestScenarioRow } from '@/features/document'
import TestScenarioList from '@/features/documentWindow/TestScenarioList.vue'

// v02test.0081 F81-25 (0049-T 2): the report list (inspector report / scenario windows and the document window's
// report / scenario bodies all draw TestScenarioList) broke the "지적" column title one letter per line. The title
// column takes the spare width (width: 100%), so a column whose cells are all empty shrank to the narrowest width of
// its title. Every column title is kept on one line.
registerAppMessages(i18n)
beforeEach(() => { i18n.global.locale.value = 'ko' })

const row = (caseId: string, openRemarks = 0): TestScenarioRow => ({
  caseId, title: `${caseId} 제목`, check: 'manual', checker: 'human', result: 'pass', resultBy: null, resultAt: null,
  skipReason: null, openRemarks, resolvedRemarks: 0, evidence: { input: 0, log: 0, output: 0, total: 0 },
})
const style = readFileSync(resolve(__dirname, '../../../src/features/documentWindow/TestScenarioList.vue'), 'utf8').split('<style')[1] ?? ''
function rule(selector: string): string {
  const at = style.search(new RegExp(`(^|\\n)${selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')} \\{`))
  expect(at, selector).toBeGreaterThanOrEqual(0)
  return style.slice(at, style.indexOf('}', at))
}

describe('scenario / report list column titles', () => {
  it('keeps every column title on one line (the th rule does not wrap)', () => {
    expect(rule('th')).toMatch(/white-space:\s*nowrap/)
  })

  it('draws the 지적 title as a th of the header row, with no remark in any row (the case that broke it)', () => {
    const wrapper = mount(TestScenarioList, { props: { rows: [row('TC-1'), row('TC-2')], interactive: true }, global: { plugins: [i18n] } })
    const titles = wrapper.findAll('thead th').map((th) => th.text())
    expect(titles.slice(0, 4)).toEqual(['케이스ID', '제목', '결과', '지적'])
    expect(wrapper.findAll('[data-test="test-scenario-remarks"]')).toHaveLength(0)
    wrapper.unmount()
  })

  it('leaves the rest of the list as it was: remark count, open button and the title column taking the width', () => {
    const wrapper = mount(TestScenarioList, { props: { rows: [row('TC-1', 2)], interactive: true }, global: { plugins: [i18n] } })
    expect(wrapper.find('[data-test="test-scenario-remarks"]').text()).toBe('💬 2')
    expect(wrapper.find('[data-test="test-scenario-open"]').exists()).toBe(true)
    expect(rule('.tsl-title')).toMatch(/width:\s*100%/)
    expect(rule('.tsl-remarks, .tsl-evidence, .tsl-open')).toMatch(/white-space:\s*nowrap/)
    wrapper.unmount()
  })
})

// F81: the list followed the scenario document order, so a scenario whose rewrite slotted new cases next to related
// ones (TC-018, TC-038, TC-019 …) showed its case ids out of order. The list is drawn in case-id order.
describe('scenario / report list order', () => {
  const ids = (wrapper: ReturnType<typeof mount>) => wrapper.findAll('[data-test="test-scenario-row"]').map((tr) => tr.attributes('data-case'))

  it('draws the rows in case-id order, not the document order', () => {
    const rows = ['TC-001', 'TC-018', 'TC-038', 'TC-019', 'TC-032', 'TC-020', 'TC-039', 'TC-035'].map((id) => row(id))
    const wrapper = mount(TestScenarioList, { props: { rows, interactive: true }, global: { plugins: [i18n] } })
    expect(ids(wrapper)).toEqual(['TC-001', 'TC-018', 'TC-019', 'TC-020', 'TC-032', 'TC-035', 'TC-038', 'TC-039'])
    expect(rows.map((r) => r.caseId)[2]).toBe('TC-038')
    wrapper.unmount()
  })

  it('compares the numbers as numbers and keeps one prefix together', () => {
    const rows = ['TC-10', 'UI-2', 'TC-2', 'UI-1', 'TC-1'].map((id) => row(id))
    const wrapper = mount(TestScenarioList, { props: { rows }, global: { plugins: [i18n] } })
    expect(ids(wrapper)).toEqual(['TC-1', 'TC-2', 'TC-10', 'UI-1', 'UI-2'])
    wrapper.unmount()
  })
})
