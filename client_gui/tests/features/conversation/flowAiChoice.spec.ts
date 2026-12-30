import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ChatSettings } from '@/features/conversation/types'
import { conversationTurn, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { A, B, SCOPE, argsOf, setupFlowConversation } from '@testkit/seed/features/conversation/chatDocSettingsFixture'
import { settle } from '@testkit/time/settle'

describe('the Flow keeps one AI for all its chats', () => {
  it("opens every chat of the Flow on the Flow's AI, and a Flow without one on my default AI", async () => {
    const { session } = await setupFlowConversation({}, {}, 'sonnet')
    expect(session.state.activeChatId).toBe(A)
    expect(session.state.selectedProviderId).toBe('sonnet')
    await session.selectChat(B)
    await settle()
    expect(session.state.selectedProviderId).toBe('sonnet')
    const other = await setupFlowConversation()
    expect(other.session.state.selectedProviderId).toBe('opus')
  })

  it("a pick is saved for the Flow (not the chat) and the Flow's other chats open on it", async () => {
    const { session, calls, data } = await setupFlowConversation()
    session.selectProvider('sonnet')
    await settle()
    expect(argsOf(calls, 'saveChatSettings')).toContainEqual([{ provider_id: 'sonnet' }, SCOPE])
    expect(argsOf(calls, 'saveChatDocSettings')).toHaveLength(0)
    expect(data.settings.providerId).toBe('sonnet')
    await session.selectChat(B)
    await settle()
    expect(session.state.selectedProviderId).toBe('sonnet')
  })

  it("the run of a send uses the Flow's AI", async () => {
    const { session, calls } = await setupFlowConversation({}, {}, 'sonnet')
    await session.selectChat(B)
    await settle()
    expect(await session.send('go')).toBe(true)
    await settle()
    expect(argsOf(calls, 'startChatRun')).toContainEqual([B, 'sonnet', expect.any(String), 'stored', 'read_only'])
  })

  it('a stored AI that is no longer offered falls back to my default AI', async () => {
    const { session } = await setupFlowConversation({}, {}, 'ghost')
    expect(session.state.selectedProviderId).toBe('opus')
  })

  it("a new chat starts on the Flow's AI and stores the AI picked in its draft for the Flow", async () => {
    const { session, source, calls, data } = await setupFlowConversation()
    const start = createChatStart({ session, source, defaultTitle: () => '새 대화' })
    start.startNew()
    expect(session.state.selectedProviderId).toBe('opus')
    session.selectProvider('sonnet')
    const pickSaves = () => argsOf(calls, 'saveChatSettings').filter((args) => 'provider_id' in (args[0] as object)).length
    expect(pickSaves()).toBe(1) // stored as the Flow's AI at once, before the chat exists
    expect(await start.send('hello')).toBe(true)
    await settle()
    const chatId = session.state.activeChatId!
    expect(data.settings.providerId).toBe('sonnet')
    expect(argsOf(calls, 'saveChatSettings')).toContainEqual([{ provider_id: 'sonnet' }, SCOPE])
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(argsOf(calls, 'startChatRun')).toContainEqual([chatId, 'sonnet', expect.any(String), 'user_pick', 'read_only'])
    start.startNew()
    expect(session.state.selectedProviderId).toBe('sonnet') // the next draft opens on the Flow's AI
  })

  it('a source without per-chat settings keeps one AI selection for every chat', async () => {
    const fake = createConversationSourceFake({
      chats: [{ id: A, title: 'a', updatedAt: null }, { id: B, title: 'b', updatedAt: null }],
      turns: { [A]: [], [B]: [] },
    })
    const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
    await session.setScope(SCOPE)
    await settle()
    session.selectProvider('sonnet')
    await session.selectChat(B)
    await settle()
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.supportsChatDocSettings).toBe(false)
  })
})

describe("the execution limits are mine (/me/chat-settings), not the chat's", () => {
  it('saves them with the rest of the window in one /me/chat-settings PATCH', async () => {
    const { session, calls } = await setupFlowConversation()
    expect(await session.saveSettings({ send_action: 'none', timeout_seconds: 3600, card_followup_limit: 0 })).toBe(true)
    expect(argsOf(calls, 'saveChatSettings').at(-1)).toEqual([{ send_action: 'none', timeout_seconds: 3600, card_followup_limit: 0 }, SCOPE])
    expect(argsOf(calls, 'saveChatDocSettings')).toHaveLength(0)
    expect([session.state.settings.timeoutSeconds, session.state.settings.cardFollowupLimit]).toEqual([3600, 0])
  })

  it('a refused save keeps every value as it was', async () => {
    const { session, once } = await setupFlowConversation()
    once('saveChatSettings', async () => { throw new Error('nope') })
    expect(await session.saveSettings({ send_action: 'none', timeout_seconds: 3600 })).toBe(false)
    expect(session.state.settings.timeoutSeconds).toBeNull()
    expect(session.state.settings.sendAction).toBe('invoke_ai')
    expect(session.state.savingSettings).toBe(false)
  })

  it('every chat shows the same values', async () => {
    const { session, calls } = await setupFlowConversation()
    expect(await session.saveSettings({ command_timeout_seconds: 60 })).toBe(true)
    await session.selectChat(B)
    await settle()
    expect(session.state.settings.commandTimeoutSeconds).toBe(60)
    expect(argsOf(calls, 'fetchChatSettings').at(-1)).toEqual([SCOPE, B])
  })

  it('a chat read sent before a ⚙ save landed never undoes the saved limits', async () => {
    const { session, data, once } = await setupFlowConversation()
    expect(await session.saveSettings({ timeout_seconds: 60 })).toBe(true)
    // B opens; its read was answered by the server before the next save landed (60), the answer comes late.
    let answer!: (settings: ChatSettings) => void
    once('fetchChatSettings', () => new Promise<ChatSettings>((resolve) => { answer = resolve }))
    await session.selectChat(B)
    await settle()
    const stale: ChatSettings = { ...data.settings, timeoutSeconds: 60, sourceAccessScope: SCOPE }
    expect(await session.saveSettings({ timeout_seconds: 120 })).toBe(true)
    expect(session.state.settings.timeoutSeconds).toBe(120)
    answer(stale)
    await settle()
    // The run uses 120 (the server's value) and the ⚙ window shows 120 too.
    expect(data.settings.timeoutSeconds).toBe(120)
    expect(session.state.settings.timeoutSeconds).toBe(120)
    expect(session.state.chatProviderStatus).toBe('ready')
    // A read sent after the save shows the server's values as they are.
    data.settings.cardFollowupLimit = 2
    await session.selectChat(A)
    await settle()
    expect([session.state.settings.timeoutSeconds, session.state.settings.cardFollowupLimit]).toEqual([120, 2])
  })
})
