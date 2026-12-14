import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import AiPolicyPanel from '@/features/ai/policy/AiPolicyPanel.vue'
import Panel from '@/features/ai/policy/QuestionPolicyPanel.vue'
import type { PolicySectionKey, PolicySectionState } from '@/features/ai/policy/api'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { networkError, serverError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { settle } from '@testkit/time/settle'

// Policy > Q&A / Report / Test: one box per section of the policy layer, each with its own text, its policy-AI check
// (on/off, checking AI) and "Decide with AI" drafting that section.

// The ModelessShell window is replaced by a plain box that shows its content while open.
const PassThroughShell = defineComponent({
  props: { open: Boolean },
  setup(props, { slots }) {
    return () => (props.open ? h('div', slots.default?.()) : null)
  },
})
const stubs = { ModelessShell: PassThroughShell }

const row = (section: PolicySectionKey, over: Partial<PolicySectionState> = {}): PolicySectionState =>
  ({ section, body: '', enabled: section !== 'test', provider_id: null, updated_at: null, ...over })
const SECTIONS = [row('qa', { body: '질의 방침' }), row('report', { body: '- 표 위주로', provider_id: 'light' }), row('test')]
const PROVIDERS = [{ id: 'light', name: 'AI 가벼움' }, { id: 'chosen', name: 'AI B' }]
const SECTION_PATH = '/api/v1/me/policy-sections'
const ASSIST = '/api/v1/me/question-policy/assistant'

/** A section save answers the stored row with the patch applied, as the server does. */
const savedSection = (request: RecordedRequest) => {
  const section = request.path.split('/').at(-1) as PolicySectionKey
  return apiFake.ok({ ...row(section, { body: '- 표 위주로', provider_id: 'light' }), ...(request.body as Partial<PolicySectionState>) })
}

/** Registers the panel's answers; the providers route goes last, since a later route wins a match. */
function routes() {
  apiFake.on('GET /api/v1/me/question-policy', apiFake.ok({ body: '질의 방침', updated_at: null }))
  apiFake.on('GET /api/v1/me/policy-sections', apiFake.ok({ sections: SECTIONS, max_chars: 4000 }))
  apiFake.on(`PUT ${SECTION_PATH}/:section`, savedSection)
  apiFake.on(`POST ${ASSIST}`, apiFake.ok({ request_id: 'r' }))
  apiFake.on(`GET ${ASSIST}/:id`, apiFake.ok({ status: 'completed', reply: { message: '이해했습니다', choices: [], policy: '- 표 위주로 짧게' } }))
  apiFake.on(`GET ${ASSIST}/providers`, apiFake.ok({ providers: PROVIDERS }))
}

const sectionPuts = () => apiFake.requests.filter((request) => request.method === 'PUT' && request.path.startsWith(`${SECTION_PATH}/`))
const questionPolicyPuts = () => apiFake.requests.filter((request) => request.method === 'PUT' && request.path === '/api/v1/me/question-policy')
const starts = () => apiFake.requests.filter((request) => request.method === 'POST' && request.path === ASSIST)

async function mountPanel(section: PolicySectionKey) {
  const { wrapper } = await mountApp(Panel, { props: { section }, stubs })
  await settle()
  return wrapper
}

describe('policy sections of the Policy tab', () => {
  it('lists Questions, Report and Test on the Policy tab and opens each section in its own box', async () => {
    routes()
    const { wrapper: w } = await mountApp(AiPolicyPanel, { stubs })
    await settle()
    const items = w.findAll('.policy-nav-item')
    // The former Q&A policy is the policy layer's QA section.
    expect(items.map(b => b.text())).toEqual(['QA (질의)', '레포트', '테스트'])
    expect(w.get('[data-test="question-policy"]').attributes('data-policy-section')).toBe('qa')
    expect(w.get('.qp-title').text()).toBe('QA 방침 (질의)')
    await items[1].trigger('click')
    await settle()
    expect(w.get('[data-test="question-policy"]').attributes('data-policy-section')).toBe('report')
    expect(w.get('.qp-title').text()).toBe('레포트 방침')
    expect(w.get('[data-test="qp-preview"]').text()).toContain('표 위주로')
    w.unmount()
  })

  it('report: reads and saves its text through the section route and keeps the question policy route for Questions', async () => {
    routes()
    const w = await mountPanel('report')
    expect(apiFake.sequence()).not.toContain('GET /api/v1/me/question-policy')
    expect(w.get('.qp-foot code').text()).toBe('[사용자 레포트 방침]')
    await w.get('[data-test="qp-mode-edit"]').trigger('click')
    const box = w.get('#report-policy-body')
    expect(box.attributes('placeholder')).toContain('표 위주로')
    await box.setValue('- 표 위주로\n- 코드는 빼기')
    await w.get('[data-test="qp-save"]').trigger('click')
    await settle()
    expect(sectionPuts().map(request => [request.path, request.body])).toEqual([
      [`${SECTION_PATH}/report`, { body: '- 표 위주로\n- 코드는 빼기' }],
    ])
    expect(questionPolicyPuts()).toHaveLength(0)
    w.unmount()
  })

  it('report: the check switch and the checking AI save at once; the default follows the review AI setting', async () => {
    routes()
    const w = await mountPanel('report')
    const toggle = w.get('[data-test="qp-check-enabled"]')
    const picker = w.get('[data-test="qp-check-ai"]')
    expect((toggle.element as HTMLInputElement).checked).toBe(true)
    expect((picker.element as HTMLSelectElement).value).toBe('light')
    expect(picker.findAll('option').map(o => o.text())).toEqual(['검수 AI 설정 따름 (기본)', 'AI 가벼움', 'AI B'])
    expect(w.get('.qp-check-hint').text()).toContain('레포트를 제출하기 전에')
    await picker.setValue('')
    await settle()
    expect(sectionPuts().at(-1)?.body).toEqual({ provider_id: null })
    await toggle.setValue(false)
    await settle()
    expect(sectionPuts().at(-1)?.body).toEqual({ enabled: false })
    expect((w.get('[data-test="qp-check-ai"]').element as HTMLSelectElement).disabled).toBe(true)
    w.unmount()
  })

  it('a failed settings save puts the switch back and says so', async () => {
    const clock = fakeClock()
    routes()
    apiFake.on(`PUT ${SECTION_PATH}/:section`, networkError())
    const w = await mountPanel('qa')
    await w.get('[data-test="qp-check-enabled"]').setValue(false)
    await settle()
    expect(sectionPuts().map(request => request.body)).toEqual([{ enabled: false }])
    expect((w.get('[data-test="qp-check-enabled"]').element as HTMLInputElement).checked).toBe(true)
    expect(w.find('[role="alert"]').exists()).toBe(true)
    w.unmount()
    await restoreConnection(clock)
  })

  it('test: only the text and a note that nothing checks it yet', async () => {
    routes()
    const w = await mountPanel('test')
    expect(w.get('.qp-title').text()).toBe('테스트 방침')
    expect(w.find('[data-test="qp-check"]').exists()).toBe(false)
    expect(w.get('[data-test="qp-test-note"]').text()).toContain('작업 AI 지시문에 들어갑니다')
    expect(w.get('.qp-foot code').text()).toBe('[사용자 테스트 방침]')
    expect(w.find('#test-policy-body').exists()).toBe(true) // empty: opens in the editor
    w.unmount()
  })

  it('"Decide with AI" drafts the open section: report sends its section, Questions sends none as before', async () => {
    routes()
    for (const [section, body, extra] of [['report', '- 표 위주로', { section: 'report' }], ['qa', '질의 방침', {}]] as const) {
      const w = await mountPanel(section)
      await w.get('[data-test="qp-assist"]').trigger('click')
      await w.get('.policy-dialog select').setValue('chosen')
      await w.findAll('button').find(b => b.text() === '대화 시작')!.trigger('click')
      await settle()
      expect(starts().at(-1)?.body).toEqual({ provider_id: 'chosen', body, messages: [], locale: 'ko', ...extra })
      w.unmount()
    }
  })

  it('a section that cannot be read does not open as an empty box that could overwrite it', async () => {
    routes()
    apiFake.on(`GET ${SECTION_PATH}`, serverError('offline'))
    const w = await mountPanel('report')
    expect(w.find('[data-test="qp-mode-edit"]').exists()).toBe(true)
    await w.get('[data-test="qp-mode-edit"]').trigger('click')
    await settle()
    expect(w.find('[data-test="qp-save"]').attributes('disabled')).toBeDefined()
    expect(w.find('[role="alert"]').exists()).toBe(true)
    w.unmount()
  })
})
