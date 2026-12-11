import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import Panel from '@/features/ai/policy/QuestionPolicyPanel.vue'
import { apiFake, type ReplyInput, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError, notFound } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { settle } from '@testkit/time/settle'

// The ModelessShell window is replaced by a plain box that shows its content while open and closes on its × button.
const ModelessShellStub = defineComponent({
  props: { open: Boolean },
  emits: ['close'],
  setup(props, { slots, emit }) {
    return () => (props.open
      ? h('div', [h('button', { 'data-test': 'close', onClick: () => emit('close') }, '×'), slots.default?.()])
      : null)
  },
})
const stubs = { ModelessShell: ModelessShellStub }
const ASSIST_AI = '.policy-dialog select'
const POLICY = '기존 방침'
const PROVIDERS = [{ id: 'expensive', name: 'AI A' }, { id: 'chosen', name: 'AI B' }]
const UNDERSTOOD = { status: 'completed', reply: { message: '이해했습니다', choices: [], policy: 'UI만 질문' } }
const ASSIST = '/api/v1/me/question-policy/assistant'

interface Routes {
  policy?: ReplyInput[]
  save?: ReplyInput
  starts?: ReplyInput[]
  results?: ReplyInput[]
}

/** Registers the answers of the panel's routes. The `:id` result route goes first: a later route wins a match. */
function routes({ policy = [apiFake.ok({ body: POLICY, updated_at: null })], save, starts = [apiFake.ok({ request_id: 'r' })],
  results = [apiFake.ok(UNDERSTOOD)] }: Routes = {}) {
  apiFake.on('GET /api/v1/me/question-policy', ...policy)
  apiFake.on('PUT /api/v1/me/question-policy', save ?? ((request: RecordedRequest) => apiFake.ok({ body: (request.body as { body: string }).body })))
  apiFake.on('GET /api/v1/me/policy-sections', notFound('no sections'))
  apiFake.on(`POST ${ASSIST}`, ...starts)
  apiFake.on(`GET ${ASSIST}/:id`, ...results)
  apiFake.on(`GET ${ASSIST}/providers`, apiFake.ok({ providers: PROVIDERS }))
}

const startsSent = () => apiFake.requests.filter((request) => request.method === 'POST' && request.path === ASSIST)
const resultsAsked = () => apiFake.requests.filter((request) => request.method === 'GET'
  && request.path.startsWith(`${ASSIST}/`) && request.path !== `${ASSIST}/providers`)
const policySaves = () => apiFake.requests.filter((request) => request.method === 'PUT' && request.path === '/api/v1/me/question-policy')

async function mountPanel() {
  const { wrapper } = await mountApp(Panel, { stubs })
  await settle()
  return wrapper
}
type Wrapper = Awaited<ReturnType<typeof mountPanel>>

async function startAndWait(w: Wrapper) {
  await w.find('[data-test="qp-assist"]').trigger('click')
  await w.find(ASSIST_AI).setValue('chosen')
  await w.findAll('button').find(b => b.text() === '대화 시작')!.trigger('click')
  await settle()
}
const retryButton = (w: Wrapper) => w.findAll('.qp-error button').find(b => b.text() === '다시 시도')

describe('question policy panel (QA section, AI assistant)', () => {
  it('requires an explicit AI, resumes after close, confirms into unsaved text then saves', async () => {
    routes()
    const w = await mountPanel()
    await w.find('[data-test="qp-assist"]').trigger('click')
    expect((w.find(ASSIST_AI).element as HTMLSelectElement).value).toBe('')
    await settle()
    expect(startsSent()).toHaveLength(0)
    await w.find(ASSIST_AI).setValue('chosen')
    await w.findAll('button').find(b => b.text() === '대화 시작')!.trigger('click')
    await settle()
    expect(startsSent()).toHaveLength(1)
    expect(startsSent()[0].body).toEqual({ provider_id: 'chosen', body: POLICY, messages: [], locale: 'ko' })
    await w.find('[data-test="close"]').trigger('click')
    await w.find('[data-test="qp-assist"]').trigger('click')
    await settle()
    expect(w.text()).toContain('이해했습니다')
    expect(startsSent()).toHaveLength(1)
    await w.findAll('button').find(b => b.text() === '맞음')!.trigger('click')
    await settle()
    expect((w.find('#question-policy-body').element as HTMLTextAreaElement).value).toBe('UI만 질문')
    expect(w.text()).toContain('아직 저장 안 됨')
    await settle()
    expect(policySaves()).toHaveLength(0)
    await w.find('[data-test="qp-save"]').trigger('click')
    await settle()
    expect(policySaves().map((request) => request.body)).toEqual([{ body: 'UI만 질문' }])
    expect(w.find(ASSIST_AI).exists()).toBe(false)
    w.unmount()
  })

  it('shows chat bubbles and choices as buttons, sends prior choices back, and says why a failure happened', async () => {
    routes({
      results: [
        apiFake.ok({ status: 'completed', reply: { message: '어디까지 맡길까요?', choices: [{ label: '구현은 알아서', recommended: true }, { label: '전부 질문', recommended: false }], policy: null } }),
        apiFake.ok({ status: 'failed', error_code: 'timeout' }),
      ],
    })
    const w = await mountPanel()
    await startAndWait(w)
    const bubbles = w.findAll('[data-test="tl-message"]')
    expect(bubbles).toHaveLength(1)
    expect(bubbles[0].attributes('data-speaker')).toBe('ai')
    expect(bubbles[0].text()).toContain('어디까지 맡길까요?')
    expect(bubbles[0].text()).not.toContain('전부 질문')
    expect(bubbles[0].find('[data-test="tl-provider"]').text()).toBe('AI B')
    const choices = w.findAll('.qp-choice')
    expect(choices.map(c => c.classes('is-recommended'))).toEqual([true, false])
    expect(choices[0].find('.qp-badge').text()).toBe('추천')
    await choices[1].trigger('click')
    await settle()
    expect(startsSent().at(-1)?.body).toEqual({
      provider_id: 'chosen',
      body: POLICY,
      messages: [
        { role: 'assistant', content: '어디까지 맡길까요?\n(choices: 구현은 알아서 / 전부 질문)' },
        { role: 'user', content: '전부 질문' },
      ],
      locale: 'ko',
    })
    expect(w.findAll('[data-test="tl-message"]').map(b => b.attributes('data-speaker'))).toEqual(['ai', 'user'])
    expect(w.find('.qp-choices').exists()).toBe(false)
    expect(w.find('[role="alert"]').text()).toContain('AI 답이 너무 오래 걸려')
    w.unmount()
  })

  it('retries a result call that does not get through quietly, with no retry button', async () => {
    const clock = fakeClock()
    routes({ results: [networkError(), httpError(502), apiFake.ok({ status: 'running' }), apiFake.ok(UNDERSTOOD)] })
    const w = await mountPanel()
    await startAndWait(w)
    // Longer than every quiet gap between the attempts.
    await clock.advance(5_000)
    await settle()
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(w.text()).toContain('이해했습니다')
    expect(startsSent()).toHaveLength(1)
    expect(resultsAsked()).toHaveLength(4)
    w.unmount()
  })

  it('sends a request lost on a server restart again with the same conversation', async () => {
    routes({
      starts: [apiFake.ok({ request_id: 'lost' }), apiFake.ok({ request_id: 'again' })],
      results: [httpError(404, { detail: { code: 'policy_assistant_request_not_found' } }), apiFake.ok(UNDERSTOOD)],
    })
    const w = await mountPanel()
    await startAndWait(w)
    expect(startsSent()).toHaveLength(2)
    expect(startsSent()[1].body).toEqual({ provider_id: 'chosen', body: POLICY, messages: [], locale: 'ko' })
    expect(resultsAsked().at(-1)?.path).toBe(`${ASSIST}/again`)
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(w.text()).toContain('이해했습니다')
    w.unmount()
  })

  it('says why an AI that does not answer failed, with no retry button; other failures keep it', async () => {
    routes({
      results: [
        apiFake.ok({ status: 'failed', error_code: 'remote_agent_offline' }),
        apiFake.ok({ status: 'failed', error_code: 'reply_invalid' }),
      ],
    })
    const w = await mountPanel()
    await startAndWait(w)
    expect(w.find('[role="alert"]').text()).toContain('이 AI는 지금 응답하지 않습니다')
    expect(retryButton(w)).toBeUndefined()
    w.unmount()
    const v = await mountPanel()
    await startAndWait(v)
    expect(v.find('[role="alert"]').text()).toContain('AI 답을 읽지 못했습니다')
    expect(retryButton(v)).toBeDefined()
    v.unmount()
  })

  it('does not discard the draft or close when save fails', async () => {
    const clock = fakeClock()
    routes({ save: networkError() })
    const w = await mountPanel()
    await w.find('[data-test="qp-mode-edit"]').trigger('click')
    await w.find('#question-policy-body').setValue('수정')
    await w.find('[data-test="qp-assist"]').trigger('click')
    await w.find('[data-test="qp-save"]').trigger('click')
    await settle()
    expect((w.find('#question-policy-body').element as HTMLTextAreaElement).value).toBe('수정')
    expect(w.find(ASSIST_AI).exists()).toBe(true)
    expect(w.find('[role="alert"]').exists()).toBe(true)
    w.unmount()
    await restoreConnection(clock)
  })

  it('opens a saved policy as its preview with the state and length on top, an empty one opens in the editor', async () => {
    routes({ policy: [apiFake.ok({ body: '## 묻는 것\n- UI만', updated_at: null }), apiFake.ok({ body: '', updated_at: null })] })
    const w = await mountPanel()
    const head = w.get('.qp-head')
    expect(head.find('[data-test="qp-status"]').text()).toBe('✓ 저장됨 · 13 / 4000')
    // [저장] shows beside the state only while editing.
    expect(head.find('[data-test="qp-save"]').exists()).toBe(false)
    expect(head.find('[data-test="qp-assist"]').exists()).toBe(true)
    expect(w.find('#question-policy-body').exists()).toBe(false)
    expect(w.get('[data-test="qp-preview"] h2').text()).toBe('묻는 것')
    expect(w.get('[data-test="qp-preview"] li').text()).toBe('UI만')
    await w.get('[data-test="qp-mode-edit"]').trigger('click')
    expect(w.get('.qp-head').find('[data-test="qp-save"]').exists()).toBe(true)
    await w.get('#question-policy-body').setValue('## 묻는 것\n- UI만 묻기')
    expect(w.get('[data-test="qp-status"]').text()).toContain('아직 저장 안 됨')
    await w.get('[data-test="qp-mode-preview"]').trigger('click')
    expect(w.get('[data-test="qp-preview"] li').text()).toBe('UI만 묻기')
    expect(w.find('[data-test="qp-save"]').exists()).toBe(false)
    expect(w.get('.qp-foot code').text()).toBe('[사용자 질의 방침]')
    w.unmount()
    const v = await mountPanel()
    expect(v.find('#question-policy-body').exists()).toBe(true)
    expect(v.get('[data-test="qp-mode-edit"]').attributes('aria-pressed')).toBe('true')
    v.unmount()
  })
})
