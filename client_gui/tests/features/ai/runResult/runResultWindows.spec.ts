import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { toFlowCommandResult } from '@/features/project/commandResultApi'
import RunResultWindow from '@/features/ai/runResult/RunResultWindow.vue'
import RunResultDetailWindow from '@/features/ai/runResult/RunResultDetailWindow.vue'

function raw(over: Record<string, unknown> = {}) {
  return {
    run_id: 'run_1', flow_id: 'f', command_seq: 5, latest: true, scope: 'full', started_at: '2026-11-01T00:00:00.000+00:00',
    ended_at: '2026-11-01T00:00:01.000+00:00', ended: true, state: 'completed', idle_reason: 'completed', next_state: 'completed',
    counts: { done: 3, failed: 0, waiting: 0 },
    nodes: [1, 2, 3].map((i) => ({ node_key: `gn_${i}`, title: `작업 ${i}`, doc_type: 'T', status: 'done', outcome: 'done', stage: null, reason: null, detail: null })),
    failure: null, failures: [], roles: { instruction: [{ kind: 'person' }], execution: [{ kind: 'ai', ai_id: 'aip_x', ai_name: 'Claude' }], review: [] },
    message_count: 1,
    messages: [{ kind: 'event', event: 'node_state', code: 'review_approved', node_key: 'gn_1', title: '작업 1', from: 'open', to: 'done', at: '2026-11-01T00:00:00.500+00:00', error: false }],
    ...over,
  }
}

const invocation = (i: number, body: string, extra: Record<string, unknown> = {}) => ({
  kind: 'invocation', inv_id: `air_${i}#1`, role: 'execution', purpose: 'result_write', node_key: 'gn_1', title: '작업 1',
  requested: { ai_id: 'aip_x', model: 'claude-opus-5-5' }, confirmed: { ai_id: 'aip_x', ai_name: 'Claude', state: 'confirmed', models: ['claude-sonnet-5-5'] },
  at: '2026-11-01T00:00:00.700+00:00', result: 'succeeded', body, error_text: null, error: false, ...extra,
})

describe('the first window', () => {
  it.each([
    ['completed', 'full'], ['failed', 'step'], ['stopped', 'full'],
  ])('shows the origin name and ID for a %s command in %s scope', async (state, scope) => {
    await mountApp(RunResultWindow, { props: {
      result: toFlowCommandResult(raw({ state, scope, flow_id: 'flow-a' })), open: true, flowName: 'Same name',
    } })
    const metric = document.querySelector('[data-test="run-result-flow"]')!
    expect(metric.querySelector('.run-result-label')!.textContent).toBe('발생 플로우')
    const name = metric.querySelector('[data-test="run-result-flow-name"]')!
    const id = metric.querySelector('[data-test="run-result-flow-id"]')!
    expect(name.textContent).toBe('Same name')
    expect(name.getAttribute('title')).toBe('Same name')
    expect(id.textContent).toBe('flow-a')
    expect(id.getAttribute('title')).toBe('flow-a')
    expect(metric.getAttribute('title')).toBe('Same name (flow-a)')
  })

  it('distinguishes same-name sequential results and falls back only to the origin ID', async () => {
    const { wrapper } = await mountApp(RunResultWindow, { props: {
      result: toFlowCommandResult(raw({ flow_id: 'flow-a' })), open: true, flowName: 'Same name',
    } })
    const name = () => document.querySelector('[data-test="run-result-flow-name"]')!.textContent
    const id = () => document.querySelector('[data-test="run-result-flow-id"]')
    expect(name()).toBe('Same name')
    expect(id()!.textContent).toBe('flow-a')
    await wrapper.setProps({ result: toFlowCommandResult(raw({ flow_id: 'flow-b', run_id: 'run_2' })) })
    expect(name()).toBe('Same name')
    expect(id()!.textContent).toBe('flow-b')
    await wrapper.setProps({ flowName: null })
    expect(name()).toBe('flow-b')
    expect(id()).toBeNull()
    await wrapper.setProps({ flowName: 'flow-b' })
    expect(name()).toBe('flow-b')
    expect(id()).toBeNull()
    await wrapper.setProps({ result: toFlowCommandResult(raw({ flow_id: null })), flowName: 'Unverified name' })
    expect(name()).toBe('확인 불가')
    expect(id()).toBeNull()
  })

  it('shows the state, scope, cards, counts and next state with no fixed sentence, and a details button', async () => {
    const { wrapper } = await mountApp(RunResultWindow, { props: { result: toFlowCommandResult(raw()), open: true } })
    const win = document.querySelector('[data-test="run-result"]')!
    expect(win.getAttribute('data-state')).toBe('completed')
    expect(document.querySelector('[data-test="run-result-scope"]')!.textContent).toBe('전체 실행')
    expect(document.querySelector('[data-test="run-result-counts"]')!.textContent).toBe('3 / 0')
    expect(document.querySelector('[data-test="run-result-next"]')!.textContent).toBe('완료')
    expect(document.querySelectorAll('[data-test="run-result-steps"] li')).toHaveLength(3)
    expect(win.textContent).not.toContain('작업 1건 완료')
    expect(document.querySelector('[data-test="run-result-failure"]')).toBeNull()
    ;(document.querySelector('[data-test="run-result-detail"]') as HTMLButtonElement).click()
    expect(wrapper.emitted('detail')).toHaveLength(1)
  })

  it('a command stopped on a card waiting for a person names its next state in each language, never the code', async () => {
    const stopped = toFlowCommandResult(raw({ state: 'completed', next_state: 'needs_intervention', idle_reason: 'needs_intervention' }))
    await mountApp(RunResultWindow, { props: { result: stopped, open: true } })
    const next = () => document.querySelector('[data-test="run-result-next"]')!.textContent
    expect(next()).toBe('개입 필요')
    i18n.global.locale.value = 'en'
    await settle()
    expect(next()).toBe('Needs intervention')
    i18n.global.locale.value = 'ja'
    await settle()
    expect(next()).toBe('介入が必要')
    expect(document.querySelector('[data-test="run-result"]')!.textContent).not.toContain('needs_intervention')
  })

  it('names a discarded card in each language', async () => {
    const discarded = raw({ counts: { done: 0, failed: 0, waiting: 0 },
      nodes: [{ node_key: 'gn_1', title: 'Card 1', outcome: 'discarded', reason: null, detail: null }] })
    await mountApp(RunResultWindow, { props: { result: toFlowCommandResult(discarded), open: true } })
    const step = () => document.querySelector('[data-test="run-result-steps"] li')!.textContent!.trim()
    const seen: string[] = []
    for (const locale of ['ko', 'en', 'ja'] as const) {
      i18n.global.locale.value = locale
      await settle()
      seen.push(step())
    }
    expect(seen).toEqual(['Card 1 · 폐기', 'Card 1 · Discarded', 'Card 1 · 破棄'])
  })

  it('a failed command tells its one-line reason', async () => {
    const failed = raw({
      state: 'failed', counts: { done: 0, failed: 1, waiting: 1 }, next_state: 'waiting_approval',
      nodes: [{ node_key: 'gn_1', title: '작업 1', outcome: 'failed', reason: 'ai_unavailable', detail: 'inactive' },
        { node_key: 'gn_2', title: '작업 2', outcome: 'waiting', reason: 'manual_write_wait' }],
      failure: { node_key: 'gn_1', title: '작업 1', code: 'ai_unavailable', detail: 'inactive' },
    })
    await mountApp(RunResultWindow, { props: { result: toFlowCommandResult(failed), open: true } })
    expect(document.querySelector('[data-test="run-result"]')!.getAttribute('data-state')).toBe('failed')
    // an unusable card AI's failure line is its sentence only (no bracketed code)
    expect(document.querySelector('[data-test="run-result-failure"]')!.textContent).toContain('작업 1: AI를 사용할 수 없습니다')
    expect(document.querySelector('[data-test="run-result-failure"]')!.textContent).not.toContain('(inactive)')
    expect(document.querySelector('[data-test="run-result-steps"]')!.textContent).toContain('작업 2 · 대기 (수동 작성 대기)')
  })
})

describe('the second window', () => {
  it('renders many long Markdown messages with models apart, the full error, and copies them all', async () => {
    const long = '## 결과\n\n' + Array.from({ length: 3000 }, (_, i) => `- ${i}`).join('\n') + '\n\n```js\nconsole.log(1)\n```\n<script>alert(1)</script>'
    const messages = [invocation(0, long), ...Array.from({ length: 24 }, (_, i) => invocation(i + 1, `### 검수 ${i}\n\n본문`)),
      invocation(99, '', { result: 'call_failed', error: true, error_text: 'result: call_failed (exit_nonzero)\nstderr_tail:\nboom' })]
    await mountApp(RunResultDetailWindow, { props: { result: toFlowCommandResult(raw({ messages })), open: true } })
    expect(document.querySelector('[data-test="run-result-message-count"]')!.textContent).toBe('메시지 26개')
    const cards = document.querySelectorAll('[data-test="run-result-message"]')
    expect(cards).toHaveLength(26)
    const first = cards[0]
    expect(first.querySelectorAll('li')).toHaveLength(3000)                // nothing cut
    expect(first.querySelector('h2')!.textContent).toBe('결과')
    expect(first.querySelector('pre code')!.textContent).toContain('console.log(1)')
    expect(first.querySelector('script')).toBeNull()                       // raw HTML shown as text
    expect(first.textContent).toContain('<script>alert(1)</script>')
    expect(first.querySelector('[data-test="run-result-model"]')!.textContent).toContain('claude-opus-5-5 → 확인 claude-sonnet-5-5')
    expect(cards[25].querySelector('[data-test="run-result-error"]')!.textContent).toContain('boom')
    expect(document.querySelector('[data-test="run-result-ai-execution"]')!.textContent).toBe('Claude')
    expect(document.querySelector('[data-test="run-result-ai-instruction"]')!.textContent).toBe('사용하지 않음')
    expect(document.querySelector('[data-test="run-result-ai-review"]')!.textContent).toBe('없음')
    const clipboard = clipboardFake()
    ;(document.querySelector('[data-test="run-result-copy"]') as HTMLButtonElement).click()
    await settle()
    const copied = clipboard.writes[0]
    expect(copied).toContain(long)
    expect(copied).toContain('boom')
    expect(copied.split('\n-----\n')).toHaveLength(27)                     // the head line and 26 messages
  })

  it('a launch whose own output was not kept says so, and the run final output is labelled, in the window and the copy', async () => {
    const messages = [
      invocation(1, '', {
        inv_id: 'air_old#1', result: 'call_failed', error: true, body_source: 'not_preserved',
        error_text: 'result: call_failed (exit_nonzero)\nlaunch_output: not_preserved',
      }),
      invocation(2, 'OLD FINAL', { inv_id: 'air_old#2', body_source: 'run' }),
      invocation(3, 'own body', { inv_id: 'air_new#1', body_source: 'launch' }),
    ]
    await mountApp(RunResultDetailWindow, { props: { result: toFlowCommandResult(raw({ messages })), open: true } })
    const cards = document.querySelectorAll('[data-test="run-result-message"]')
    expect(cards[0].querySelector('[data-test="run-result-body-note"]')!.textContent).toContain('보존되지 않았습니다')
    expect(cards[0].querySelector('.run-detail-body')).toBeNull()
    expect(cards[1].querySelector('[data-test="run-result-body-note"]')!.getAttribute('data-source')).toBe('run')
    expect(cards[2].querySelector('[data-test="run-result-body-note"]')).toBeNull()
    const clipboard = clipboardFake()
    ;(document.querySelector('[data-test="run-result-copy"]') as HTMLButtonElement).click()
    await settle()
    const copied = clipboard.writes[0]
    expect(copied).toContain('보존되지 않았습니다')
    expect(copied).toContain('AI 실행의 최종 출력')
  })
})
