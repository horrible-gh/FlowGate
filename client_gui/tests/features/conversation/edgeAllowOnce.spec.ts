// [Allow this time] under an answer the strong edge level blocked, and the line shown when the level could not be read.
import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { FU_CHAT_A, FU_CHAT_B, errorLines, flowTick, followUpRig, openScope } from '@testkit/seed/features/conversation/followUpRig'
import { callsOf, mountPanel } from '@testkit/seed/features/conversation/panelMount'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { mergeTurns } from '@/features/conversation/timeline'
import type { ConversationTurn, EdgeAllow } from '@/features/conversation/types'

const CHAT = 'p.m.0001.0002-CH'
const ME = 'user:me'
const WORK = 'Edit <img src=x onerror=alert(1)> **login** without a design'

const allow = (extra: Partial<EdgeAllow> = {}): EdgeAllow =>
  ({ text: WORK, action: 'source_change', missingSteps: ['design'], participantKey: ME, allowed: false, ...extra })
const blocked = (seq: number, extra: Partial<EdgeAllow> = {}): ConversationTurn =>
  turn(seq, 'ai', 'I will not do it yet.\n<!--fg-edge-allow: hidden words-->', null, { edgeContext: { fallback: false, allow: allow(extra) } })
const question = turn(1, 'user', 'just fix it', null, { participantKey: ME })

const chatData = (answer: ConversationTurn = blocked(2)) => ({
  chats: [{ id: CHAT, title: 'Chat', updatedAt: null }], turns: { [CHAT]: [question, answer] }, myParticipantKey: ME,
  settings: { ...DEFAULT_CHAT_SETTINGS, edgeContextName: 'Edge name' },
})

async function mountBlocked(answer?: ConversationTurn, props: Record<string, unknown> = {}, register = async () => 'allow-1') {
  const panel = await mountPanel(chatData(answer), props, { registerEdgeAllowance: register })
  await settle(4)
  return panel
}

const rig = (register: () => Promise<string> = async () => 'allow-1') =>
  followUpRig({ activeRun: null, turns: { [FU_CHAT_A]: [question, blocked(2)], [FU_CHAT_B]: [] } }, { registerEdgeAllowance: register })
const shownAllow = (r: ReturnType<typeof rig>) => r.session.state.turns.find((t) => t.seq === 2)?.edgeContext?.allow

describe('blocked answer', () => {
  it('shows the work as text with one button, and not the marker', async () => {
    const { find, findAll } = await mountBlocked()
    expect(find('tl-edge-text').text()).toBe(WORK)
    expect(find('tl-edge-allow').find('img').exists()).toBe(false)
    expect(find('tl-edge-allow').find('strong').exists()).toBe(false)
    expect(find('conv-log').text()).not.toContain('hidden words')
    expect(findAll('tl-edge-once').map((b) => b.text())).toEqual(['이번만 허용'])
    expect(find('tl-edge-once').element.tagName).toBe('BUTTON')
    expect(find('tl-edge-done').exists()).toBe(false)
  })

  it('registers and starts once for a double press, then shows the work as allowed', async () => {
    const { find, calls } = await mountBlocked()
    const button = find('tl-edge-once').element as HTMLButtonElement
    button.click()
    button.click()
    await settle(1)
    await settle(6)
    expect(callsOf(calls, 'registerEdgeAllowance')).toEqual([[CHAT, 2]])
    const starts = callsOf(calls, 'startChatRun')
    expect(starts).toHaveLength(1)
    expect([starts[0]![0], starts[0]![1], starts[0]![5]]).toEqual([CHAT, 'opus', 'allow-1'])
    expect(find('tl-edge-done').text()).toBe('✓ 이번만 허용함')
    expect(find('tl-edge-done').attributes('role')).toBe('status')
    expect(find('tl-edge-once').exists()).toBe(false)
  })

  it('can be pressed again after the registration failed', async () => {
    let refuse = true
    const { find, calls } = await mountBlocked(undefined, {}, async () => {
      if (refuse) throw conversationRequestError(500)
      return 'allow-2'
    })
    await find('tl-edge-once').trigger('click')
    await settle(4)
    expect(callsOf(calls, 'startChatRun')).toHaveLength(0)
    expect(find('tl-edge-once').attributes('disabled')).toBeUndefined()
    refuse = false
    await find('tl-edge-once').trigger('click')
    await settle(6)
    expect(callsOf(calls, 'startChatRun').map((args) => args[5])).toEqual(['allow-2'])
  })

  it('still shows the work as allowed when the chat is read again', async () => {
    const { find } = await mountBlocked(blocked(2, { allowed: true }))
    expect(find('tl-edge-text').text()).toBe(WORK)
    expect(find('tl-edge-done').text()).toBe('✓ 이번만 허용함')
    expect(find('tl-edge-once').exists()).toBe(false)
  })

  it('offers no button to another person and a disabled one in a read-only chat', async () => {
    const other = await mountBlocked(blocked(2, { participantKey: 'user:other' }))
    expect(other.find('tl-edge-text').exists()).toBe(true)
    expect(other.find('tl-edge-once').exists()).toBe(false)
    other.wrapper.unmount()
    const readOnly = await mountBlocked(undefined, { readOnly: true })
    expect(readOnly.find('tl-edge-once').attributes('disabled')).toBeDefined()
  })

  it.each([
    ['ko', '요구사항/버그, 조사 없이 작업 카드 실행', '이번만 허용'],
    ['en', 'Run work cards without Requirement/Bug, Investigation', 'Allow this time'],
    ['ja', '要件/バグ, 調査なしで作業カードを実行', '今回だけ許可'],
  ] as const)('names the refused work itself when the AI left no words (%s)', async (locale, text, button) => {
    const answer = blocked(2, { text: null, action: 'card_run', missingSteps: ['requirement', 'investigation'] })
    const { wrapper } = await mountApp(TimelineMessage, { locale, props: { turn: answer, pending: false, failed: false, myParticipantKey: ME } })
    expect(wrapper.find('[data-test="tl-edge-text"]').text()).toBe(text)
    expect(wrapper.find('[data-test="tl-edge-once"]').text()).toBe(button)
  })
})

describe('allow once in the session', () => {
  it('leaves the button when another run is going on, without taking that run as its own', async () => {
    fakeClock()
    const r = rig()
    await openScope(r.session)
    r.failNext('startChatRun', new ConversationRequestError('busy', 409, 'run_in_progress', 'run-other'))
    await r.session.allowEdgeOnce(2)
    await settle(4)
    expect(shownAllow(r)?.allowed).toBe(false)
    expect(r.session.state.edgeAllowing).toBeNull()
    expect(r.session.running.value).toBe(false)
    expect(r.callsOf('fetchRun')).toEqual([])
    expect(errorLines(r.session)).toHaveLength(1)
  })

  it('leaves the button when a card run holds the source, and never calls later by itself', async () => {
    const clock = fakeClock()
    const r = rig()
    await openScope(r.session)
    r.failNext('startChatRun', conversationRequestError(409, 'locked', 'graph_run_locked'))
    await r.session.allowEdgeOnce(2)
    await flowTick(clock)
    await flowTick(clock)
    expect(r.countOf('startChatRun')).toBe(1)
    expect(shownAllow(r)?.allowed).toBe(false)
    expect(errorLines(r.session)).toHaveLength(1)
  })

  it.each(['chat_edge_allowance_in_use', 'chat_edge_allowance_used'])('reads the answer again on %s, with no error line', async (code) => {
    fakeClock()
    const r = rig(() => Promise.reject(conversationRequestError(409, 'taken', code)))
    await openScope(r.session)
    r.data.turns[FU_CHAT_A] = [question, blocked(2, { allowed: true })]
    await r.session.allowEdgeOnce(2)
    await settle(8)
    expect(shownAllow(r)?.allowed).toBe(true)
    expect(r.countOf('startChatRun')).toBe(0)
    expect(errorLines(r.session)).toHaveLength(0)
  })

  it('goes on with the permission when the chat is left during the registration', async () => {
    fakeClock()
    let register: (id: string) => void = () => undefined
    const r = rig(() => new Promise<string>((done) => { register = done }))
    await openScope(r.session)
    const press = r.session.allowEdgeOnce(2)
    await r.session.selectChat(FU_CHAT_B)
    register('allow-9')
    await press
    await settle(6)
    expect(r.callsOf('startChatRun').map((args) => [args[0], args[5]])).toEqual([[FU_CHAT_A, 'allow-9']])
    expect(r.session.state.activeChatId).toBe(FU_CHAT_B)
    expect(r.session.state.edgeAllowing).toBeNull()
  })

  it('takes a changed permission of a message whose version is the same', () => {
    const shown = [question, blocked(2, { allowed: true })]
    expect(mergeTurns(shown, [blocked(2)])[1]!.edgeContext?.allow?.allowed).toBe(false)
    const same = mergeTurns(shown, [blocked(2, { allowed: true })])
    expect(same[1]).toBe(shown[1])
  })
})

describe('level not read', () => {
  const fellBack = (seq: number) => turn(seq, 'ai', 'answer', null, { edgeContext: { fallback: true, allow: null } })

  it('says so above the chat with the server name while the latest AI answer is such an answer', async () => {
    const { wrapper, find } = await mountBlocked(fellBack(2))
    const line = find('conv-edge-fallback')
    expect(line.text()).toBe('Edge name 설정을 읽지 못해 「기본」으로 답했습니다')
    expect(line.attributes('role')).toBe('alert')
    expect(line.element.nextElementSibling).toBe(find('conv-log').element)
    expect(find('tl-edge-allow').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows nothing above the chat for an ordinary or a later ordinary answer', async () => {
    const ordinary = await mountBlocked(turn(2, 'ai', 'answer'))
    expect(ordinary.find('conv-edge-fallback').exists()).toBe(false)
    ordinary.wrapper.unmount()
    const later = await mountPanel({ ...chatData(), turns: { [CHAT]: [question, fellBack(2), turn(3, 'ai', 'answer')] } })
    expect(later.find('conv-edge-fallback').exists()).toBe(false)
  })
})
