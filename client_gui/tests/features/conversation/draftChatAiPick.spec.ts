import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import { A, CHAT_A, SCOPE, callsOf, openAiPick, pickSaves } from '@testkit/seed/features/conversation/chatAiPickFixture'

describe('a new chat keeps the AI picked in its draft', () => {
  // The chat's AI never changes without the user.
  it('is stored even when the screen leaves the draft while the chat is being made, and comes back with the chat', async () => {
    const { session, source, data, calls, gateNext } = await openAiPick()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    start.startNew()
    session.selectProvider('sonnet')
    const gate = deferred<void>()
    gateNext('createChat', gate.promise)

    const sent = start.send('hello')
    await settle()
    await session.selectChat(A) // the screen moves on before the create answers
    await settle()
    gate.resolve()
    await sent
    await settle()

    const made = data.chats[0].id
    expect(made).toBeTruthy()
    expect(data.settings.providerId).toBe('sonnet') // stored as the Flow's AI
    // The first message's AI call ran on the picked AI, said to be the user's pick.
    expect(callsOf(calls, 'startChatRun')).toContainEqual([made, 'sonnet', expect.any(String), 'user_pick', 'read_only'])
    // The chat open meanwhile is a chat of the same Flow: once the pick is stored it shows the Flow's AI too (and its
    // next send goes on it); the made chat reopens on the picked one.
    expect(session.state.activeChatId).toBe(A)
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.state.providerOrigin).toBe('stored')
    expect(await session.send('on A')).toBe(true)
    await settle()
    expect(callsOf(calls, 'startChatRun').at(-1)).toEqual([A, 'sonnet', expect.any(String), 'stored', 'read_only'])
    await session.selectChat(made)
    await settle()
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  it('uses the AI picked when send was pressed, not the selection when the create answers', async () => {
    const { session, source, data, calls, gateNext } = await openAiPick()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    start.startNew()
    session.selectProvider('sonnet')
    const gate = deferred<void>()
    gateNext('createChat', gate.promise)
    const sent = start.send('hello')
    await settle()
    await session.selectChat(A)
    await settle()
    expect(session.state.selectedProviderId).toBe('sonnet') // the draft's pick is already the Flow's AI
    session.selectProvider('opus') // picked in A while the create is out
    await settle()
    gate.resolve()
    await sent
    await settle()
    const made = data.chats[0].id
    expect(callsOf(calls, 'startChatRun')).toContainEqual([made, 'sonnet', expect.any(String), 'user_pick', 'read_only'])
    // the newest pick stays the Flow's AI: the create stores nothing over it.
    expect(data.settings.providerId).toBe('opus')
    expect(callsOf(calls, 'saveChatSettings').at(-1)).toEqual([{ provider_id: 'opus' }, SCOPE])
  })

  it('an AI picked in a draft stays when the draft is opened again (another tab and back)', async () => {
    const { session, source, data } = await openAiPick()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    start.startNew()
    session.selectProvider('sonnet')
    await settle()
    expect(data.settings.providerId).toBe('sonnet') // stored without a send
    await session.selectChat(A)
    await settle()
    start.startNew()
    await settle()
    expect(session.state.selectedProviderId).toBe('sonnet')
  })
})

describe("a new chat's draft takes its Flow's stored AI; only a pick made in the draft is stored", () => {
  // The Flow's settings answer only when `gate` opens: the draft starts before its Flow's AI is known.
  async function slowFlow(flowAi: string) {
    const gate = deferred<void>()
    const fixture = await openAiPick({ flowAi, chats: [CHAT_A], flowGate: gate.promise })
    const start = createChatStart({ session: fixture.session, source: fixture.source, defaultTitle: () => '새 대화' })
    return { ...fixture, start, gate }
  }

  it('waits for the Flow\'s AI, sends the first message on it and stores nothing (my default never overwrites it)', async () => {
    const { session, data, calls, start, gate } = await slowFlow('sonnet')
    start.startNew()
    expect(session.state.chatProviderStatus).toBe('loading')
    expect(await start.send('too early')).toBe(false)
    expect(callsOf(calls, 'createChat')).toHaveLength(0)

    gate.resolve()
    await settle()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.state.providerOrigin).toBe('stored')
    expect(await start.send('hello')).toBe(true)
    await settle()
    const made = session.state.activeChatId!
    expect(made).toBeTruthy()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([made, 'sonnet', expect.any(String), 'stored', 'read_only'])
    expect(pickSaves(calls)).toEqual([])
    expect(data.settings.providerId).toBe('sonnet')
  })

  async function sendWithEarlyPick() {
    const { session, data, calls, start, gate } = await slowFlow('sonnet')
    start.startNew()
    session.selectProvider('opus') // picked by hand while the Flow's AI is still being read
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(await start.send('hello')).toBe(true)
    await settle()
    return { session, data, calls, gate }
  }

  it('an early draft AI pick invokes the selected AI once the pending Flow settings answer', async () => {
    const { session, data, calls, gate } = await sendWithEarlyPick()
    const made = session.state.activeChatId!
    expect(made).toBeTruthy()
    expect(data.turns[made].map((t) => t.body)).toEqual(['hello'])
    expect(callsOf(calls, 'startChatRun')).toEqual([])
    gate.resolve()
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([made, 'opus', expect.any(String), 'user_pick', 'read_only'])
  })

  it('an AI picked in the draft is stored as the Flow’s new AI before its pending settings read finishes', async () => {
    const { data, calls } = await sendWithEarlyPick()
    expect(pickSaves(calls)).toEqual([[{ provider_id: 'opus' }, SCOPE]])
    expect(data.settings.providerId).toBe('opus')
  })

  it('a failed read of the Flow\'s AI stops the draft with a retry instead of sending on my default AI', async () => {
    const { session, data, calls, start, gate, reads } = await slowFlow('sonnet')
    start.startNew()
    gate.reject(new Error('offline'))
    await settle()
    expect(session.state.chatProviderStatus).toBe('error')
    expect(session.state.chatProviderError).toContain('offline')
    expect(await start.send('hello')).toBe(false)
    expect(callsOf(calls, 'createChat')).toHaveLength(0)

    reads.flow = async (scope) => ({ ...data.settings, sourceAccessScope: scope ?? null })
    session.retryChatProvider()
    await settle()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(pickSaves(calls)).toEqual([])
  })
})
