import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import Panel from '@/features/ai/policy/QuestionPolicyPanel.vue'
import AiPolicyPanel from '@/features/ai/policy/AiPolicyPanel.vue'
import * as api from '@/features/ai/policy/api'
import type { PolicySectionKey, PolicySectionState } from '@/features/ai/policy/api'

// flowgate.v02test.0057 F57-4: 방침 › 질의 · 레포트 · 테스트 — one box per section of the policy layer, each with its own
// text, its policy-AI check (on/off, checking AI) and "AI와 정하기" drafting that section.
vi.mock('@/features/ai/policy/api')
const row = (section: PolicySectionKey, over: Partial<PolicySectionState> = {}): PolicySectionState =>
  ({ section, body: '', enabled: section !== 'test', provider_id: null, updated_at: null, ...over })
beforeEach(() => {
  vi.resetAllMocks(); i18n.global.locale.value = 'ko'
  vi.mocked(api.loadPolicy).mockResolvedValue({ body: '질의 방침', updated_at: null })
  vi.mocked(api.loadSections).mockResolvedValue([row('qa', { body: '질의 방침' }), row('report', { body: '- 표 위주로', provider_id: 'light' }), row('test')])
  vi.mocked(api.loadProviders).mockResolvedValue([{ id: 'light', name: 'AI 가벼움' }, { id: 'chosen', name: 'AI B' }])
  vi.mocked(api.saveSection).mockImplementation(async (section, patch) => ({ ...row(section), body: '- 표 위주로', provider_id: 'light', ...patch }) as PolicySectionState)
  vi.mocked(api.startAssistant).mockResolvedValue({ request_id: 'r' })
  vi.mocked(api.assistantResult).mockResolvedValue({ status: 'completed', reply: { message: '이해했습니다', choices: [], policy: '- 표 위주로 짧게' } })
})
const stubs = { ModelessShell: { props: ['open'], template: `<div v-if="open"><slot /></div>` } }
const mountPanel = (section: PolicySectionKey) => mount(Panel, { props: { section }, global: { plugins: [i18n], stubs } })

it('lists 질의, 레포트 and 테스트 on the 방침 tab and opens each section in its own box', async () => {
  const w = mount(AiPolicyPanel, { global: { plugins: [i18n], stubs } }); await flushPromises()
  const items = w.findAll('.policy-nav-item')
  // flowgate.v02test.0057 F57-6: the former 질의 방침 is the policy layer's QA section (R 4.2 item 4).
  expect(items.map(b => b.text())).toEqual(['QA (질의)', '레포트', '테스트'])
  expect(w.get('[data-test="question-policy"]').attributes('data-policy-section')).toBe('qa')
  expect(w.get('.qp-title').text()).toBe('QA 방침 (질의)')
  await items[1].trigger('click'); await flushPromises()
  expect(w.get('[data-test="question-policy"]').attributes('data-policy-section')).toBe('report')
  expect(w.get('.qp-title').text()).toBe('레포트 방침')
  expect(w.get('[data-test="qp-preview"]').text()).toContain('표 위주로')
  w.unmount()
})

it('report: reads and saves its text through the section route and keeps the question policy route for 질의', async () => {
  const w = mountPanel('report'); await flushPromises()
  expect(api.loadPolicy).not.toHaveBeenCalled()
  expect(w.get('.qp-foot code').text()).toBe('[사용자 레포트 방침]')
  await w.get('[data-test="qp-mode-edit"]').trigger('click')
  const box = w.get('#report-policy-body')
  expect(box.attributes('placeholder')).toContain('표 위주로')
  await box.setValue('- 표 위주로\n- 코드는 빼기')
  await w.get('[data-test="qp-save"]').trigger('click'); await flushPromises()
  expect(api.saveSection).toHaveBeenCalledWith('report', { body: '- 표 위주로\n- 코드는 빼기' })
  expect(api.savePolicy).not.toHaveBeenCalled()
  w.unmount()
})

it('report: the check switch and the checking AI save at once; the default follows the review AI setting', async () => {
  const w = mountPanel('report'); await flushPromises()
  const toggle = w.get('[data-test="qp-check-enabled"]'), picker = w.get('[data-test="qp-check-ai"]')
  expect((toggle.element as HTMLInputElement).checked).toBe(true)
  expect((picker.element as HTMLSelectElement).value).toBe('light')
  expect(picker.findAll('option').map(o => o.text())).toEqual(['검수 AI 설정 따름 (기본)', 'AI 가벼움', 'AI B'])
  expect(w.get('.qp-check-hint').text()).toContain('레포트를 제출하기 전에')
  await picker.setValue(''); await flushPromises()
  expect(api.saveSection).toHaveBeenLastCalledWith('report', { provider_id: null })
  await toggle.setValue(false); await flushPromises()
  expect(api.saveSection).toHaveBeenLastCalledWith('report', { enabled: false })
  expect((w.get('[data-test="qp-check-ai"]').element as HTMLSelectElement).disabled).toBe(true)
  w.unmount()
})

it('a failed settings save puts the switch back and says so', async () => {
  vi.mocked(api.saveSection).mockRejectedValueOnce(new Error('offline'))
  const w = mountPanel('qa'); await flushPromises()
  await w.get('[data-test="qp-check-enabled"]').setValue(false); await flushPromises()
  expect(api.saveSection).toHaveBeenCalledWith('qa', { enabled: false })
  expect((w.get('[data-test="qp-check-enabled"]').element as HTMLInputElement).checked).toBe(true)
  expect(w.find('[role="alert"]').exists()).toBe(true)
  w.unmount()
})

it('test: only the text and a note that nothing checks it yet', async () => {
  const w = mountPanel('test'); await flushPromises()
  expect(w.get('.qp-title').text()).toBe('테스트 방침')
  expect(w.find('[data-test="qp-check"]').exists()).toBe(false)
  expect(w.get('[data-test="qp-test-note"]').text()).toContain('작업 AI 지시문에 들어갑니다')
  expect(w.get('.qp-foot code').text()).toBe('[사용자 테스트 방침]')
  expect(w.find('#test-policy-body').exists()).toBe(true)   // empty: opens in the editor
  w.unmount()
})

it('"AI와 정하기" drafts the open section: report sends its section, 질의 sends none as before', async () => {
  for (const [section, extra] of [['report', ['report']], ['qa', []]] as const) {
    vi.mocked(api.startAssistant).mockClear()
    const w = mountPanel(section); await flushPromises()
    await w.get('[data-test="qp-assist"]').trigger('click')
    await w.get('.policy-dialog select').setValue('chosen')
    await w.findAll('button').find(b => b.text() === '대화 시작')!.trigger('click'); await flushPromises()
    const body = section === 'qa' ? '질의 방침' : '- 표 위주로'
    expect(api.startAssistant).toHaveBeenCalledWith('chosen', body, [], 'ko', ...extra)
    w.unmount()
  }
})

it('a section that cannot be read does not open as an empty box that could overwrite it', async () => {
  vi.mocked(api.loadSections).mockRejectedValueOnce(new Error('offline'))
  const w = mountPanel('report'); await flushPromises()
  expect(w.find('[data-test="qp-mode-edit"]').exists()).toBe(true)
  await w.get('[data-test="qp-mode-edit"]').trigger('click')
  expect(w.find('[data-test="qp-save"]').attributes('disabled')).toBeDefined()
  expect(w.find('[role="alert"]').exists()).toBe(true)
  w.unmount()
})
