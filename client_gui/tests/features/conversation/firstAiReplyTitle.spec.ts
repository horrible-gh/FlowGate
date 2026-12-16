import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import { conversationRequestError, conversationTurn, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const CHAT = 'p.m.0001.0002-CH'

async function setup() {
  const fake = createConversationSourceFake({
    chats: [{ id: CHAT, title: '새 대화', updatedAt: null }],
    turns: { [CHAT]: [conversationTurn(1, 'user', '로그인 오류 수정')] },
  })
  fake.once('autoTitleChat', async () => { throw conversationRequestError(409, 'no AI reply yet', 'conversation_auto_title_no_message') })
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => '새 대화' })
  await session.setScope(SCOPE)
  await settle()
  return { ...fake, session, start }
}

describe('first AI reply title', () => {
  it('recovers an unflagged default chat when the first AI reply appears', async () => {
    const x = await setup()
    expect(x.calls.filter((call) => call.method === 'autoTitleChat')).toHaveLength(0)
    x.data.turns[CHAT].push(conversationTurn(2, 'ai', '수정합니다'))
    x.session.startDraft()
    await x.session.selectChat(CHAT)
    await settle()
    expect(x.calls.find((call) => call.method === 'autoTitleChat')?.args).toEqual([CHAT, 'opus'])
  })

  it('refreshes only this Flow after commit and reads again after reconnect', async () => {
    // The project stream is faked before the chat subscribes to it, so its first open is the chat's first connect.
    const stream = projectEventFrames()
    const x = await setup()
    stream.open()
    await settle()
    expect(stream.listened(stream.connections()[0]!, 'group_view_refresh')).toBeGreaterThan(0)
    const before = x.calls.filter((call) => call.method === 'listChats').length
    stream.emit('group_view_refresh', { groupId: 'other', payload: { reason: 'first_names' } })
    await settle()
    expect(x.calls.filter((call) => call.method === 'listChats')).toHaveLength(before)
    stream.emit('group_view_refresh', { groupId: SCOPE.groupId, payload: { reason: 'first_names' } })
    await settle()
    expect(x.calls.filter((call) => call.method === 'listChats')).toHaveLength(before + 1)
    stream.reconnect()
    await settle()
    expect(x.calls.filter((call) => call.method === 'listChats')).toHaveLength(before + 2)
    x.session.dispose()
  })
})
