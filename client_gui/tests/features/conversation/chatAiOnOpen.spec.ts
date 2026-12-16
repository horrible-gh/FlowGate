import { describe, expect, it } from 'vitest'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'
import { B, SCOPE, A, callsOf, openAiPick } from '@testkit/seed/features/conversation/chatAiPickFixture'

describe('a chat with no stored AI opens on the AI that last answered in it', () => {
  const answeredBy = (key: string, name: string) => [
    conversationTurn(1, 'user', 'q'),
    conversationTurn(2, 'ai', 'a', null, { participantKey: key, displayName: name }),
    conversationTurn(3, 'user', 'more'),
  ]

  it('takes that AI (not my default) and says so on the AI call', async () => {
    const { session, calls } = await openAiPick({ turnsB: answeredBy('provider:sonnet', 'Sonnet 5') })
    await session.selectChat(B)
    await settle()
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.state.providerOrigin).toBe('last_answered')
    expect(session.state.notice).toBeNull()
    expect(await session.send('go')).toBe(true)
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([B, 'sonnet', expect.any(String), 'last_answered', 'read_only'])
  })

  it('falls back to my default only when that AI is gone, and says which AI it was', async () => {
    const { session } = await openAiPick({ turnsB: answeredBy('provider:ghost', 'Ghost AI') })
    await session.selectChat(B)
    await settle()
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.providerOrigin).toBe('default_fallback')
    expect(session.state.notice).toMatchObject({ code: 'chat_ai_fallback', detail: 'Ghost AI' })
  })

  it('a stored AI that is gone falls back to my default with the same notice', async () => {
    const { session } = await openAiPick({ flowAi: 'ghost' })
    await session.selectChat(B)
    await settle()
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.notice).toMatchObject({ code: 'chat_ai_fallback', detail: 'ghost' })
  })

  it('a chat nobody answered yet opens on my default AI without a notice', async () => {
    const { session } = await openAiPick()
    await session.selectChat(B)
    await settle()
    expect(session.state.selectedProviderId).toBe('opus')
    expect(session.state.notice).toBeNull()
  })
})

describe('the Flow blinking away (scope null) and back', () => {
  it('reopens the chat that was open, on its AI, not the newest chat on my default AI', async () => {
    const { session, calls } = await openAiPick()
    await session.selectChat(B)
    await settle()
    session.selectProvider('sonnet')
    await session.setScope(null)
    await session.setScope(SCOPE)
    await settle()
    expect(session.state.activeChatId).toBe(B)
    expect(session.state.selectedProviderId).toBe('sonnet')
    expect(session.state.chatProviderStatus).toBe('ready')
    expect(await session.send('go')).toBe(true)
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([B, 'sonnet', expect.any(String), 'user_pick', 'read_only'])
  })

  it('another Flow in between opens the newest chat as before', async () => {
    const { session } = await openAiPick()
    await session.selectChat(B)
    await settle()
    await session.setScope(null)
    await session.setScope({ projectId: 'p', groupId: 'p.m.0002' })
    await session.setScope(SCOPE)
    await settle()
    expect(session.state.activeChatId).toBe(A)
  })
})
