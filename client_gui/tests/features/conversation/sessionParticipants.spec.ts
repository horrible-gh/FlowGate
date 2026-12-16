import { describe, expect, it, onTestFinished } from 'vitest'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationParticipant, ConversationTurn, TurnsPage } from '@/features/conversation/types'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { RECOVERY_CHAT_A, RECOVERY_CHAT_B, RECOVERY_SCOPE, bodies, recoveryCallsOf, openSession } from '@testkit/seed/features/conversation/recoverySession'
import { settle } from '@testkit/time/settle'

const initial: ConversationParticipant = { key: 'ai:real', kind: 'ai', displayName: 'Actual model', lastReadSeq: 1 }

describe('current participant metadata of the open chat', () => {
  it('refreshes additions, removals and an authoritative empty list without changing messages', async () => {
    const { session, data, calls } = await openSession({
      chats: [{ id: RECOVERY_CHAT_A, title: 'A', updatedAt: null }],
      turns: { [RECOVERY_CHAT_A]: [conversationTurn(1, 'user', 'hello')] },
      participants: [initial],
    })
    expect(session.state.participants).toEqual([initial])

    data.participants = [initial, { key: 'u:new', kind: 'user', displayName: 'New person', lastReadSeq: 2 }]
    await session.selectChat(RECOVERY_CHAT_A)
    expect(recoveryCallsOf(calls, 'fetchTurns').at(-1)?.args).toEqual([RECOVERY_CHAT_A, expect.objectContaining({ includeHead: true })])
    expect(session.state.participants).toHaveLength(2)

    data.participants = []
    await session.selectChat(RECOVERY_CHAT_A)
    expect(session.state.participants).toEqual([])
    expect(bodies(session)).toEqual(['hello'])
  })

  it('does not erase metadata on older pages and replaces it on chat changes and remount', async () => {
    const all: ConversationTurn[] = Array.from({ length: 30 }, (_, i) => conversationTurn(i + 1, i % 2 === 0 ? 'user' : 'ai', `message ${i + 1}`))
    // Like the server: a chat opens on its newest turns, and only a head read carries the participants of that chat.
    const pageOf = async (chatId: string, query: { afterSeq?: number; beforeSeq?: number; limit: number; includeHead?: boolean }): Promise<TurnsPage> => {
      const turns = chatId === RECOVERY_CHAT_A ? all : []
      const list = query.beforeSeq != null ? turns.filter((t) => t.seq < query.beforeSeq!).slice(-query.limit) : turns.slice(-5)
      return {
        turns: list,
        participants: query.includeHead && chatId === RECOVERY_CHAT_A ? [initial] : [],
        myReadSeq: null,
        headSeq: turns.length,
        nextAfterSeq: null,
        prevBeforeSeq: list.length > 0 && list[0].seq > 1 ? list[0].seq : null,
      }
    }
    const { session, source, calls } = await openSession(
      { chats: [{ id: RECOVERY_CHAT_A, title: 'A', updatedAt: null }, { id: RECOVERY_CHAT_B, title: 'B', updatedAt: null }] },
      { overrides: { fetchTurns: pageOf } },
    )
    expect(session.state.activeChatId).toBe(RECOVERY_CHAT_A)
    expect(session.state.participants).toEqual([initial])

    const oldestBefore = session.state.turns[0].seq
    expect(oldestBefore).toBeGreaterThan(1)
    const readsBefore = recoveryCallsOf(calls, 'fetchTurns').length
    await session.loadOlder()
    expect(recoveryCallsOf(calls, 'fetchTurns')).toHaveLength(readsBefore + 1)
    expect(recoveryCallsOf(calls, 'fetchTurns').at(-1)?.args[1]).toMatchObject({ beforeSeq: oldestBefore })
    expect(session.state.turns[0].seq).toBeLessThan(oldestBefore)
    expect(session.state.participants).toEqual([initial])

    await session.selectChat(RECOVERY_CHAT_B)
    expect(session.state.participants).toEqual([])
    await session.selectChat(RECOVERY_CHAT_A)
    expect(session.state.participants).toEqual([initial])

    const reloaded = createConversationSession({ source })
    onTestFinished(() => reloaded.dispose())
    await reloaded.setScope(RECOVERY_SCOPE)
    await settle()
    expect(reloaded.state.participants).toEqual([initial])
  })
})
