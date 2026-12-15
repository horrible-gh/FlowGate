import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { ConversationPanel } from '@/features/conversation'
import type { ChatDocSettings, ChatSettings } from '@/features/conversation/types'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import { servePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import { A, B, EMPTY, SCOPE, callsOf, openAiPick, pickSaves } from '@testkit/seed/features/conversation/chatAiPickFixture'

describe('a reopened chat waits for its stored AI', () => {
  it('sending waits until the stored AI is read, then goes on that AI (origin stored)', async () => {
    const { session, calls, once } = await openAiPick({ flowAi: 'sonnet' })
    const read = deferred<ChatDocSettings>()
    once('fetchChatDocSettings', () => read.promise)
    await session.selectChat(B)
    await settle()
    expect(session.state.chatProviderStatus).toBe('loading')
    expect(await session.send('too early')).toBe(false)
    await session.invokeAi()
    expect(callsOf(calls, 'startChatRun')).toHaveLength(0)

    read.resolve({ ...EMPTY })
    await settle()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(await session.send('go')).toBe(true)
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([B, 'sonnet', expect.any(String), 'stored', 'read_only'])
  })

  it('a pick cached for the chat never makes it sendable: it waits for the Flow\'s AI, changed meanwhile in another chat', async () => {
    const { session, calls, data, once } = await openAiPick()
    await session.selectChat(B)
    await settle()
    session.selectProvider('sonnet') // B's pick (cached for B) and the Flow's AI
    await settle()
    await session.selectChat(A)
    await settle()
    expect(session.state.selectedProviderId).toBe('sonnet') // A opens on the Flow's AI
    session.selectProvider('opus') // changed in A: the Flow's AI is opus now
    await settle()
    expect(data.settings.providerId).toBe('opus')

    const read = deferred<ChatSettings>()
    once('fetchChatSettings', () => read.promise)
    await session.selectChat(B)
    await settle()
    expect(session.state.chatProviderStatus).toBe('loading')
    expect(await session.send('too early')).toBe(false)
    await session.invokeAi()
    expect(callsOf(calls, 'startChatRun')).toHaveLength(0)

    read.resolve({ ...data.settings, sourceAccessScope: SCOPE })
    await settle()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.providerOrigin).toBe('stored')
    expect(await session.send('go')).toBe(true)
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([B, 'opus', expect.any(String), 'stored', 'read_only'])
  })

  it('a Flow read sent before a pick was saved never brings the earlier AI back, also when the save answers first', async () => {
    const { session, calls, data, once, gateNext } = await openAiPick({ flowAi: 'sonnet' })
    expect(session.state.activeChatId).toBe(A)
    // A picks opus; the save lands slowly.
    const landed = deferred<void>()
    gateNext('saveChatSettings', landed.promise)
    session.selectProvider('opus')
    // B opens at once: the server answered its Flow read before the save landed (sonnet), the answer comes late.
    const read = deferred<ChatSettings>()
    once('fetchChatSettings', () => read.promise)
    await session.selectChat(B)
    await settle()
    expect(session.state.chatProviderStatus).toBe('loading')

    landed.resolve() // the save answers first ...
    await settle()
    expect(data.settings.providerId).toBe('opus')
    expect(session.state.chatProviderStatus).toBe('loading')
    read.resolve({ ...data.settings, providerId: 'sonnet', sourceAccessScope: SCOPE }) // ... then the older read
    await settle()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.providerOrigin).toBe('stored')
    expect(session.state.settings.providerId).toBe('opus')
    expect(await session.send('go')).toBe(true)
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([B, 'opus', expect.any(String), 'stored', 'read_only'])
    expect(callsOf(calls, 'startChatRun')).not.toContainEqual([B, 'sonnet', expect.any(String), expect.anything(), expect.anything()])
  })

  it('two picks in a row are saved one after the other, the newest last; the next draft sends on the newest', async () => {
    const { session, source, calls, data, gateNext } = await openAiPick()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    const first = deferred<void>()
    const second = deferred<void>()
    gateNext('saveChatSettings', first.promise)
    gateNext('saveChatSettings', second.promise)
    const savedPatches = () => pickSaves(calls).map(([patch]) => patch)

    session.selectProvider('sonnet')
    await settle()
    session.selectProvider('opus')
    await settle()
    // The newer pick waits for the earlier save: never two saves of the Flow's AI out at once.
    expect(savedPatches()).toEqual([{ provider_id: 'sonnet' }])
    first.resolve()
    await settle()
    expect(savedPatches()).toEqual([{ provider_id: 'sonnet' }, { provider_id: 'opus' }])
    expect(data.settings.providerId).toBe('sonnet') // the server took them in order; the newest is still out
    second.resolve()
    await settle()
    expect(data.settings.providerId).toBe('opus')
    expect(session.state.settings.providerId).toBe('opus')

    start.startNew()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('opus')
    expect(await start.send('hello')).toBe(true)
    await settle()
    expect(callsOf(calls, 'startChatRun').at(-1)).toEqual([expect.any(String), 'opus', expect.any(String), 'stored', 'read_only'])
  })

  it('of the picks made while a save of the Flow is out only the newest is sent, and the Flow ends on it', async () => {
    const { session, calls, data, gateNext } = await openAiPick()
    const first = deferred<void>()
    gateNext('saveChatSettings', first.promise)
    session.selectProvider('sonnet')
    session.selectProvider('opus')
    session.selectProvider('sonnet')
    first.resolve()
    await settle()
    const patches = pickSaves(calls).map(([patch]) => patch)
    expect(patches).toEqual([{ provider_id: 'sonnet' }, { provider_id: 'sonnet' }])
    expect(data.settings.providerId).toBe('sonnet')
    expect(session.state.settings.providerId).toBe('sonnet')
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  it('a failed read of the Flow\'s AI stops a chat with a cached pick too, and a retry reads it again', async () => {
    const { session, calls, once } = await openAiPick()
    await session.selectChat(B)
    await settle()
    session.selectProvider('sonnet')
    await settle()
    await session.selectChat(A)
    await settle()
    once('fetchChatSettings', () => Promise.reject(new Error('offline')))
    await session.selectChat(B)
    await settle()
    expect(session.state.chatProviderStatus).toBe('error')
    expect(session.state.chatProviderError).toContain('offline')
    expect(await session.send('x')).toBe(false)
    expect(callsOf(calls, 'postTurn')).toHaveLength(0)

    session.retryChatProvider()
    await settle()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  it('a failed read keeps sending stopped with the reason (never my default AI), and a retry reads it again', async () => {
    const { session, calls, once } = await openAiPick({ flowAi: 'sonnet' })
    once('fetchChatDocSettings', () => Promise.reject(new Error('offline')))
    await session.selectChat(B)
    await settle()
    expect(session.state.chatProviderStatus).toBe('error')
    expect(session.state.chatProviderError).toContain('offline')
    expect(await session.send('x')).toBe(false)
    expect(callsOf(calls, 'postTurn')).toHaveLength(0)

    session.retryChatProvider()
    await settle()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(await session.send('go')).toBe(true)
  })

  it('picking an AI by hand settles a chat whose read failed', async () => {
    const { session, calls, once } = await openAiPick()
    once('fetchChatDocSettings', () => Promise.reject(new Error('offline')))
    await session.selectChat(B)
    await settle()
    session.selectProvider('sonnet')
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(await session.send('go')).toBe(true)
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([B, 'sonnet', expect.any(String), 'user_pick', 'read_only'])
  })

  it('a server without per-chat settings (404) is a chat with nothing stored, not a failure', async () => {
    const { session, once } = await openAiPick()
    once('fetchChatDocSettings', () => Promise.reject(conversationRequestError(404, 'no route', 'not_found')))
    await session.selectChat(B)
    await settle()
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(session.state.selectedProviderId).toBe('opus')
  })

  it('the composer shows no line while the AI is checked, says when it could not be checked, and its retry reads it again', async () => {
    const { source, reads } = await openAiPick()
    const read = deferred<ChatDocSettings>()
    reads.doc = () => read.promise
    servePanelRoutes()
    const { wrapper } = await mountApp(ConversationPanel, {
      props: { projectId: 'p', groupId: 'p.m.0001', source },
      locale: 'ko',
    })
    await settle()
    await wrapper.find('[data-test="conv-input"]').setValue('hello')
    expect(wrapper.find('[data-test="conv-ai-pick-loading"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('이 채팅의 AI를 확인하는 중입니다')
    expect(wrapper.find('[data-test="conv-send"]').attributes('disabled')).toBeDefined()

    read.reject(new Error('offline'))
    await settle()
    const error = wrapper.find('[data-test="conv-ai-pick-error"]')
    expect(error.text()).toContain('이 채팅의 AI를 확인하지 못해 전송을 멈췄습니다')
    expect(error.text()).toContain('offline')
    expect(wrapper.find('[data-test="conv-send"]').attributes('disabled')).toBeDefined()

    reads.doc = async () => ({ ...EMPTY })
    await wrapper.find('[data-test="conv-ai-pick-retry"]').trigger('click')
    await settle()
    expect(wrapper.find('[data-test="conv-ai-pick-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="conv-send"]').attributes('disabled')).toBeUndefined()
  })
})
