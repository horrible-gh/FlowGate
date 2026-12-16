import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ProviderList } from '@/features/conversation/types'
import {
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
  type ConversationCall,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

// The AI chosen when a chat message is sent is the AI of that message's run: a change of the picker while the turn
// is stored, after a failed try, or while a new chat is created does not reach `startChatRun`. An empty or unusable
// choice ends with a notice, never with a default AI.
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0004-CH'
const PROVIDERS: ProviderList = {
  providers: [{ id: 'opus', name: 'Opus' }, { id: 'sonnet', name: 'Sonnet' }],
  defaultProviderId: 'opus',
}

type Once = ReturnType<typeof createConversationSourceFake>['once']

const invokeSettings = () => ({ ...createConversationSourceFake().data.settings, sendAction: 'invoke_ai' as const })

function argsOf(calls: ConversationCall[], method: string): unknown[][] {
  return calls.filter((call) => call.method === method).map((call) => call.args)
}

async function setup(init: Partial<ConversationFakeData> = {}) {
  const providers = { current: PROVIDERS }
  const fake = createConversationSourceFake(
    {
      chats: [
        { id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' },
        { id: B, title: 'Git conflict', updatedAt: '2026-10-05T08:00:00Z' },
      ],
      turns: {
        [A]: [conversationTurn(1, 'user', 'look', '2026-10-06T08:02:00Z'), conversationTurn(2, 'ai', 'done', '2026-10-06T08:03:00Z')],
        [B]: [conversationTurn(1, 'user', 'other chat', '2026-10-05T08:00:00Z')],
      },
      settings: invokeSettings(),
      ...init,
    },
    { listProviders: async () => providers.current },
  )
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  await session.setScope(SCOPE)
  await settle()
  return { ...fake, session, providers }
}

/** Holds the next postTurn until `release()`; the turn is then stored as seq 3. */
function holdNextPost(once: Once): () => void {
  let release!: () => void
  once('postTurn', (_chatId: string, input: { body: string }) =>
    new Promise((resolve) => {
      release = () => resolve({ turn: conversationTurn(3, 'user', input.body, '2026-10-06T10:00:00Z'), headSeq: 3 })
    }))
  return () => release()
}

describe('chat send pins the AI of each message', () => {
  it('runs a message on the selected AI when nothing changes', async () => {
    const { session, calls } = await setup()
    session.selectProvider('opus')
    expect(await session.send('a')).toBe(true)
    await settle()
    expect(argsOf(calls, 'startChatRun')).toHaveLength(1)
    expect(argsOf(calls, 'startChatRun')).toContainEqual([A, 'opus', expect.any(String), expect.any(String), 'read_only'])
  })

  it('a change of the AI while the turn is stored does not change the run', async () => {
    const { session, calls, once } = await setup()
    session.selectProvider('opus')
    const release = holdNextPost(once)
    const sending = session.send('a')
    expect(session.state.pending[0]).toMatchObject({ providerId: 'opus' })
    session.selectProvider('sonnet')
    release()
    expect(await sending).toBe(true)
    await settle()
    expect(argsOf(calls, 'startChatRun')).toHaveLength(1)
    expect(argsOf(calls, 'startChatRun')).toContainEqual([A, 'opus', expect.any(String), expect.any(String), 'read_only'])
    expect(argsOf(calls, 'startChatRun').map((args) => args[1])).not.toContain('sonnet')
    // The picker keeps what the user chose afterwards; only the message's own run is pinned.
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  it('a retry after a failed send runs on the AI of the first send, not on the later choice', async () => {
    const { session, calls, once } = await setup()
    session.selectProvider('opus')
    once('postTurn', async () => { throw conversationRequestError(422, 'bad') })
    expect(await session.send('a')).toBe(false)
    expect(argsOf(calls, 'startChatRun')).toHaveLength(0)
    const failed = session.state.pending[0]
    expect(failed).toMatchObject({ failed: true, providerId: 'opus' })
    session.selectProvider('sonnet')
    expect(await session.retry(failed.localId)).toBe(true)
    await settle()
    expect((argsOf(calls, 'postTurn')[1][1] as { idempotencyKey: string }).idempotencyKey).toBe(failed.idempotencyKey)
    expect(argsOf(calls, 'startChatRun')).toHaveLength(1)
    expect(argsOf(calls, 'startChatRun')).toContainEqual([A, 'opus', expect.any(String), expect.any(String), 'read_only'])
  })

  it('leaving the chat before the turn is stored runs the pinned AI on the sent chat only', async () => {
    const { session, calls, once } = await setup()
    session.selectProvider('opus')
    const release = holdNextPost(once)
    const sending = session.send('a')
    await session.selectChat(B)
    session.selectProvider('sonnet')
    release()
    expect(await sending).toBe(true)
    await settle()
    expect(argsOf(calls, 'startChatRun')).toHaveLength(1)
    expect(argsOf(calls, 'startChatRun')).toContainEqual([A, 'opus', expect.any(String), expect.any(String), 'read_only'])
    expect(session.state.activeChatId).toBe(B)
    expect(session.state.runId).toBeNull()
    expect(session.state.turns.map((t) => t.body)).toEqual(['other chat'])
  })

  it('a new chat made by the first send runs on the AI chosen before the chat was created', async () => {
    const { session, source, calls, once } = await setup({ chats: [], turns: {} })
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    expect(start.isDraft.value).toBe(true)
    session.selectProvider('opus')
    // createChat stays pending until released; the user changes the AI meanwhile.
    let release!: () => void
    const gate = new Promise<void>((resolve) => (release = resolve))
    once('createChat', async (...args: Parameters<typeof source.createChat>) => {
      await gate
      // The queued answer is spent by now, so this call reaches the source's own createChat.
      return source.createChat(...args)
    })
    const sending = start.send('hello')
    await settle()
    expect(start.starting.value).toBe(true)
    session.selectProvider('sonnet')
    release()
    expect(await sending).toBe(true)
    await settle()
    const chatId = session.state.activeChatId!
    expect(argsOf(calls, 'postTurn')).toContainEqual([chatId, expect.objectContaining({ body: 'hello' })])
    expect(argsOf(calls, 'startChatRun')).toHaveLength(1)
    expect(argsOf(calls, 'startChatRun')).toContainEqual([chatId, 'opus', expect.any(String), expect.any(String), 'read_only'])
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  describe('no usable AI ends with a notice, never with a default AI', () => {
    const cases: Array<[string, string]> = [
      ['an empty AI id ends with a notice and starts no run', ''],
      ['an AI id missing from the provider list ends with a notice and starts no run', 'ghost'],
    ]
    for (const [name, providerId] of cases) {
      it(name, async () => {
        const { session, calls } = await setup()
        expect(await session.send('a', { providerId })).toBe(true)
        await settle()
        // The message itself is stored; only the AI call is refused.
        expect(argsOf(calls, 'postTurn')).toHaveLength(1)
        expect(session.state.turns.at(-1)?.body).toBe('a')
        expect(argsOf(calls, 'startChatRun')).toHaveLength(0)
        expect(session.state.notice).toMatchObject({ tone: 'warning', code: 'no_provider' })
        expect(session.state.runId).toBeNull()
      })
    }

    it('an empty provider list leaves the selection empty and the send ends with a notice', async () => {
      const { session, calls, providers } = await setup()
      providers.current = { providers: [], defaultProviderId: null }
      // Another Flow reloads the list with no AI; chat A is opened again by hand.
      await session.setScope({ projectId: 'q', groupId: 'q.m.0001' })
      await settle()
      expect(session.state.selectedProviderId).toBe('')
      await session.selectChat(A)
      expect(await session.send('a')).toBe(true)
      await settle()
      expect(session.state.turns.at(-1)?.body).toBe('a')
      expect(argsOf(calls, 'startChatRun')).toHaveLength(0)
      expect(session.state.notice).toMatchObject({ code: 'no_provider' })
      expect(session.state.runId).toBeNull()
    })

    it('the invoke-AI button still uses the selection of the moment it is pressed', async () => {
      const { session, calls } = await setup()
      session.selectProvider('sonnet')
      await session.invokeAi()
      expect(argsOf(calls, 'startChatRun')).toContainEqual([A, 'sonnet', expect.any(String), expect.any(String), 'read_only'])
    })
  })
})
