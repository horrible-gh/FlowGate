import { describe, expect, it } from 'vitest'
import { mergeChatRefresh, RUN_POLL_MS } from '@/features/conversation/conversationSession'
import type { ConversationActivity, TurnsPage } from '@/features/conversation/types'
import { conversationRequestError, conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openRecoveryChat, runChange, RUNNING } from '@testkit/seed/features/conversation/recoveryScenario'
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

describe('messages sent from two windows at once', () => {
  type Opened = Awaited<ReturnType<typeof openRecoveryChat>>

  /** Sends "mine" while another window's message takes the seq just before it: the server stores both, the POST answers mine only. */
  async function sendJustAfterAnother({ session, data, once }: Opened, chatId = RECOVERY_CHAT_A): Promise<void> {
    once('postTurn', async () => {
      const seq = data.turns[chatId].length + 1
      const mine = conversationTurn(seq + 1, 'user', 'mine')
      data.turns[chatId].push(conversationTurn(seq, 'user', 'theirs'), mine)
      return { turn: { ...mine }, headSeq: seq + 1 }
    })
    expect(await session.send('mine')).toBe(true)
    await settle()
  }

  const lastCursor = (calls: Opened['calls']) => (recoveryCallsOf(calls, 'fetchTurns').at(-1)!.args[1] as { afterSeq?: number }).afterSeq

  it('shows the other message above mine on the next signal, once, and then reads on from mine', async () => {
    fakeClock()
    const opened = await openRecoveryChat()
    const { session, calls } = opened
    await sendJustAfterAnother(opened)
    expect(bodies(session)).toEqual(['start', 'mine'])

    await session.recover({ turns: true })
    expect(lastCursor(calls)).toBe(1)
    expect(bodies(session)).toEqual(['start', 'theirs', 'mine'])

    await session.recover({ turns: true })
    expect(lastCursor(calls)).toBe(3)
    expect(bodies(session)).toEqual(['start', 'theirs', 'mine'])
  })

  it('shows the other message with the next poll while the AI answers', async () => {
    const clock = fakeClock()
    const opened = await openRecoveryChat({ activeRun: 'r1' }, {}, RUNNING)
    expect(opened.session.state.runId).toBe('r1')
    await sendJustAfterAnother(opened)
    expect(bodies(opened.session)).toEqual(['start', 'mine'])

    await clock.advance(RUN_POLL_MS)
    await settle()
    expect(bodies(opened.session)).toEqual(['start', 'theirs', 'mine'])
  })

  it('shows the other message when the two were the first of the chat and the chat is selected again', async () => {
    fakeClock()
    const opened = await openRecoveryChat({ turns: { [RECOVERY_CHAT_A]: [], [RECOVERY_CHAT_B]: [] } })
    await sendJustAfterAnother(opened)
    expect(bodies(opened.session)).toEqual(['mine'])

    await opened.session.selectChat(RECOVERY_CHAT_A)
    expect(bodies(opened.session)).toEqual(['theirs', 'mine'])
  })

  it('starts the read position over in the chat opened next', async () => {
    fakeClock()
    const longer = [1, 2, 3, 4, 5].map((seq) => conversationTurn(seq, 'user', `a${seq}`))
    const opened = await openRecoveryChat({ turns: { [RECOVERY_CHAT_A]: longer, [RECOVERY_CHAT_B]: [conversationTurn(1, 'user', 'other chat')] } })
    await opened.session.selectChat(RECOVERY_CHAT_B)
    await settle()
    await sendJustAfterAnother(opened, RECOVERY_CHAT_B)

    await opened.session.recover({ turns: true })
    expect(lastCursor(opened.calls)).toBe(1)
    expect(bodies(opened.session)).toEqual(['other chat', 'theirs', 'mine'])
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
