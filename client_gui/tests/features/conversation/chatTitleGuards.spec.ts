import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ChatSummary } from '@/features/conversation/types'
import { type ConversationFakeData, conversationRequestError, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0003-CH'
type Fake = ReturnType<typeof createConversationSourceFake>
const countOf = (fake: Fake, method: string) => fake.calls.filter((call) => call.method === method).length
const marker = (state: 'owed' | 'claimed' | 'done' | 'manual' | 'failed') => ({ state, provisionalTitle: 'New chat' })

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


describe('title answers that must not be trusted or repeated', () => {
  it.each(['claimed', 'done', 'manual', 'failed'] as const)('not_owed is read as %s, never assumed successful', async (state) => {
    const x = restored()
    x.once('autoTitleChat', async () => {
      x.data.chats[0].autoTitle = marker(state)
      if (state === 'done') x.data.chats[0].title = 'another client title'
      throw conversationRequestError(409, 'not owed', 'conversation_auto_title_not_owed')
    })
    await x.open(); await x.start.send('another accepted turn'); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(x.session.activeChat.value?.autoTitle?.state).toBe(state)
    if (state === 'done') expect(x.session.activeChat.value?.title).toBe('another client title')
    x.session.dispose()
  })

  it.each(['conversation_auto_title_failed', 'conversation_title_changed', 'conversation_group_disposed'])('%s is terminal across send/provider changes', async (code) => {
    const x = restored()
    x.once('autoTitleChat', async () => { throw conversationRequestError(code.includes('failed') ? 502 : 409, code, code) })
    await x.open(); await x.start.send('later'); x.session.selectProvider('sonnet'); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    x.session.dispose()
  })

  it.each([{ id: '', title: 'wrong' }, { id: B, title: 'wrong' }, { id: A, title: '  ' }])('refuses malformed success %j', async (saved) => {
    const x = restored()
    x.once('autoTitleChat', async () => ({ ...saved, updatedAt: null }))
    await x.open()
    expect(x.session.activeChat.value?.title).toBe('New chat')
    expect(x.session.activeChat.value?.autoTitle?.state).toBe('owed')
    expect(countOf(x, 'listChats')).toBe(2)
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    x.session.dispose()
  })

  it('manual rename back to provisional wins over a delayed successful title response', async () => {
    const x = restored()
    let answer!: (value: unknown) => void
    x.once('autoTitleChat', () => new Promise((resolve) => { answer = resolve }))
    await x.open()
    await x.start.rename('manual title'); await x.start.rename('New chat')
    answer({ id: A, title: 'late automatic title', updatedAt: null }); await settle()
    expect(x.session.activeChat.value).toMatchObject({ title: 'New chat', autoTitle: marker('manual') })
    await x.start.send('later'); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    x.session.dispose()
  })

  it('an older list cannot roll back done or manual after an accepted title write', async () => {
    const x = restored('done')
    await x.open()
    let answer!: (value: unknown) => void
    const stale = structuredClone(x.data.chats)
    x.once('listChats', () => new Promise((resolve) => { answer = resolve }))
    const pending = x.session.reloadChats()
    await x.start.rename('manual winner')
    answer(stale); await pending
    expect(x.session.activeChat.value).toMatchObject({ title: 'manual winner', autoTitle: marker('manual') })
    x.session.dispose()
  })

  it('multiple chats receive reversed title answers by id; draft and active header are independent', async () => {
    const answers = new Map<string, (value: ChatSummary) => void>()
    const fake = createConversationSourceFake({}, {
      autoTitleChat: (id: string) => new Promise<ChatSummary>((resolve) => { answers.set(id, resolve) }),
    })
    const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
    const start = createChatStart({ session, source: fake.source, defaultTitle: () => 'New chat' })
    await session.setScope(SCOPE)
    await start.send('first'); await settle(); const first = session.state.activeChatId!
    start.startNew(); await start.send('second'); await settle(); const second = session.state.activeChatId!
    answers.get(second)!({ id: second, title: 'Second saved title', updatedAt: null }); await settle()
    answers.get(first)!({ id: first, title: 'First saved title', updatedAt: null }); await settle()
    expect(session.activeChat.value?.title).toBe('Second saved title')
    expect(session.state.chats.find((chat) => chat.id === first)?.title).toBe('First saved title')
    expect(countOf(fake, 'autoTitleChat')).toBe(2)
    session.dispose()
  })

  it('in-flight lock spans provider wait, repeated sends and reloads', async () => {
    const x = restored()
    let answer!: (value: unknown) => void
    x.once('autoTitleChat', () => new Promise((resolve) => { answer = resolve }))
    await x.open(); await x.start.send('second'); x.session.selectProvider('sonnet'); await x.session.reloadChats(); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    answer({ id: A, title: 'one title' }); await settle()
    expect(x.session.activeChat.value?.title).toBe('one title')
    x.session.dispose()
  })

  it('dispose rejects late results and stops title watchers', async () => {
    const x = restored()
    let answer!: (value: unknown) => void
    x.once('autoTitleChat', () => new Promise((resolve) => { answer = resolve }))
    await x.open(); x.session.dispose()
    answer({ id: A, title: 'late title' }); await settle()
    expect(x.session.activeChat.value?.title).toBe('New chat')
    expect(countOf(x, 'autoTitleChat')).toBe(1)
  })

  it('an old provider wait cannot lock out a ready reentered project', async () => {
    const x = restored()
    let release!: (value: unknown) => void
    x.once('listProviders', () => new Promise((resolve) => { release = resolve }))
    await x.open()
    x.once('listChats', async () => [])
    await x.session.setScope({ projectId: 'other', groupId: 'other.m.0001' })
    await x.session.setScope(SCOPE); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    expect(x.calls.find((call) => call.method === 'autoTitleChat')?.args).toEqual([A, 'opus'])
    release({ providers: [{ id: 'old', name: 'old' }], defaultProviderId: 'old' }); await settle()
    expect(x.session.state.selectedProviderId).toBe('opus')
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    x.session.dispose()
  })

  it('scope reentry during title HTTP restores the eventual server title without another call', async () => {
    const x = restored()
    let finish!: () => void
    x.once('autoTitleChat', () => new Promise((resolve) => {
      finish = () => {
        // The server commits the title before its delayed HTTP response reaches the client.
        x.data.chats[0].title = 'AI: stored synthetic input'
        x.data.chats[0].autoTitle = marker('done')
        resolve({ ...x.data.chats[0] })
      }
    }))
    await x.open()
    x.once('listChats', async () => [])
    await x.session.setScope({ projectId: 'other', groupId: 'other.m.0001' })
    await x.session.setScope(SCOPE); await settle()
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    finish(); await settle()
    expect(x.session.activeChat.value?.title).toBe('AI: stored synthetic input')
    expect(countOf(x, 'autoTitleChat')).toBe(1)
    x.session.dispose()
  })
})
