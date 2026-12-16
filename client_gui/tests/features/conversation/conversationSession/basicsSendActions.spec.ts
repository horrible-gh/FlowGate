import { describe, expect, it } from 'vitest'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { BASICS_CHAT_A, BASICS_CHAT_B, BASICS_SCOPE, neverSleep, sessionRig, settingsWith } from '@testkit/seed/features/conversation/sessionBasicsHarness'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const AI_CALL = [BASICS_CHAT_A, 'opus', expect.any(String), expect.any(String), 'read_only']

describe('the send action after an accepted message', () => {
  it('copies the mention or starts the AI run after an accepted send, as the setting says', async () => {
    const copy = sessionRig({ settings: settingsWith('copy_mention') })
    await copy.session.setScope(BASICS_SCOPE)
    await settle()
    await copy.session.send('a')
    expect(copy.copies()).toBe(1)

    const invoke = sessionRig({ settings: settingsWith('invoke_ai') })
    await invoke.session.setScope(BASICS_SCOPE)
    await settle()
    await invoke.session.send('a')
    await settle()
    expect(invoke.callsOf('startChatRun')).toContainEqual(AI_CALL)
  })

  it('drops the mention copy when the chat changed before the send was accepted', async () => {
    const { session, callsOf, once, copies } = sessionRig({ settings: settingsWith('copy_mention') })
    await session.setScope(BASICS_SCOPE)
    await settle()
    const accepted = deferred<unknown>()
    once('postTurn', () => accepted.promise)
    const sending = session.send('a')
    await session.selectChat(BASICS_CHAT_B)
    accepted.resolve({ turn: turn(3, 'user', 'a'), headSeq: 3 })
    expect(await sending).toBe(true)
    await settle()
    expect(callsOf('postTurn')).toContainEqual([BASICS_CHAT_A, expect.objectContaining({ body: 'a' })])
    // A clipboard act of a screen the user already left: not run.
    expect(copies()).toBe(0)
    expect(callsOf('startChatRun')).toHaveLength(0)
    expect(session.state.turns.map((t) => t.body)).toEqual(['other chat'])
  })

  it('starts the AI run for the chat the message went to after a chat switch and never in the open one', async () => {
    const { session, callsOf, once } = sessionRig({ settings: settingsWith('invoke_ai') }, { sleep: neverSleep })
    await session.setScope(BASICS_SCOPE)
    await settle()
    const accepted = deferred<unknown>()
    once('postTurn', () => accepted.promise)
    const sending = session.send('a')
    await session.selectChat(BASICS_CHAT_B)
    accepted.resolve({ turn: turn(3, 'user', 'a'), headSeq: 3 })
    expect(await sending).toBe(true)
    await settle()
    expect(callsOf('startChatRun')).toHaveLength(1)
    expect(callsOf('startChatRun')).toContainEqual(AI_CALL)
    // Chat B, open now, shows no run of it.
    expect(session.state.activeChatId).toBe(BASICS_CHAT_B)
    expect(session.state.runId).toBeNull()
    expect(session.state.turns.map((t) => t.body)).toEqual(['other chat'])
  })

  it('runs the send action once after an accepted retry and not after the failed try', async () => {
    const copy = sessionRig({ settings: settingsWith('copy_mention') })
    await copy.session.setScope(BASICS_SCOPE)
    await settle()
    copy.failNext('postTurn', conversationRequestError(422, 'bad'))
    expect(await copy.session.send('a')).toBe(false)
    expect(copy.copies()).toBe(0)
    expect(await copy.session.retry(copy.session.state.pending[0].localId)).toBe(true)
    expect(copy.copies()).toBe(1)

    const invoke = sessionRig({ settings: settingsWith('invoke_ai') })
    await invoke.session.setScope(BASICS_SCOPE)
    await settle()
    invoke.failNext('postTurn', conversationRequestError(422, 'bad'))
    expect(await invoke.session.send('a')).toBe(false)
    expect(invoke.callsOf('startChatRun')).toHaveLength(0)
    expect(await invoke.session.retry(invoke.session.state.pending[0].localId)).toBe(true)
    await settle()
    expect(invoke.callsOf('startChatRun')).toHaveLength(1)
    expect(invoke.callsOf('startChatRun')).toContainEqual(AI_CALL)
  })

  it('drops the retry send action when the chat changed before the retry was accepted', async () => {
    const { session, once, failNext, copies } = sessionRig({ settings: settingsWith('copy_mention') })
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('postTurn', conversationRequestError(422, 'bad'))
    await session.send('a')
    const accepted = deferred<unknown>()
    once('postTurn', () => accepted.promise)
    const retrying = session.retry(session.state.pending[0].localId)
    await session.selectChat(BASICS_CHAT_B)
    accepted.resolve({ turn: turn(3, 'user', 'a'), headSeq: 3 })
    expect(await retrying).toBe(true)
    expect(copies()).toBe(0)
  })
})

describe('reporting the read position', () => {
  it('reports read positions forward only', async () => {
    const { session, countOf } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await session.reportRead(2)
    await session.reportRead(1)
    expect(countOf('markRead')).toBe(1)
    expect(session.state.readSeq).toBe(2)
  })

  it('keeps the reported read position per chat', async () => {
    const { session, callsOf } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await session.reportRead(2)
    await session.selectChat(BASICS_CHAT_B)
    // Seq 1 of chat B is not held back by seq 2 already reported for chat A.
    await session.reportRead(1)
    expect(callsOf('markRead').at(-1)).toEqual([BASICS_CHAT_B, 1])
    expect(session.state.readSeq).toBe(1)
  })

  it('drops a read answer that comes back after a chat switch', async () => {
    const { session, callsOf, once } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    const answer = deferred<number>()
    once('markRead', () => answer.promise)
    const late = session.reportRead(2)
    await session.selectChat(BASICS_CHAT_B)
    answer.resolve(2)
    await late
    expect(session.state.activeChatId).toBe(BASICS_CHAT_B)
    expect(session.state.readSeq).toBe(0)
    await session.reportRead(1)
    expect(callsOf('markRead').at(-1)).toEqual([BASICS_CHAT_B, 1])
  })
})
