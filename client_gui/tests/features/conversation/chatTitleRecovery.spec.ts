import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import { type ConversationFakeData, conversationRequestError, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0003-CH'
type Fake = ReturnType<typeof createConversationSourceFake>
const countOf = (fake: Fake, method: string) => fake.calls.filter((call) => call.method === method).length
const marker = (state: 'owed' | 'claimed' | 'done' | 'manual' | 'failed') => ({ state, provisionalTitle: 'New chat' })

async function setup(mode: 'empty' | 'error' | 'unavailable') {
  const fake = createConversationSourceFake()
  if (mode === 'empty') fake.once('listProviders', async () => ({ providers: [], defaultProviderId: null }))
  if (mode === 'error') fake.once('listProviders', async () => { throw conversationRequestError(503, 'isolated list failure') })
  if (mode === 'unavailable') {
    fake.once('autoTitleChat', async () => { throw conversationRequestError(409, 'provider_unavailable', 'conversation_auto_title_unavailable') })
  }
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => 'New chat' })
  await session.setScope(SCOPE)
  await settle()
  return { ...fake, session, start }
}

describe('owed recovery before/after', () => {
  it.each(['empty', 'error'] as const)('%s providers retain the obligation until readiness recovers', async (mode) => {
    const x = await setup(mode)
    expect(await x.start.send('isolated title recovery')).toBe(true)
    await settle()
    const id = x.session.state.activeChatId!
    expect(countOf(x, 'autoTitleChat')).toBe(0)
    x.once('listChats', async () => [])
    await x.session.setScope({ projectId: 'other', groupId: 'other.m.0001' })
    await x.session.setScope(SCOPE)
    await x.session.selectChat(id)
    await x.start.send('accepted recovery trigger')
    await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(x.session.activeChat.value?.title).toBe('AI: isolated title recovery')
    await x.start.send('no duplicate title')
    await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    x.session.dispose()
  })

  it('unavailable preserves owed for the next accepted send without immediate retry', async () => {
    const x = await setup('unavailable')
    await x.start.send('isolated unavailable recovery')
    await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(x.session.activeChat.value?.title).toBe('New chat')
    await x.start.send('accepted recovery trigger')
    await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(2)
    expect(x.session.activeChat.value?.title).toBe('AI: isolated unavailable recovery')
    x.session.dispose()
  })
})

interface Restored extends Fake {
  session: ReturnType<typeof createConversationSession>
  start: ReturnType<typeof createChatStart>
  open: () => Promise<void>
}

function restored(state: 'owed' | 'claimed' | 'done' | 'manual' | 'failed' | undefined = 'owed', hasUser = true, hasReply = hasUser): Restored {
  const init: Partial<ConversationFakeData> = {
    chats: [{ id: A, title: 'New chat', updatedAt: null, ...(state ? { autoTitle: marker(state) } : {}) }],
    turns: { [A]: [
      ...(hasUser ? [{ seq: 1, speaker: 'user' as const, body: 'stored synthetic input', sourceRunId: null, createdAt: null }] : []),
      ...(hasReply ? [{ seq: 2, speaker: 'ai' as const, body: 'stored assistant reply', sourceRunId: null, createdAt: null }] : []),
    ] },
  }
  const fake = createConversationSourceFake(init)
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => 'New chat' })
  return { ...fake, session, start, open: async () => { await session.setScope(SCOPE); await settle() } }
}

describe('persisted obligation, bounded recovery and attribution', () => {
  it('remount recovers server owed after a saved reply without another send or start', async () => {
    const x = restored()
    await x.open()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(x.session.activeChat.value).toMatchObject({ title: 'AI: stored synthetic input', autoTitle: marker('done') })
    x.session.dispose()
    const fresh = createConversationSession({ source: x.source, sleep: async () => undefined })
    createChatStart({ session: fresh, source: x.source, defaultTitle: () => 'New chat' })
    await fresh.setScope(SCOPE)
    await settle()
    expect(fresh.activeChat.value?.title).toBe('AI: stored synthetic input')
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(countOf(x, 'postTurn')).toBe(0)
    expect(countOf(x, 'startChatRun')).toBe(0)
    fresh.dispose()
  })

  it.each(['claimed', 'done', 'manual', 'failed'] as const)('does not infer owed for %s at reentry', async (state) => {
    const x = restored(state)
    await x.open(); await x.session.reloadChats(); await x.start.send('another synthetic input'); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(0)
    x.session.dispose()
  })

  it('a default title with no marker may be checked once but the server refuses a debt it never recorded', async () => {
    const x = restored()
    x.data.chats[0].autoTitle = undefined
    x.once('autoTitleChat', async () => { throw conversationRequestError(409, 'not owed', 'conversation_auto_title_not_owed') })
    await x.open()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(x.session.activeChat.value?.title).toBe('New chat')
    expect(x.session.activeChat.value?.autoTitle).toBeUndefined()
    x.session.dispose()
  })

  it('a saved user turn alone does not trigger title recovery before the first reply', async () => {
    const x = restored('owed', true, false)
    await x.open(); await x.session.reloadChats(); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(0)
    expect(x.session.activeChat.value?.autoTitle?.state).toBe('owed')
    x.session.dispose()
  })

  it('has no request/model call for owed without a valid user turn', async () => {
    const x = restored('owed', false)
    await x.open(); await x.session.reloadChats(); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(0)
    await x.start.send('first accepted input'); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    x.session.dispose()
  })

  it('keeps the obligation when a source does not support autoTitleChat', async () => {
    const x = restored()
    const title = x.source.autoTitleChat
    x.source.autoTitleChat = undefined
    await x.open()
    expect(x.session.activeChat.value?.autoTitle?.state).toBe('owed')
    x.source.autoTitleChat = title
    await x.start.send('next acceptance'); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    x.session.dispose()
  })

  it.each(['done', 'claimed', 'owed', 'manual', 'failed'] as const)('reconciles a lost response to %s with at most one read', async (state) => {
    const x = restored()
    x.once('autoTitleChat', async () => {
      x.data.chats[0].autoTitle = marker(state)
      if (state === 'done' || state === 'manual') x.data.chats[0].title = `stored ${state}`
      throw new ConversationRequestError('', null, null)
    })
    await x.open()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(countOf(x, 'listChats')).toBe(2)
    for (let n = 0; n < 3; n++) await x.session.reloadChats()
    await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    await x.start.send('next acceptance'); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(state === 'owed' ? 2 : 1)
    if (state === 'done' || state === 'manual') expect(x.session.activeChat.value?.title).toBe(`stored ${state}`)
    x.session.dispose()
  })

  it('leaves ambiguous request plus failed list unresolved without a request loop', async () => {
    const x = restored()
    x.once('autoTitleChat', async () => {
      x.once('listChats', async () => { throw conversationRequestError(503, 'list unavailable') })
      throw new ConversationRequestError('', null, null)
    })
    await x.open(); await settle(); await x.start.send('no blind retry'); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(countOf(x, 'listChats')).toBe(2)
    expect(x.session.activeChat.value?.autoTitle?.state).toBe('owed')
    await x.session.reloadChats(); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(2)
    x.session.dispose()
  })
})
