import { describe, expect, it } from 'vitest'
import { mergeChatRefresh } from '@/features/conversation/conversationSession'
import type { ConversationActivity, TurnsPage } from '@/features/conversation/types'
import { conversationRequestError, conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openRecoveryChat, runChange } from '@testkit/seed/features/conversation/recoveryScenario'
import { RECOVERY_CHAT_A, RECOVERY_CHAT_B, bodies, recoveryCallsOf, openSession, turnReadsAfter } from '@testkit/seed/features/conversation/recoverySession'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('one recovery at a time', () => {
  it('serves signals raised during a recovery as one more round after it, not as reads side by side', async () => {
    fakeClock()
    const { session, calls, data, once } = await openRecoveryChat()
    const first = deferred<ConversationActivity[]>()
    once('listActivities', () => first.promise)
    const reads = recoveryCallsOf(calls, 'listActivities').length
    const turnReads = turnReadsAfter(calls)

    const running = session.recover({ activities: true })
    await settle()
    void session.recover({ activities: true })
    void session.recover({ turns: true })
    void session.recover({ activities: true })
    await settle()
    expect(recoveryCallsOf(calls, 'listActivities')).toHaveLength(reads + 1)
    expect(turnReadsAfter(calls)).toBe(turnReads)

    data.turns[RECOVERY_CHAT_A].push(conversationTurn(2, 'user', 'from another window'))
    first.resolve([])
    await running
    await settle()
    expect(recoveryCallsOf(calls, 'listActivities')).toHaveLength(reads + 2)
    expect(turnReadsAfter(calls)).toBe(turnReads + 1)
    expect(bodies(session)).toEqual(['start', 'from another window'])
  })

  it('shows a turn heard twice once, because turns merge by seq', async () => {
    fakeClock()
    const { session, data } = await openRecoveryChat()
    data.turns[RECOVERY_CHAT_A].push(conversationTurn(2, 'ai', 'once'))
    await session.recover({ turns: true })
    await session.recover({ turns: true })
    expect(bodies(session)).toEqual(['start', 'once'])
  })

  it('changes nothing in the chat now open when a recovery of a chat left behind finishes late', async () => {
    fakeClock()
    const { session, once } = await openRecoveryChat()
    const late = deferred<ConversationActivity[]>()
    once('listActivities', () => late.promise)
    const running = session.recover({ activities: true })
    await settle()
    await session.selectChat(RECOVERY_CHAT_B)
    await settle()
    late.resolve([runChange('rA', 1)])
    await running
    await settle()
    expect(session.state.activeChatId).toBe(RECOVERY_CHAT_B)
    expect(session.state.activities.some((activity) => activity.id === 'rA')).toBe(false)
    expect(bodies(session)).toEqual(['other chat'])
  })
})

describe('held signals', () => {
  it('holds a signal while a message is being sent, so the message never shows twice', async () => {
    fakeClock()
    const { session, calls, data, once } = await openRecoveryChat()
    const post = deferred<{ turn: ReturnType<typeof conversationTurn>; headSeq: number }>()
    once('postTurn', () => post.promise)
    const sending = session.send('hello')
    await settle()
    const stored = conversationTurn(2, 'user', 'hello')
    data.turns[RECOVERY_CHAT_A].push(stored) // the server stored it; its event arrives before the POST answers
    const turnReads = turnReadsAfter(calls)

    await session.recover({ turns: true })
    await settle()
    expect(turnReadsAfter(calls)).toBe(turnReads)
    expect(bodies(session)).toEqual(['start', 'hello']) // the sending bubble only

    post.resolve({ turn: { ...stored }, headSeq: 2 })
    await sending
    await settle()
    expect(turnReadsAfter(calls)).toBe(turnReads + 1) // the held signal, served after the send
    expect(bodies(session)).toEqual(['start', 'hello'])
    expect(session.state.pending).toHaveLength(0)
  })

  it('serves a signal raised while the chat opens once its turns are on screen', async () => {
    fakeClock()
    const { session, data, once } = await openRecoveryChat()
    const first = deferred<TurnsPage>()
    once('fetchTurns', () => first.promise)
    const opening = session.selectChat(RECOVERY_CHAT_B)
    await settle()
    expect(session.state.turnsStatus).toBe('loading')
    await session.recover({ turns: true })
    data.turns[RECOVERY_CHAT_B].push(conversationTurn(2, 'ai', 'arrived while opening'))
    first.resolve({ turns: [conversationTurn(1, 'user', 'other chat')], headSeq: 1, nextAfterSeq: null, prevBeforeSeq: null, participants: [], myReadSeq: null })
    await opening
    await settle()
    expect(bodies(session)).toEqual(['other chat', 'arrived while opening'])
  })

  it('makes the union of two refresh requests', () => {
    expect(mergeChatRefresh(null, { turns: true })).toEqual({ revised: false, run: false, turns: true, activities: false, history: false })
    expect(mergeChatRefresh({ run: true }, { activities: true })).toEqual({ revised: false, run: true, turns: false, activities: true, history: false })
  })
})

describe('recovery of a chat whose first read failed', () => {
  it('opens the chat again through its retry path, and signals meanwhile become one round after it', async () => {
    fakeClock()
    const { session, source, calls, once } = await openSession(
      { chats: [{ id: RECOVERY_CHAT_A, title: 'A', updatedAt: null }], turns: { [RECOVERY_CHAT_A]: [conversationTurn(1, 'user', 'hello')] } },
      { before: (fake) => fake.once('fetchTurns', async () => { throw conversationRequestError(504, 'Gateway Timeout') }) },
    )
    expect(session.state.turnsStatus).toBe('error')
    const gate = deferred<void>()
    once('fetchTurns', async (chatId: string, query: unknown) => {
      await gate.promise
      return source.fetchTurns(chatId, query as Parameters<typeof source.fetchTurns>[1])
    })
    const reads = recoveryCallsOf(calls, 'fetchTurns').length

    const first = session.recover()
    expect(session.state.turnsStatus).toBe('loading')
    void session.recover({ turns: true })
    void session.recover()
    expect(recoveryCallsOf(calls, 'fetchTurns')).toHaveLength(reads + 1) // the held signals read nothing beside it

    gate.resolve()
    await first
    await settle()
    expect(session.state.turnsStatus).toBe('ready')
    expect(bodies(session)).toEqual(['hello'])
    expect(recoveryCallsOf(calls, 'postTurn')).toHaveLength(0)
  })
})
