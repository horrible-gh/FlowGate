// v02test.0172 F172-16: the report window (2 · 6), 📎 as a button (3) and one click on a title (7).
import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { toTestSpecScenario, type TestOverallCommentBy, type TestScenarioRow } from '@/features/document'
import TestScenarioList from '@/features/documentWindow/TestScenarioList.vue'
import ReportWindow from '@/features/designer/inspector/features/testSpec/windows/ReportWindow.vue'
import reportSource from '@/features/designer/inspector/features/testSpec/windows/ReportWindow.vue?raw'
import { reportCommentBy, reportRows, reportTally } from '@/features/designer/inspector/features/testSpec/windows/reportWindowModel'
import { evidenceToOpen } from '@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel'
import { documentHistoryWhen } from '@/features/documentWindow'
import { prepareInspectorI18n } from '../../support/inspectorSupport'

const fake = vi.hoisted(() => ({ card: null as unknown, save: vi.fn() }))
vi.mock('@/features/document', async (original) => ({ ...await original<typeof import('@/features/document')>(), testSpecOverallCommentSave: fake.save }))
vi.mock('@/components/ui/ModelessShell.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return { default: defineComponent({ name: 'ModelessShell', setup: (_props, { slots }) => () => h('div', { 'data-test': 'shell' }, slots.default?.()) }) }
})
vi.mock('@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel', async (original) => {
  const { computed, ref } = await import('vue')
  return { ...await original<typeof import('@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel')>(),
    useScenarioWindow: () => ({ card: computed(() => fake.card), shell: ref(null), state: ref({ open: true, minimized: false }), close: () => {}, current: () => true,
      geometry: (_name: string, fallback: number) => fallback }) }
})

const i18n = prepareInspectorI18n()
beforeEach(() => { i18n.global.locale.value = 'ko'; fake.save.mockReset() })

const row = (caseId: string, result: TestScenarioRow['result'], fields: Partial<TestScenarioRow> = {}): TestScenarioRow => ({
  caseId, title: `${caseId} 제목`, check: 'manual', checker: 'human', result, resultBy: null, resultAt: null,
  skipReason: null, openRemarks: 0, resolvedRemarks: 0, evidence: { input: 0, log: 0, output: 0, total: 0 }, ...fields,
})
const ROWS = [
  row('TC-10', 'skip', { skipReason: '환경 없음' }),
  row('TC-2', 'pass', { evidence: { input: 0, log: 1, output: 4, total: 5 }, resultBy: { kind: 'ai', name: 'AI' }, resultAt: '2026-12-11T03:10:00Z' }),
  row('TC-5', 'fail', { evidence: { input: 0, log: 2, output: 5, total: 7 }, resultBy: { kind: 'ai', name: 'AI' }, resultAt: '2026-12-11T03:20:00Z' }),
  row('TC-6', 'pass'), row('TC-7', 'not_run'),
]

describe('F172-16 report rules', () => {
  it('counts every result and keeps only the failed / skipped cases as lines, in case-id order', () => {
    expect(reportTally(ROWS)).toEqual({ pass: 2, fail: 1, not_run: 1, skip: 1 })
    expect(reportRows(ROWS).map(r => r.caseId)).toEqual(['TC-5', 'TC-10'])
    expect(reportRows([row('TC-1', 'pass')])).toEqual([])
  })

  it('names the comment\'s own writer and time (overall_comment_by), never a case result\'s', () => {
    expect(reportCommentBy({ kind: 'human', name: '김검수', at: '2026-12-11T04:00:00Z' })).toEqual({ who: '김검수', at: '2026-12-11T04:00:00Z' })
    expect(reportCommentBy({ kind: 'ai', name: '', at: '2026-12-11T01:00:00Z' })).toEqual({ who: 'AI', at: '2026-12-11T01:00:00Z' })
    expect(reportCommentBy({ kind: 'human', name: '김검수', at: null })).toEqual({ who: '김검수', at: null })
    expect(reportCommentBy(null)).toBeNull()
    expect(reportCommentBy(undefined)).toBeNull()
  })

  it('reads overall_comment_by from the server report, apart from the case results', () => {
    const cases = [{ case_id: 'TC-5', result: 'fail', result_by: { kind: 'ai', name: 'AI' }, result_at: '2026-12-11T05:00:00Z' }]
    expect(toTestSpecScenario({ overall_comment: '총평', overall_comment_by: { kind: 'human', name: '김검수', id: 'u1', at: '2026-12-11T04:00:00Z' }, cases })?.overallCommentBy)
      .toEqual({ kind: 'human', name: '김검수', at: '2026-12-11T04:00:00Z' })
    expect(toTestSpecScenario({ overall_comment: '총평', cases })?.overallCommentBy).toBeNull()
  })

  it('opens the evidence kinds with files once the case listing is read; waits, or ends with none on a failure', () => {
    const facts = { requested: true, caseId: 'TC-5', sourceCaseId: 'TC-5', ready: true, failed: false, counts: { input: 0, log: 2, output: 5 }, open: [] as ('input' | 'log' | 'output')[] }
    expect(evidenceToOpen(facts)).toEqual(['log', 'output'])
    expect(evidenceToOpen({ ...facts, open: ['log'] })).toEqual(['output'])
    expect(evidenceToOpen({ ...facts, ready: false })).toBeNull()
    expect(evidenceToOpen({ ...facts, requested: false })).toBeNull()
    expect(evidenceToOpen({ ...facts, sourceCaseId: null })).toBeNull()
    expect(evidenceToOpen({ ...facts, ready: false, failed: true })).toEqual([])
  })
})

describe('F172-16 scenario list: 📎 and the title open with one click', () => {
  const list = (interactive: boolean) => mount(TestScenarioList, { props: { rows: ROWS, interactive }, global: { plugins: [i18n] } })
  const at = (w: ReturnType<typeof list>, id: string) => w.get(`[data-test="test-scenario-row"][data-case="${id}"]`)

  it('opens the case once from a title click or a row click (no double click needed); ✎ stays and opens once', async () => {
    const w = list(true)
    await at(w, 'TC-5').get('[data-test="test-scenario-title"]').trigger('click')
    await at(w, 'TC-6').trigger('click')
    await at(w, 'TC-7').get('[data-test="test-scenario-open"]').trigger('click')
    expect(w.emitted('open')).toEqual([['TC-5'], ['TC-6'], ['TC-7']])
    expect(at(w, 'TC-5').classes()).toContain('tsl-row--open')
    w.unmount()
  })

  it('draws 📎 as a button that asks for the evidence of its case only', async () => {
    const w = list(true)
    const clip = at(w, 'TC-5').get('[data-test="test-scenario-evidence"]')
    expect(clip.element.tagName).toBe('BUTTON'); expect(clip.text()).toBe('📎 7')
    await clip.trigger('click')
    expect(w.emitted('evidence')).toEqual([['TC-5']]); expect(w.emitted('open')).toBeUndefined()
    w.unmount()
  })

  it('leaves the read-only list (the document window) as it was: plain title and 📎 text, nothing to click', async () => {
    const w = list(false)
    expect(w.find('[data-test="test-scenario-title"]').exists()).toBe(false)
    const clip = at(w, 'TC-5').get('[data-test="test-scenario-evidence"]')
    expect(clip.element.tagName).toBe('SPAN'); expect(clip.text()).toBe('📎7')
    await at(w, 'TC-5').trigger('click'); await clip.trigger('click')
    expect(w.emitted('open')).toBeUndefined(); expect(w.emitted('evidence')).toBeUndefined()
    w.unmount()
  })
})

describe('F172-16 report window', () => {
  /** The comment was last saved by a person, after the AI's newest case result (TC-5, 03:20). */
  const HUMAN_BY: TestOverallCommentBy = { kind: 'human', name: '김검수', at: '2026-12-11T04:00:00Z' }
  function card(comment: string | null = 'AI 총평', by: TestOverallCommentBy | null = HUMAN_BY) {
    return { scenarioRows: ref(ROWS), view: ref({ tsDocId: 'ts-1', activeRun: null, scenario: { overallComment: comment, overallCommentBy: by } }),
      test: { status: ref('ready'), runState: ref({ active: false }) }, openWindow: vi.fn(() => true), reload: vi.fn(async () => {}) }
  }
  const render = (c: ReturnType<typeof card>) => { fake.card = c; return mount(ReportWindow, { props: { target: {} as never }, global: { plugins: [i18n] } }) }

  it('does not draw the scenario list again: the tally line, the failed / skipped lines and the comment', () => {
    const w = render(card())
    expect(reportSource).not.toContain('TestScenarioList')
    expect(w.find('[data-test="test-scenario-list"]').exists()).toBe(false)
    expect(w.findAll('[data-test="report-tally"] > span').map(s => s.text())).toEqual(['합격 2', '불합격 1', '미실시 1', '스킵 1'])
    expect(w.findAll('[data-test="report-case"]').map(r => r.attributes('data-case'))).toEqual(['TC-5', 'TC-10'])
    expect(w.get('[data-test="report-case"][data-case="TC-5"]').text()).toContain('TC-5 제목')
    expect(w.get('[data-test="report-case"][data-case="TC-5"] [data-test="report-case-result"]').text()).toBe('불합격')
    expect(w.find('[data-test="report-case"][data-case="TC-10"] [data-test="report-case-evidence"]').exists()).toBe(false)
    w.unmount()
  })

  it('opens the case from its title or row, and the case with its evidence from 📎', async () => {
    const c = card(), w = render(c)
    const line = w.get('[data-test="report-case"][data-case="TC-5"]')
    await line.get('[data-test="report-case-title"]').trigger('click')
    await line.trigger('click')
    await line.get('[data-test="report-case-evidence"]').trigger('click')
    expect(line.get('[data-test="report-case-evidence"]').text()).toBe('📎 7')
    expect(c.openWindow.mock.calls).toEqual([['case', 'TC-5'], ['case', 'TC-5'], ['case', 'TC-5', { evidence: true }]])
    w.unmount()
  })

  it('writes the comment in the app Textarea / Button: who and when on the left, revert and save only after a change', async () => {
    fake.save.mockResolvedValue(undefined)
    const c = card(), w = render(c)
    const input = w.get('[data-test="report-comment-input"]')
    expect(input.classes()).toContain('ui-textarea')
    expect(w.get('[data-test="report-comment-save"]').classes()).toEqual(expect.arrayContaining(['ui-btn', 'ui-btn--primary']))
    expect(w.get('[data-test="report-comment-by"]').text()).toBe(`김검수 · ${documentHistoryWhen('2026-12-11T04:00:00Z')} 작성`)
    expect(w.get('[data-test="report-comment-save"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-test="report-comment-revert"]').attributes('disabled')).toBeDefined()
    await input.setValue('고친 총평')
    expect(w.get('[data-test="report-comment-save"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="report-comment-revert"]').trigger('click')
    expect((input.element as HTMLTextAreaElement).value).toBe('AI 총평')
    expect(w.get('[data-test="report-comment-save"]').attributes('disabled')).toBeDefined()
    await input.setValue('고친 총평')
    await w.get('[data-test="report-comment-save"]').trigger('click'); await flushPromises()
    expect(fake.save).toHaveBeenCalledWith('ts-1', '고친 총평'); expect(c.reload).toHaveBeenCalledOnce()
    w.unmount()
  })

  it('shows no writer line without a saved comment, or for a comment saved with no writer (not the case results\')', () => {
    for (const c of [card(null), card('AI 총평', null)]) {
      const w = render(c)
      expect(w.find('[data-test="report-comment-by"]').exists()).toBe(false)
      w.unmount()
    }
  })

  it('shows the writer alone when the comment record has no time', () => {
    const w = render(card('AI 총평', { kind: 'ai', name: '', at: null }))
    expect(w.get('[data-test="report-comment-by"]').text()).toBe('AI')
    w.unmount()
  })
})
