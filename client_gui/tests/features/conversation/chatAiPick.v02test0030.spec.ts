import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { ConversationRequestError } from '@/features/conversation/api'
import { createChatStart } from '@/features/conversation/chatStart'
import { ConversationPanel } from '@/features/conversation'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ChatDocSettings, ChatDocSettingsPatch, ChatSettings, ConversationTurn } from '@/features/conversation/types'
import { createFakeSource, turn } from './fakeConversationSource'

registerAppMessages(i18n)

// the chat's AI never changes without the user: a new chat keeps the AI picked in its
// draft even when the screen moved on during the create; a reopened chat waits for its stored AI (a failed read says
// so and offers a retry instead of sending on my default AI); a chat with no stored AI opens on the AI that last
// answered in it; the same Flow coming back after a blink keeps the chat and its AI; every AI call says how its AI was
// chosen (startChatRun's 4th argument, kept on the run as client_provider_origin).
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0004-CH'
const EMPTY: ChatDocSettings = { checkpointSeq: null, checkpointKind: null }

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((ok, fail) => { resolve = ok; reject = fail })
  return { promise, resolve, reject }
}

async function setup(flowAi: string | null = null, turnsB: ConversationTurn[] = [turn(1, 'user', 'other chat', null)]) {
  const fake = createFakeSource({
    chats: [
      { id: A, title: 'Auth bug', updatedAt: '2026-11-17T03:00:00Z' },
      { id: B, title: 'Git conflict', updatedAt: '2026-11-16T03:00:00Z' },
    ],
    turns: { [A]: [turn(1, 'user', 'look', null)], [B]: turnsB },
    settings: { ...createFakeSource().data.settings, sendAction: 'invoke_ai' as const, providerId: flowAi },
  })
  const server: Record<string, ChatDocSettings> = {}
  const source = fake.source
  source.fetchChatDocSettings = vi.fn(async (chatId: string) => ({ ...EMPTY, ...server[chatId] }))
  source.saveChatDocSettings = vi.fn(async (chatId: string, _patch: ChatDocSettingsPatch) => {
    const current: ChatDocSettings = { ...EMPTY, ...server[chatId] }
    server[chatId] = current
    return { ...current }
  })
  const session = createConversationSession({ source, sleep: async () => undefined })
  await session.setScope(SCOPE)
  await flushPromises()
  return { ...fake, source, server, session }
}

describe('v02test.0030 a new chat keeps the AI picked in its draft', () => {
  it('is stored even when the screen leaves the draft while the chat is being made, and comes back with the chat', async () => {
    const { session, source, data } = await setup()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    start.startNew()
    session.selectProvider('sonnet')
    const gate = deferred<void>()
    const create = source.createChat.getMockImplementation()!
    source.createChat.mockImplementation(async (...args: unknown[]) => { await gate.promise; return create(...args) })

    const sent = start.send('hello')
    await flushPromises()
    await session.selectChat(A) // the screen moves on before the create answers
    await flushPromises()
    gate.resolve()
    await sent
    await flushPromises()

    const made = (await source.createChat.mock.results[0].value).id as string
    expect(made).toBeTruthy()
    expect(data.settings.providerId).toBe('sonnet') // stored as the Flow's AI
    // The first message's AI call ran on the picked AI, said to be the user's pick.
    expect(source.startChatRun).toHaveBeenCalledWith(made, 'sonnet', expect.any(String), 'user_pick', expect.any(String))
    // The chat open meanwhile is a chat of the same Flow: once the pick is stored it shows the Flow's AI too (and its
    // next send goes on it); the made chat reopens on the picked one.
    expect(session.state.activeChatId).toBe(A)
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.state.providerOrigin).toBe('stored')
    expect(await session.send('on A')).toBe(true)
    await flushPromises()
    expect(source.startChatRun).toHaveBeenLastCalledWith(A, 'sonnet', expect.any(String), 'stored', expect.any(String))
    await session.selectChat(made)
    await flushPromises()
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  it('uses the AI picked when send was pressed, not the selection when the create answers', async () => {
    const { session, source, data } = await setup()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    start.startNew()
    session.selectProvider('sonnet')
    const gate = deferred<void>()
    const create = source.createChat.getMockImplementation()!
    source.createChat.mockImplementation(async (...args: unknown[]) => { await gate.promise; return create(...args) })
    const sent = start.send('hello')
    await flushPromises()
    await session.selectChat(A) // A shows opus now
    await flushPromises()
    expect(session.state.selectedProviderId).toBe('opus')
    gate.resolve()
    await sent
    await flushPromises()
    expect(data.settings.providerId).toBe('sonnet')
    expect(source.saveChatSettings).not.toHaveBeenCalledWith({ provider_id: 'opus' }, SCOPE)
  })
})

describe('a new chat\'s draft takes its Flow\'s stored AI; only a pick made in the draft is stored', () => {
  // The Flow's settings answer only when `gate` opens: the draft starts before its Flow's AI is known.
  async function slowFlow(flowAi: string) {
    const fake = createFakeSource({
      chats: [{ id: A, title: 'Auth bug', updatedAt: '2026-11-17T03:00:00Z' }],
      turns: { [A]: [turn(1, 'user', 'look', null)] },
      settings: { ...createFakeSource().data.settings, sendAction: 'invoke_ai' as const, providerId: flowAi },
    })
    const { source, data } = fake
    source.fetchChatDocSettings = vi.fn(async () => ({ ...EMPTY }))
    source.saveChatDocSettings = vi.fn(async () => ({ ...EMPTY }))
    const gate = deferred<void>()
    source.fetchChatSettings.mockImplementation(async (scope?: { projectId: string; groupId: string }) => {
      await gate.promise
      return { ...data.settings, sourceAccessScope: scope ?? null }
    })
    const session = createConversationSession({ source, sleep: async () => undefined })
    await session.setScope(SCOPE)
    await flushPromises()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    return { ...fake, source, session, start, gate }
  }
  const pickSaves = (source: { saveChatSettings: { mock: { calls: unknown[][] } } }) =>
    source.saveChatSettings.mock.calls.filter((call) => 'provider_id' in (call[0] as object))

  it('waits for the Flow\'s AI, sends the first message on it and stores nothing (my default never overwrites it)', async () => {
    const { session, source, data, start, gate } = await slowFlow('sonnet')
    start.startNew()
    expect(session.state.chatProviderStatus).toBe('loading')
    expect(await start.send('too early')).toBe(false)
    expect(source.createChat).not.toHaveBeenCalled()

    gate.resolve()
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.state.providerOrigin).toBe('stored')
    expect(await start.send('hello')).toBe(true)
    await flushPromises()
    const made = session.state.activeChatId!
    expect(made).toBeTruthy()
    expect(source.startChatRun).toHaveBeenCalledWith(made, 'sonnet', expect.any(String), 'stored', expect.any(String))
    expect(pickSaves(source)).toEqual([])
    expect(data.settings.providerId).toBe('sonnet')
  })

  it('an AI picked in the draft is used at once and stored as the Flow\'s new AI', async () => {
    const { session, source, data, start } = await slowFlow('sonnet')
    start.startNew()
    session.selectProvider('opus') // picked by hand while the Flow's AI is still being read
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(await start.send('hello')).toBe(true)
    await flushPromises()
    const made = session.state.activeChatId!
    expect(source.startChatRun).toHaveBeenCalledWith(made, 'opus', expect.any(String), 'user_pick', expect.any(String))
    expect(pickSaves(source)).toEqual([[{ provider_id: 'opus' }, SCOPE]])
    expect(data.settings.providerId).toBe('opus')
  })

  it('a failed read of the Flow\'s AI stops the draft with a retry instead of sending on my default AI', async () => {
    const { session, source, data, start, gate } = await slowFlow('sonnet')
    start.startNew()
    gate.reject(new Error('offline'))
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('error')
    expect(session.state.chatProviderError).toContain('offline')
    expect(await start.send('hello')).toBe(false)
    expect(source.createChat).not.toHaveBeenCalled()

    source.fetchChatSettings.mockImplementation(async (scope?: { projectId: string; groupId: string }) => ({ ...data.settings, sourceAccessScope: scope ?? null }))
    session.retryChatProvider()
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(pickSaves(source)).toEqual([])
  })
})

describe('v02test.0030 a reopened chat waits for its stored AI', () => {
  it('sending waits until the stored AI is read, then goes on that AI (origin stored)', async () => {
    const { session, source } = await setup('sonnet')
    const read = deferred<ChatDocSettings>()
    source.fetchChatDocSettings.mockImplementationOnce(() => read.promise)
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('loading')
    expect(await session.send('too early')).toBe(false)
    await session.invokeAi()
    expect(source.startChatRun).not.toHaveBeenCalled()

    read.resolve({ ...EMPTY })
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(await session.send('go')).toBe(true)
    await flushPromises()
    expect(source.startChatRun).toHaveBeenCalledWith(B, 'sonnet', expect.any(String), 'stored', expect.any(String))
  })

  it('a pick cached for the chat never makes it sendable: it waits for the Flow\'s AI, changed meanwhile in another chat', async () => {
    const { session, source, data } = await setup()
    await session.selectChat(B)
    await flushPromises()
    session.selectProvider('sonnet') // B's pick (cached for B) and the Flow's AI
    await flushPromises()
    await session.selectChat(A)
    await flushPromises()
    expect(session.state.selectedProviderId).toBe('sonnet') // A opens on the Flow's AI
    session.selectProvider('opus') // changed in A: the Flow's AI is opus now
    await flushPromises()
    expect(data.settings.providerId).toBe('opus')

    const read = deferred<ChatSettings>()
    source.fetchChatSettings.mockImplementationOnce(() => read.promise)
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('loading')
    expect(await session.send('too early')).toBe(false)
    await session.invokeAi()
    expect(source.startChatRun).not.toHaveBeenCalled()

    read.resolve({ ...data.settings, sourceAccessScope: SCOPE })
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.providerOrigin).toBe('stored')
    expect(await session.send('go')).toBe(true)
    await flushPromises()
    expect(source.startChatRun).toHaveBeenCalledWith(B, 'opus', expect.any(String), 'stored', expect.any(String))
  })

  it('a Flow read sent before a pick was saved never brings the earlier AI back, also when the save answers first', async () => {
    const { session, source, data } = await setup('sonnet')
    expect(session.state.activeChatId).toBe(A)
    // A picks opus; the save lands slowly.
    const landed = deferred<void>()
    const save = source.saveChatSettings.getMockImplementation()!
    source.saveChatSettings.mockImplementationOnce(async (patch: Record<string, unknown>, scope?: typeof SCOPE) => {
      await landed.promise
      return save(patch, scope)
    })
    session.selectProvider('opus')
    // B opens at once: the server answered its Flow read before the save landed (sonnet), the answer comes late.
    const read = deferred<ChatSettings>()
    source.fetchChatSettings.mockImplementationOnce(() => read.promise)
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('loading')

    landed.resolve() // the save answers first ...
    await flushPromises()
    expect(data.settings.providerId).toBe('opus')
    expect(session.state.chatProviderStatus).toBe('loading')
    read.resolve({ ...data.settings, providerId: 'sonnet', sourceAccessScope: SCOPE }) // ... then the older read
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.providerOrigin).toBe('stored')
    expect(session.state.settings.providerId).toBe('opus')
    expect(await session.send('go')).toBe(true)
    await flushPromises()
    expect(source.startChatRun).toHaveBeenCalledWith(B, 'opus', expect.any(String), 'stored', expect.any(String))
    expect(source.startChatRun).not.toHaveBeenCalledWith(B, 'sonnet', expect.any(String), expect.anything(), expect.any(String))
  })

  it('two picks in a row are saved one after the other, the newest last; the next draft sends on the newest', async () => {
    const { session, source, data } = await setup()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    const save = source.saveChatSettings.getMockImplementation()!
    const first = deferred<void>()
    const second = deferred<void>()
    source.saveChatSettings
      .mockImplementationOnce(async (patch: Record<string, unknown>, scope?: typeof SCOPE) => { await first.promise; return save(patch, scope) })
      .mockImplementationOnce(async (patch: Record<string, unknown>, scope?: typeof SCOPE) => { await second.promise; return save(patch, scope) })
    const pickSaves = () => source.saveChatSettings.mock.calls.filter((call) => 'provider_id' in (call[0] as object)).map((call) => call[0])

    session.selectProvider('sonnet')
    await flushPromises()
    session.selectProvider('opus')
    await flushPromises()
    // The newer pick waits for the earlier save: never two saves of the Flow's AI out at once.
    expect(pickSaves()).toEqual([{ provider_id: 'sonnet' }])
    first.resolve()
    await flushPromises()
    expect(pickSaves()).toEqual([{ provider_id: 'sonnet' }, { provider_id: 'opus' }])
    expect(data.settings.providerId).toBe('sonnet') // the server took them in order; the newest is still out
    second.resolve()
    await flushPromises()
    expect(data.settings.providerId).toBe('opus')
    expect(session.state.settings.providerId).toBe('opus')

    start.startNew()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('opus')
    expect(await start.send('hello')).toBe(true)
    await flushPromises()
    expect(source.startChatRun).toHaveBeenLastCalledWith(expect.any(String), 'opus', expect.any(String), 'stored', expect.any(String))
  })

  it('of the picks made while a save of the Flow is out only the newest is sent, and the Flow ends on it', async () => {
    const { session, source, data } = await setup()
    const save = source.saveChatSettings.getMockImplementation()!
    const first = deferred<void>()
    source.saveChatSettings
      .mockImplementationOnce(async (patch: Record<string, unknown>, scope?: typeof SCOPE) => { await first.promise; return save(patch, scope) })
    session.selectProvider('sonnet')
    session.selectProvider('opus')
    session.selectProvider('sonnet')
    first.resolve()
    await flushPromises()
    const pickSaves = source.saveChatSettings.mock.calls.filter((call) => 'provider_id' in (call[0] as object)).map((call) => call[0])
    expect(pickSaves).toEqual([{ provider_id: 'sonnet' }, { provider_id: 'sonnet' }])
    expect(data.settings.providerId).toBe('sonnet')
    expect(session.state.settings.providerId).toBe('sonnet')
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  it('a failed read of the Flow\'s AI stops a chat with a cached pick too, and a retry reads it again', async () => {
    const { session, source } = await setup()
    await session.selectChat(B)
    await flushPromises()
    session.selectProvider('sonnet')
    await flushPromises()
    await session.selectChat(A)
    await flushPromises()
    source.fetchChatSettings.mockRejectedValueOnce(new Error('offline'))
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('error')
    expect(session.state.chatProviderError).toContain('offline')
    expect(await session.send('x')).toBe(false)
    expect(source.postTurn).not.toHaveBeenCalled()

    session.retryChatProvider()
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  it('a failed read keeps sending stopped with the reason (never my default AI), and a retry reads it again', async () => {
    const { session, source } = await setup('sonnet')
    source.fetchChatDocSettings.mockRejectedValueOnce(new Error('offline'))
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('error')
    expect(session.state.chatProviderError).toContain('offline')
    expect(await session.send('x')).toBe(false)
    expect(source.postTurn).not.toHaveBeenCalled()

    session.retryChatProvider()
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(await session.send('go')).toBe(true)
  })

  it('picking an AI by hand settles a chat whose read failed', async () => {
    const { session, source } = await setup()
    source.fetchChatDocSettings.mockRejectedValueOnce(new Error('offline'))
    await session.selectChat(B)
    await flushPromises()
    session.selectProvider('sonnet')
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(await session.send('go')).toBe(true)
    await flushPromises()
    expect(source.startChatRun).toHaveBeenCalledWith(B, 'sonnet', expect.any(String), 'user_pick', expect.any(String))
  })

  it('a server without per-chat settings (404) is a chat with nothing stored, not a failure', async () => {
    const { session, source } = await setup()
    source.fetchChatDocSettings.mockRejectedValueOnce(new ConversationRequestError('no route', 404, 'not_found'))
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('opus')
  })

  it('the composer shows no line while the AI is checked, says when it could not be checked, and its retry reads it again', async () => {
    i18n.global.locale.value = 'ko'
    const { source } = await setup()
    const read = deferred<ChatDocSettings>()
    source.fetchChatDocSettings.mockImplementation(() => read.promise)
    const wrapper = mount(ConversationPanel, {
      props: { projectId: 'p', groupId: 'p.m.0001', source },
      attachTo: document.body,
      global: { plugins: [i18n] },
    })
    await flushPromises()
    await wrapper.find('[data-test="conv-input"]').setValue('hello')
    expect(wrapper.find('[data-test="conv-ai-pick-loading"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('이 채팅의 AI를 확인하는 중입니다')
    expect(wrapper.find('[data-test="conv-send"]').attributes('disabled')).toBeDefined()

    read.reject(new Error('offline'))
    await flushPromises()
    const error = wrapper.find('[data-test="conv-ai-pick-error"]')
    expect(error.text()).toContain('이 채팅의 AI를 확인하지 못해 전송을 멈췄습니다')
    expect(error.text()).toContain('offline')
    expect(wrapper.find('[data-test="conv-send"]').attributes('disabled')).toBeDefined()

    source.fetchChatDocSettings.mockImplementation(async () => ({ ...EMPTY }))
    await wrapper.find('[data-test="conv-ai-pick-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="conv-ai-pick-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="conv-send"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
})

describe('v02test.0030 a chat with no stored AI opens on the AI that last answered in it', () => {
  const answeredBy = (key: string, name: string) => [
    turn(1, 'user', 'q', null),
    turn(2, 'ai', 'a', null, { participantKey: key, displayName: name }),
    turn(3, 'user', 'more', null),
  ]

  it('takes that AI (not my default) and says so on the AI call', async () => {
    const { session, source } = await setup(null, answeredBy('provider:sonnet', 'Sonnet 5'))
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.state.providerOrigin).toBe('last_answered')
    expect(session.state.notice).toBeNull()
    expect(await session.send('go')).toBe(true)
    await flushPromises()
    expect(source.startChatRun).toHaveBeenCalledWith(B, 'sonnet', expect.any(String), 'last_answered', expect.any(String))
  })

  it('falls back to my default only when that AI is gone, and says which AI it was', async () => {
    const { session } = await setup(null, answeredBy('provider:ghost', 'Ghost AI'))
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.providerOrigin).toBe('default_fallback')
    expect(session.state.notice).toMatchObject({ code: 'chat_ai_fallback', detail: 'Ghost AI' })
  })

  it('a stored AI that is gone falls back to my default with the same notice', async () => {
    const { session } = await setup('ghost')
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.notice).toMatchObject({ code: 'chat_ai_fallback', detail: 'ghost' })
  })

  it('a chat nobody answered yet opens on my default AI without a notice', async () => {
    const { session } = await setup()
    await session.selectChat(B)
    await flushPromises()
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.notice).toBeNull()
  })
})

describe('v02test.0030 the Flow blinking away (scope null) and back', () => {
  it('reopens the chat that was open, on its AI — not the newest chat on my default AI', async () => {
    const { session, source } = await setup()
    await session.selectChat(B)
    await flushPromises()
    session.selectProvider('sonnet')
    await session.setScope(null)
    await session.setScope(SCOPE)
    await flushPromises()
    expect(session.state.activeChatId).toBe(B)
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(await session.send('go')).toBe(true)
    await flushPromises()
    expect(source.startChatRun).toHaveBeenCalledWith(B, 'sonnet', expect.any(String), 'user_pick', expect.any(String))
  })

  it('another Flow in between opens the newest chat as before', async () => {
    const { session } = await setup()
    await session.selectChat(B)
    await flushPromises()
    await session.setScope(null)
    await session.setScope({ projectId: 'p', groupId: 'p.m.0002' })
    await session.setScope(SCOPE)
    await flushPromises()
    expect(session.state.activeChatId).toBe(A)
  })
})
