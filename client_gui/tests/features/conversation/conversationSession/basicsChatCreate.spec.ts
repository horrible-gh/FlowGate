import { describe, expect, it } from 'vitest'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import { BASICS_CHAT_A, BASICS_CHAT_B, BASICS_SCOPE, basicsSleep, sessionRig } from '@testkit/seed/features/conversation/sessionBasicsHarness'
import { settle } from '@testkit/time/settle'

describe('renaming and creating a chat', () => {
  it('renames the active chat with the trimmed title and keeps the old title when the rename fails', async () => {
    const { session, callsOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    expect(await session.renameActiveChat('  Renamed  ')).toBe(true)
    expect(callsOf('renameChat')).toContainEqual([BASICS_CHAT_A, 'Renamed'])
    expect(session.activeChat.value?.title).toBe('Renamed')
    failNext('renameChat', conversationRequestError(403, 'no permission'))
    expect(await session.renameActiveChat('Other')).toBe(false)
    expect(session.activeChat.value?.title).toBe('Renamed')
    expect(session.state.notice).toMatchObject({ tone: 'danger', code: 'rename_failed', detail: 'no permission' })
  })

  it('creates a chat, puts it first and opens it', async () => {
    const { session, callsOf } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    expect(await session.createChat('New talk')).toBe(true)
    expect(callsOf('createChat')).toContainEqual([BASICS_SCOPE, 'New talk', { clientRequestId: expect.any(String) }])
    expect(session.state.chats[0].title).toBe('New talk')
    expect(session.state.activeChatId).toBe(session.state.chats[0].id)
    expect(session.state.turns).toEqual([])
  })

  it('reports a refused new chat inline and keeps the open chat', async () => {
    const { session, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    failNext('createChat', conversationRequestError(409, 'Current next step is T. Requested type: CH'))
    expect(await session.createChat('x')).toBe(false)
    expect(session.state.notice).toMatchObject({ code: 'create_failed', detail: 'Current next step is T. Requested type: CH' })
    expect(session.state.activeChatId).toBe(BASICS_CHAT_A)
  })
})

describe('new chat recovery', () => {
  it('adds nothing before the server answers, then reloads the list and opens the new chat', async () => {
    const { session, countOf, holdNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await settle()
    const held = holdNext('createChat')
    const listReads = countOf('listChats')
    const done = session.createChat('New talk')
    expect(session.state.creatingChat).toBe(true)
    expect(session.state.chats.map((c) => c.title)).toEqual(['Auth bug', 'Git conflict'])
    held.release()
    expect(await done).toBe(true)
    expect(countOf('listChats')).toBe(listReads + 1)
    expect(session.state.chats[0].title).toBe('New talk')
    expect(session.state.activeChatId).toBe(session.state.chats[0].id)
    expect(session.state.creatingChat).toBe(false)
  })

  it('still opens the new chat when the list read after the creation fails', async () => {
    const { session, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('listChats', conversationRequestError(500, 'down'))
    expect(await session.createChat('New talk')).toBe(true)
    expect(session.state.activeChatId).toBe(session.state.chats[0].id)
    expect(session.state.chats[0].title).toBe('New talk')
  })

  const refusals = [
    { name: 'a 403 refusal', error: conversationRequestError(403, 'Forbidden'), code: 'create_forbidden' },
    { name: 'a 409 disposed group', error: conversationRequestError(409, 'disposed', 'conversation_group_disposed'), code: 'create_group_disposed' },
    { name: 'a 409 failed number reservation', error: conversationRequestError(409, 'retry', 'conversation_number_reservation_failed'), code: 'create_failed' },
    { name: 'a 422 invalid request', error: conversationRequestError(422, 'bad title', 'conversation_invalid_request'), code: 'create_failed' },
    { name: 'a network error', error: new Error('Network Error'), code: 'create_failed' },
  ]

  it.each(refusals)('keeps the open chat, says why and does not retry after $name', async ({ error, code }) => {
    const { session, countOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('createChat', error)
    expect(await session.createChat('x')).toBe(false)
    expect(session.state.notice).toMatchObject({ code })
    expect(session.state.activeChatId).toBe(BASICS_CHAT_A)
    expect(session.state.chats.map((c) => c.id)).toEqual([BASICS_CHAT_A, BASICS_CHAT_B])
    expect(countOf('createChat')).toBe(1)
    expect(session.state.creatingChat).toBe(false)
  })

  it('creates a chat while an AI run is in flight', async () => {
    const clock = basicsSleep()
    const { session, callsOf, answerNext } = sessionRig({ runs: { 'run-1': ['running'] } }, { sleep: clock.sleep })
    answerNext('startChatRun', 'run-1')
    await session.setScope(BASICS_SCOPE)
    await settle()
    await session.invokeAi()
    expect(session.running.value).toBe(true)
    expect(await session.createChat('Side talk')).toBe(true)
    expect(callsOf('createChat')).toContainEqual([BASICS_SCOPE, 'Side talk', { clientRequestId: expect.any(String) }])
    expect(session.state.chats[0].title).toBe('Side talk')
  })
})
