import { describe, expect, it } from 'vitest'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { runBodyState } from '@/features/conversation/runAssessment'
import { mountApp } from '@testkit/mount/mountApp'
import type { ConversationTurn } from '@/features/conversation/types'

// The chat commit result arrives as a FlowGate turn (speaker `system`): shown as Markdown under a FlowGate label, never
// as the AI's reply. The AI speaker's name shows in full, and only the AI turn carries the name badge.
const COMMIT = '채팅 작업을 커밋했습니다: `abc1234` fix(chat): x (파일 1개)\n\n- `a.py`'
const LONG_NAMES = ['Claude Sonnet 5.5(AG,A2)', 'Codex GPT 6.1 Sol(AG)']

const system = (body = COMMIT): ConversationTurn => ({
  seq: 5, speaker: 'system', body, createdAt: '2026-11-12T07:00:00Z', displayName: 'FlowGate', sourceRunId: 'aiv2_1',
})
const aiTurn = (displayName: string): ConversationTurn => ({
  seq: 3, speaker: 'ai', body: 'ok', createdAt: '2026-11-16T05:00:00Z', displayName,
})

async function mountMessage(turn: ConversationTurn, extra: Record<string, unknown> = {}) {
  return (await mountApp(TimelineMessage, { props: { turn, pending: false, failed: false, ...extra } })).wrapper
}

describe('FlowGate turn', () => {
  it('is labelled FlowGate, rendered as Markdown and carries no model badge', async () => {
    const wrapper = await mountMessage(system())
    const root = wrapper.get('[data-test="tl-message"]')
    expect(root.attributes('data-speaker')).toBe('system')
    expect(root.classes()).toContain('tl-msg--system')
    expect(wrapper.get('.tl-speaker').text()).toContain('FlowGate')
    expect(wrapper.find('[data-test="tl-provider"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="tl-md"]').findAll('code').map((c) => c.text())).toEqual(['abc1234', 'a.py'])
  })

  it('keeps the AI label and model badge on an AI message', async () => {
    const wrapper = await mountMessage({ ...system('done'), speaker: 'ai', displayName: 'Claude Opus 5.5' })
    expect(wrapper.get('[data-test="tl-message"]').attributes('data-speaker')).toBe('ai')
    expect(wrapper.get('[data-test="tl-provider"]').text()).toBe('Claude Opus 5.5')
  })

  it('never counts as the run reply', () => {
    expect(runBodyState([system()], 'aiv2_1', 'complete')).toBe('absent')
  })
})

describe('AI speaker name badge', () => {
  it.each(LONG_NAMES)('renders the whole name %s as text, with the same value as its title', async (name) => {
    const badge = (await mountMessage(aiTurn(name))).get('[data-test="tl-provider"]')
    expect(badge.text()).toBe(name)
    expect(badge.attributes('title')).toBe(name)
  })

  it('keeps the checkpoint menu in the meta line next to the name', async () => {
    const wrapper = await mountMessage(aiTurn(LONG_NAMES[0]), { canCheckpoint: true })
    const menu = wrapper.get('.tl-meta .tlm')
    expect(menu.classes()).toContain('tl-more')
    expect(menu.find('[data-test="tl-more"]').exists()).toBe(true)
  })

  it('puts the name slot in the meta line so the bubble can widen to the whole name', async () => {
    const wrapper = await mountMessage(aiTurn(LONG_NAMES[0]))
    const slot = wrapper.get('.tl-meta > .tl-provider-slot')
    expect(slot.find('[data-test="tl-provider"]').exists()).toBe(true)
  })

  it('still shows no badge for the user and FlowGate turns', async () => {
    const user = await mountMessage({ ...aiTurn('x'), speaker: 'user', displayName: null })
    const flowgate = await mountMessage({ ...aiTurn('FlowGate'), speaker: 'system' })
    expect(user.find('[data-test="tl-provider"]').exists()).toBe(false)
    expect(flowgate.find('[data-test="tl-provider"]').exists()).toBe(false)
  })
})
