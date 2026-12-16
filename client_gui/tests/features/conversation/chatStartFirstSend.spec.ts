import { describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type { ProviderList } from '@/features/conversation/types'
import {
  type ConversationCall,
  type ConversationFakeData,
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

// A chat started from the composer is created by its first send, never as an empty draft,
// and is titled once by the AI unless the user named it.
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const NEW_EMPTY_FLOW = 'p.m.0001.0010-CH'
const NEW_AFTER_A = 'p.m.0001.0011-CH'

type Fake = ReturnType<typeof createConversationSourceFake>

const argsOf = (calls: ConversationCall[], name: string): unknown[][] =>
  calls.filter((c) => c.method === name).map((c) => c.args)

const last = <T,>(list: T[]): T => list[list.length - 1]

async function setup(init: Partial<ConversationFakeData> = {}, overrides: Partial<ConversationSource> = {}) {
  const fake = createConversationSourceFake(init, overrides)
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => '새 대화' })
  await session.setScope(SCOPE)
  await settle()
  return { ...fake, session, start }
}

const withA = (): Partial<ConversationFakeData> => ({
  chats: [{ id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' }],
  turns: { [A]: [conversationTurn(1, 'user', 'look')] },
})

/** Holds the next postTurn until `release()`; the turn is stored then, as the server would. */
function holdNextPost(fake: Fake) {
  let release!: () => void
  fake.once('postTurn', (chatId: string, input: { body: string }) => new Promise((resolve) => {
    release = () => {
      const list = fake.data.turns[chatId] ?? []
      const saved = conversationTurn(list.length + 1, 'user', input.body, '2026-10-06T10:00:00Z')
      fake.data.turns[chatId] = [...list, saved]
      resolve({ turn: { ...saved }, headSeq: saved.seq })
    }
  }))
  return () => release()
}

describe('first send in a Flow without chats', () => {
  it('is a draft at once and creates the chat with the message', async () => {
    const { session, start, calls, data } = await setup()
    expect(start.isDraft.value).toBe(true)
    expect(argsOf(calls, 'createChat')).toHaveLength(0)
    expect(await start.send('로그인 오류 원인을 찾아 줘')).toBe(true)
    await settle()
    expect(argsOf(calls, 'createChat')).toContainEqual([SCOPE, '새 대화', { autoTitle: true, clientRequestId: expect.any(String) }])
    expect(argsOf(calls, 'postTurn')).toContainEqual([NEW_EMPTY_FLOW, expect.objectContaining({ body: '로그인 오류 원인을 찾아 줘' })])
    expect(session.state.activeChatId).toBe(NEW_EMPTY_FLOW)
    expect(start.isDraft.value).toBe(false)
    expect(data.turns[NEW_EMPTY_FLOW].map((t) => t.body)).toEqual(['로그인 오류 원인을 찾아 줘'])
  })

  it('asks the AI title once, on the selected provider, after the first message', async () => {
    const { session, start, calls } = await setup()
    session.selectProvider('sonnet')
    await start.send('로그인 오류 원인을 찾아 줘')
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
    expect(argsOf(calls, 'autoTitleChat')).toContainEqual([NEW_EMPTY_FLOW, 'sonnet'])
    expect(session.activeChat.value?.title).toBe('AI: 로그인 오류 원인을 찾아 줘')
    await start.send('두 번째 메시지')
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
  })

  it('does not hold the send for the title', async () => {
    const { session, start } = await setup({}, { autoTitleChat: () => new Promise(() => undefined) })
    expect(await start.send('hello')).toBe(true)
    expect(session.state.sending).toBe(false)
    expect(start.starting.value).toBe(false)
    expect(session.activeChat.value?.title).toBe('새 대화')
  })
})

describe('the draft from [+]', () => {
  it('stores nothing until something is sent', async () => {
    const { session, start, calls } = await setup(withA())
    expect(session.state.activeChatId).toBe(A)
    start.startNew()
    expect(start.isDraft.value).toBe(true)
    expect(session.state.turns).toEqual([])
    await session.selectChat(A)
    start.startNew()
    await settle()
    expect(argsOf(calls, 'createChat')).toHaveLength(0)
    expect(session.state.chats.map((c) => c.id)).toEqual([A])
  })

  it('a title typed on the draft is the chat title and no AI title is asked', async () => {
    const { session, start, calls } = await setup(withA())
    start.startNew()
    expect(await start.rename('  빌드 정리  ')).toBe(true)
    expect(start.draftTitle.value).toBe('빌드 정리')
    await settle()
    expect(argsOf(calls, 'renameChat')).toHaveLength(0)
    await start.send('빌드 로그 확인')
    await settle()
    expect(argsOf(calls, 'createChat')).toContainEqual([SCOPE, '빌드 정리', { clientRequestId: expect.any(String) }])
    expect(session.activeChat.value?.title).toBe('빌드 정리')
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
  })

  it('typing the default title back keeps the AI title', async () => {
    const { start, calls } = await setup(withA())
    start.startNew()
    await start.rename('x')
    await start.rename('새 대화')
    expect(start.draftTitle.value).toBeNull()
    await start.send('hi')
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
  })

  it('[+] again drops the typed draft title', async () => {
    const { start } = await setup(withA())
    start.startNew()
    await start.rename('임시')
    start.startNew()
    expect(start.draftTitle.value).toBeNull()
  })
})

describe('manual title protection', () => {
  it('a rename while the AI answers wins on screen', async () => {
    const { session, start, calls, once } = await setup()
    let answer!: (value: { id: string; title: string; updatedAt: string | null }) => void
    once('autoTitleChat', () => new Promise((resolve) => (answer = resolve)))
    await start.send('hello')
    await settle()
    expect(await start.rename('내 제목')).toBe(true)
    expect(argsOf(calls, 'renameChat')).toContainEqual([NEW_EMPTY_FLOW, '내 제목'])
    answer({ id: NEW_EMPTY_FLOW, title: 'AI title', updatedAt: null })
    await settle()
    expect(session.activeChat.value?.title).toBe('내 제목')
  })

  it('a chat renamed before its first message is accepted gets no AI title', async () => {
    const { session, start, calls, once } = await setup()
    once('postTurn', () => Promise.reject(conversationRequestError(422, 'nope')))
    expect(await start.send('hello')).toBe(false)
    await start.rename('직접 지은 제목')
    expect(await start.retry(session.state.pending[0].localId)).toBe(true)
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
    expect(session.activeChat.value?.title).toBe('직접 지은 제목')
  })
})

describe('failures', () => {
  it('a failed create sends nothing, keeps the draft and owes no title', async () => {
    const { session, start, calls, once } = await setup(withA())
    start.startNew()
    once('createChat', () => Promise.reject(conversationRequestError(409, 'disposed', 'conversation_group_disposed')))
    expect(await start.send('hello')).toBe(false)
    await settle()
    expect(argsOf(calls, 'postTurn')).toHaveLength(0)
    expect(start.isDraft.value).toBe(true)
    expect(session.state.notice?.code).toBe('create_group_disposed')
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
  })

  it('a failed first send keeps the bubble; its accepted retry asks the title', async () => {
    const { session, start, calls, once } = await setup()
    once('postTurn', () => Promise.reject(conversationRequestError(422, 'nope')))
    expect(await start.send('hello')).toBe(false)
    expect(session.state.activeChatId).toBe(NEW_EMPTY_FLOW)
    const [bubble] = session.state.pending
    expect(bubble).toMatchObject({ body: 'hello', failed: true })
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
    expect(await start.retry(bubble.localId)).toBe(true)
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toContainEqual([NEW_EMPTY_FLOW, 'opus'])
  })

  it('an AI title that fails leaves the chat and its message alone', async () => {
    const { session, start, once } = await setup()
    once('autoTitleChat', () => Promise.reject(conversationRequestError(502, 'no answer', 'conversation_auto_title_failed')))
    expect(await start.send('hello')).toBe(true)
    await settle()
    expect(session.activeChat.value?.title).toBe('새 대화')
    expect(session.state.turns.map((t) => t.body)).toEqual(['hello'])
    expect(session.state.notice).toBeNull()
  })

  it('an AI title the server wrote after the request gave up still shows', async () => {
    const { session, start, calls, data, once } = await setup()
    // The model answered later than the request waited: the server stored the title, the
    // client only saw a timeout.
    once('autoTitleChat', async (chatId: string) => {
      data.chats = data.chats.map((c) => (c.id === chatId ? { ...c, title: '로그인 오류 조사' } : c))
      throw new ConversationRequestError('timeout of 130000ms exceeded', null, null)
    })
    const listed = argsOf(calls, 'listChats').length
    expect(await start.send('로그인 오류 원인을 찾아 줘')).toBe(true)
    await settle()
    expect(argsOf(calls, 'listChats').length).toBeGreaterThan(listed + 1)
    expect(session.activeChat.value?.title).toBe('로그인 오류 조사')
    expect(session.state.notice).toBeNull()
  })

  it('an AI title the server refused does not read the list again', async () => {
    const { start, calls, once } = await setup()
    once('autoTitleChat', () => Promise.reject(conversationRequestError(409, 'changed', 'conversation_title_changed')))
    const listed = argsOf(calls, 'listChats').length
    await start.send('hello')
    await settle()
    // Only the read that opens the created chat.
    expect(argsOf(calls, 'listChats')).toHaveLength(listed + 1)
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
  })

  it('without an AI to ask, no title is requested', async () => {
    const { session, start, calls } = await setup({}, { listProviders: async () => ({ providers: [], defaultProviderId: null }) })
    expect(await start.send('hello')).toBe(true)
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
    expect(session.activeChat.value?.title).toBe('새 대화')
  })
})

describe('a provider list still loading at the first send', () => {
  function setupSlowProviders() {
    const fake = createConversationSourceFake()
    let resolve!: (list: ProviderList) => void
    let reject!: (error: unknown) => void
    fake.once('listProviders', () => new Promise<ProviderList>((res, rej) => ((resolve = res), (reject = rej))))
    const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
    const start = createChatStart({ session, source: fake.source, defaultTitle: () => '새 대화' })
    return { ...fake, session, start, resolve: (list: ProviderList) => resolve(list), reject: (error: unknown) => reject(error) }
  }

  it('asks the title once the list arrives', async () => {
    const { session, start, calls, resolve } = setupSlowProviders()
    await session.setScope(SCOPE)
    await settle()
    expect(session.state.providersStatus).toBe('loading')
    expect(await start.send('로그인 오류 원인을 찾아 줘')).toBe(true)
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
    resolve({ providers: [{ id: 'opus', name: 'Opus 5' }, { id: 'sonnet', name: 'Sonnet 5' }], defaultProviderId: 'sonnet' })
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
    expect(argsOf(calls, 'autoTitleChat')).toContainEqual([NEW_EMPTY_FLOW, 'sonnet'])
    expect(session.activeChat.value?.title).toBe('AI: 로그인 오류 원인을 찾아 줘')
    await start.send('두 번째')
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
  })

  it('a list that fails to load asks nothing and keeps the chat', async () => {
    const { session, start, calls, reject } = setupSlowProviders()
    await session.setScope(SCOPE)
    expect(await start.send('hello')).toBe(true)
    reject(conversationRequestError(500, 'down'))
    await settle()
    expect(session.state.providersStatus).toBe('error')
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
    expect(session.activeChat.value?.title).toBe('새 대화')
    expect(session.state.turns.map((t) => t.body)).toEqual(['hello'])
  })

  it('a rename made while the list loads wins', async () => {
    const { session, start, calls, resolve } = setupSlowProviders()
    await session.setScope(SCOPE)
    await start.send('hello')
    await settle()
    await start.rename('내 제목')
    resolve({ providers: [{ id: 'opus', name: 'Opus 5' }], defaultProviderId: 'opus' })
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
    expect(session.activeChat.value?.title).toBe('내 제목')
  })
})

describe('leaving the chat while its first message posts', () => {
  it('for another chat of the list: the new chat still gets its AI title', async () => {
    const fake = await setup(withA())
    const { session, start, calls, data } = fake
    start.startNew()
    const release = holdNextPost(fake)
    const sent = start.send('로그인 오류 원인을 찾아 줘')
    await settle()
    expect(argsOf(calls, 'postTurn')).toContainEqual([NEW_AFTER_A, expect.objectContaining({ body: '로그인 오류 원인을 찾아 줘' })])
    await session.selectChat(A)
    release()
    expect(await sent).toBe(true)
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
    expect(argsOf(calls, 'autoTitleChat')).toContainEqual([NEW_AFTER_A, 'opus'])
    expect(data.chats.find((c) => c.id === NEW_AFTER_A)?.title).toBe('AI: 로그인 오류 원인을 찾아 줘')
    expect(session.state.chats.find((c) => c.id === NEW_AFTER_A)?.title).toBe('AI: 로그인 오류 원인을 찾아 줘')
    expect(session.state.activeChatId).toBe(A)
    expect(session.activeChat.value?.title).toBe('Auth bug')
  })

  it('for a new draft from [+]: the chat left behind gets its AI title once', async () => {
    const fake = await setup()
    const { session, start, calls } = fake
    const release = holdNextPost(fake)
    const sent = start.send('hello')
    await settle()
    start.startNew()
    expect(start.isDraft.value).toBe(true)
    release()
    expect(await sent).toBe(true)
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
    expect(argsOf(calls, 'autoTitleChat')).toContainEqual([NEW_EMPTY_FLOW, 'opus'])
    expect(session.state.chats.find((c) => c.id === NEW_EMPTY_FLOW)?.title).toBe('AI: hello')
    expect(start.isDraft.value).toBe(true)
    await session.selectChat(NEW_EMPTY_FLOW)
    await start.send('두 번째')
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
  })

  it('a chat whose first send failed stays owed while another chat is started', async () => {
    const { session, start, calls, once } = await setup(withA())
    start.startNew()
    once('postTurn', () => Promise.reject(conversationRequestError(422, 'nope')))
    expect(await start.send('hello')).toBe(false)
    const left = session.state.activeChatId!
    expect(left).toBe(NEW_AFTER_A)
    start.startNew()
    expect(await start.send('other')).toBe(true)
    await settle()
    const other = session.state.activeChatId!
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(1)
    expect(last(argsOf(calls, 'autoTitleChat'))).toEqual([other, 'opus'])
    await session.selectChat(left)
    expect(await start.send('again')).toBe(true)
    await settle()
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(2)
    expect(last(argsOf(calls, 'autoTitleChat'))).toEqual([left, 'opus'])
    expect(session.activeChat.value?.title).toBe('AI: again')
  })
})

describe('an open chat', () => {
  it('sends and renames through the session as before, with no title request', async () => {
    const { session, start, calls } = await setup(withA())
    expect(start.isDraft.value).toBe(false)
    expect(await start.send('more')).toBe(true)
    await start.rename('Auth bug 2')
    await settle()
    expect(argsOf(calls, 'createChat')).toHaveLength(0)
    expect(argsOf(calls, 'postTurn')).toContainEqual([A, expect.objectContaining({ body: 'more' })])
    expect(argsOf(calls, 'renameChat')).toContainEqual([A, 'Auth bug 2'])
    expect(argsOf(calls, 'autoTitleChat')).toHaveLength(0)
    expect(session.activeChat.value?.title).toBe('Auth bug 2')
  })

  it('a new chat after an open one gets its own number', async () => {
    const { session, start } = await setup(withA())
    start.startNew()
    await start.send('x')
    expect(session.state.activeChatId).toBe(NEW_AFTER_A)
  })
})
