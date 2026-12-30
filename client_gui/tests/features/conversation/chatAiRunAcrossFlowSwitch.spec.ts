import { describe, expect, it } from 'vitest'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import { A1, FLOW_A, FLOW_B, expectFlowBUntouched, setupFlowSwitch } from '@testkit/seed/features/conversation/flowSwitchServer'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The send-time AI run follows the message, not the screen: the action is the one of the message's own Flow, read when
// send was pressed, and an AI run starts for the chat the message went to even after the screen moved on. A mention copy
// is not run once the screen moved on.

describe('the send-time AI run follows the message, not the screen', () => {
  it('an open chat moved to Flow B before the send is accepted still runs the AI on A1, leaves Flow B untouched, and shows back in Flow A', async () => {
    const x = await setupFlowSwitch({ aChats: true, sendActions: { a: 'invoke_ai', b: 'none' } })
    const answer = deferred()
    x.steps.push({ gate: answer.promise })
    const sending = x.start.send('AI 불러줘')
    await x.session.setScope(FLOW_B)
    await settle()
    answer.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(x.argsOf('startChatRun')).toHaveLength(1)
    expect(x.argsOf('startChatRun')).toContainEqual([A1, 'opus', expect.any(String), expect.any(String), 'read_only'])
    expectFlowBUntouched(x)
    expect(x.session.state.runId).toBeNull()
    expect(x.session.state.notice).toBeNull()

    x.data.activeRun = 'run-1'
    await x.session.setScope(FLOW_A)
    await settle()
    expect(x.session.state.activeChatId).toBe(A1)
    expect(x.argsOf('fetchRun')).toContainEqual(['run-1'])
    expect(x.argsOf('startChatRun')).toHaveLength(1)
  })

  it.each([
    { when: 'an edit-once goes on in it', own: { sourceAccessMode: 'edit_once' }, carried: 'edit_once' },
    { when: 'a chosen mode waits for its running call', own: { sourceAccessMode: 'read_only', sourceAccessNextMode: 'edit' }, carried: 'edit' },
  ] as const)('a chat left for Flow B while its mode is read again carries its own mode: $when', async ({ own, carried }) => {
    const x = await setupFlowSwitch({ aChats: true, sendActions: { a: 'invoke_ai', b: 'none' } })
    const answer = x.source.fetchChatSettings
    x.source.fetchChatSettings = async (scope, chatId) => ({ ...await answer(scope, chatId), ...(chatId === A1 ? own : {}) })
    const reading = deferred()
    x.once('fetchChatSettings', async () => { await reading.promise; throw conversationRequestError(503, 'left') })
    const refreshing = x.session.refreshSourceMode()
    const posted = deferred()
    x.steps.push({ gate: posted.promise })
    const sending = x.start.send('go on')
    await x.session.setScope(FLOW_B)
    await settle()
    reading.resolve()
    await refreshing
    posted.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(x.argsOf('startChatRun')).toEqual([[A1, 'opus', expect.any(String), expect.any(String), carried]])
    expectFlowBUntouched(x)
    expect(x.session.state.settings.sourceAccessMode).toBe('read_only')
  })

  it('the action is the one of the Flow the message was sent in, not of the Flow shown when it was accepted', async () => {
    const x = await setupFlowSwitch({ aChats: true, sendActions: { a: 'none', b: 'invoke_ai' } })
    const answer = deferred()
    x.steps.push({ gate: answer.promise })
    const sending = x.start.send('AI 없이')
    await x.session.setScope(FLOW_B)
    await settle()
    expect(x.session.state.settings.sendAction).toBe('invoke_ai')
    answer.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(x.argsOf('startChatRun')).toHaveLength(0)
    expectFlowBUntouched(x)
  })

  it('a new chat moved during the create has its first message sent and the AI run on the chat made in Flow A', async () => {
    const x = await setupFlowSwitch({ sendActions: { a: 'invoke_ai', b: 'none' } })
    const create = deferred()
    x.creates.push(create.promise)
    const sending = x.start.send('첫 메시지')
    await settle()
    await x.session.setScope(FLOW_B)
    await settle()
    create.resolve()
    expect(await sending).toBe(true)
    await settle()
    const made = x.chatsOf[FLOW_A.groupId][0].id
    expect(x.bodies(made)).toEqual(['첫 메시지'])
    expect(x.argsOf('startChatRun')).toHaveLength(1)
    expect(x.argsOf('startChatRun')).toContainEqual([made, 'opus', expect.any(String), expect.any(String), 'read_only'])
    expectFlowBUntouched(x)
    expect(x.session.state.runId).toBeNull()
  })

  it('an off-screen AI start that is refused is recorded for A1, not shown on Flow B', async () => {
    const x = await setupFlowSwitch({ aChats: true, sendActions: { a: 'invoke_ai', b: 'none' } })
    x.once('startChatRun', async () => { throw conversationRequestError(500, 'start refused') })
    const answer = deferred()
    x.steps.push({ gate: answer.promise })
    const sending = x.start.send('AI 실패')
    await x.session.setScope(FLOW_B)
    await settle()
    answer.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(x.argsOf('recordChatError')).toContainEqual([A1, expect.objectContaining({ code: 'invoke_failed' })])
    expectFlowBUntouched(x)
    expect(x.session.state.activities.filter((a) => a.kind === 'status' && a.code === 'invoke_failed')).toEqual([])
    expect(x.session.state.notice).toBeNull()
  })

  it('a mention copy is not run once the screen moved on', async () => {
    const x = await setupFlowSwitch({ aChats: true, sendActions: { a: 'copy_mention', b: 'none' } })
    const answer = deferred()
    x.steps.push({ gate: answer.promise })
    const sending = x.start.send('멘션')
    await x.session.setScope(FLOW_B)
    await settle()
    answer.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(x.argsOf('issueChatMention')).toHaveLength(0)
    expect(x.argsOf('startChatRun')).toHaveLength(0)
    expectFlowBUntouched(x)
  })
})
