import { describe, expect, it } from 'vitest'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { BASICS_CHAT_A, BASICS_CHAT_B, BASICS_SCOPE, runChangeActivity, sessionRig } from '@testkit/seed/features/conversation/sessionBasicsHarness'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

describe('scope and chat list', () => {
  it('opens the newest chat when the scope is set and loads its providers and settings', async () => {
    const { session, callsOf, countOf } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await settle()
    expect(callsOf('listChats')).toContainEqual([BASICS_SCOPE])
    expect(session.state.activeChatId).toBe(BASICS_CHAT_A)
    expect(session.state.turns.map((t) => t.seq)).toEqual([1, 2])
    expect(session.state.selectedProviderId).toBe('opus')
    expect(countOf('fetchChatSettings')).toBeGreaterThan(0)
  })

  it('drops the late answer of the previous chat when two chats are selected in a row', async () => {
    const { session, once } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    const late = deferred<unknown>()
    once('fetchTurns', () => late.promise)
    const slow = session.selectChat(BASICS_CHAT_B)
    const fast = session.selectChat(BASICS_CHAT_A)
    await fast
    late.resolve({ turns: [turn(9, 'user', 'late')], participants: [], myReadSeq: null, headSeq: 9, nextAfterSeq: null, prevBeforeSeq: null })
    await slow
    expect(session.state.activeChatId).toBe(BASICS_CHAT_A)
    expect(session.state.turns.map((t) => t.body)).toEqual(['look', 'done'])
  })

  it('clears the chats, the open chat and the timeline when the scope goes away', async () => {
    const { session } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    expect(session.state.chats).toHaveLength(2)
    await session.setScope(null)
    expect(session.state.chats).toEqual([])
    expect(session.state.activeChatId).toBeNull()
    expect(session.timeline.value).toEqual([])
  })
})

describe('timeline', () => {
  it('merges command requests and work changes into the message flow at their server anchors', async () => {
    const { session } = sessionRig({
      turns: { [BASICS_CHAT_A]: [turn(1, 'user', 'look'), turn(2, 'ai', 'fixture answer', null, { sourceRunId: 'c1' })] },
      activities: {
        [BASICS_CHAT_A]: [
          { kind: 'command', id: 'k1', createdAt: null, command: 'git diff', state: 'pending_approval', anchor: { seq: 2, position: 'before', state: 'reply' } },
          {
            kind: 'change',
            id: 'c1',
            runId: 'c1',
            createdAt: null,
            files: [{ path: 'a.ts', status: 'M', insertions: 3, deletions: 1 }],
            filesChanged: 1,
            insertions: 3,
            deletions: 1,
            anchor: { seq: 2, position: 'after', state: 'reply' },
          },
        ],
      },
    })
    await session.setScope(BASICS_SCOPE)
    await settle()
    expect(session.timeline.value.map((i) => i.key)).toEqual(['turn:1', 'command:k1', 'turn:2', 'change:c1'])
    await session.send('next')
    // The new message goes after the work change: the change flows up, it is not pinned.
    expect(session.timeline.value.map((i) => i.kind)).toEqual(['message', 'commands', 'message', 'change', 'message'])
  })

  it('shows an activity pushed into the session as the last timeline entry', async () => {
    const { session } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    session.pushActivity({ kind: 'status', id: 's', createdAt: '2026-10-06T09:00:00Z', tone: 'info', code: null, text: 'hello' })
    expect(session.timeline.value.at(-1)?.key).toBe('status:s')
  })
})

describe('change window lifetime', () => {
  it('keeps the window epoch when the same chat is selected again and advances it when the chat is left', async () => {
    const { session, countOf } = sessionRig({ activities: { [BASICS_CHAT_A]: [runChangeActivity] } })
    await session.setScope(BASICS_SCOPE)
    await settle()
    const epoch = session.state.changeWindowEpoch
    await session.selectChat(BASICS_CHAT_A)
    expect(session.state.changeWindowEpoch).toBe(epoch)
    await session.selectChat(BASICS_CHAT_B)
    expect(session.state.changeWindowEpoch).toBeGreaterThan(epoch)
    const next = session.state.changeWindowEpoch
    await session.selectChat(BASICS_CHAT_A)
    expect(session.state.changeWindowEpoch).toBeGreaterThan(next)
    expect(countOf('fetchRunFileDiff')).toBe(0)
    expect('fileDiff' in session.state).toBe(false)
  })

  it('advances the window epoch on a draft, on a scope change and on disposal', async () => {
    const { session } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await settle()
    const first = session.state.changeWindowEpoch
    session.startDraft()
    expect(session.state.changeWindowEpoch).toBeGreaterThan(first)
    await session.selectChat(BASICS_CHAT_A)
    const second = session.state.changeWindowEpoch
    await session.setScope(null)
    expect(session.state.changeWindowEpoch).toBeGreaterThan(second)
    const third = session.state.changeWindowEpoch
    session.dispose()
    expect(session.state.changeWindowEpoch).toBeGreaterThan(third)
  })
})
