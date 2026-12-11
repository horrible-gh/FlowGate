import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { RUN_POLL_MS } from '@/features/conversation/conversationSession'
import { readFollowUps } from '@/features/conversation/followUps'
import type { AiRunState } from '@/features/conversation/types'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import {
  errorLines, FU_CHAT_A, FU_CHAT_B, FU_SCOPE, flowTick, followUpRig, openScope, statusLine, waitingSeqs,
} from '@testkit/seed/features/conversation/followUpRig'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// A chat's call that the server refuses because a card holds the Flow waits for the Flow and answers by itself; no error
// is shown. [중지] gives up the wait only.
const locked = () => new ConversationRequestError('locked', 409, 'graph_run_locked')

/** A chat open on the Flow, with the Flow's run status read from `flow`; no AI run is going on. */
function flowRig(flow: { value: string | null } = { value: 'running' }, init: Parameters<typeof followUpRig>[0] = {}) {
  const rig = followUpRig({
    activeRun: null,
    runs: {},
    settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai', sourceAccessMode: 'edit' },
    ...init,
  }, { fetchFlowRunStatus: async () => flow.value })
  return { ...rig, flowStatus: flow }
}

let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  localStorage.clear()
})

describe('an edit chat while a card runs waits and answers by itself', () => {
  it('409 graph_run_locked: no error, «Reply after card finishes», then one call once the Flow run is over', async () => {
    const { session, countOf, callsOf, failNext, flowStatus } = flowRig()
    await openScope(session)
    failNext('startChatRun', locked())

    expect(await session.send('add the run steps to README')).toBe(true)
    await settle(6)
    expect(countOf('startChatRun')).toBe(1)
    // not an error: no notice, no recorded chat error (the source_locked line of before).
    expect(session.state.notice).toBeNull()
    expect(countOf('recordChatError')).toBe(0)
    expect(errorLines(session)).toEqual([])
    expect(session.state.runId).toBeNull()
    expect(session.followUp.value).toMatchObject({ chatId: FU_CHAT_A, reason: 'flow_run', waitingSeqs: [101], count: 1 })
    const line = statusLine(session, 'follow_up_flow_waiting')
    expect(line && line.kind === 'status' ? line.activity : null).toMatchObject({ code: 'follow_up_flow_waiting', text: '1' })
    expect(statusLine(session, 'follow_up_waiting')).toBeUndefined()
    expect(waitingSeqs(session)).toEqual([101])
    expect(session.flowRunning.value).toBe(true)

    // the Flow still runs, then pauses: the call keeps waiting (no new start).
    await flowTick(clock)
    expect(callsOf('fetchFlowRunStatus')).toContainEqual([FU_SCOPE.groupId])
    flowStatus.value = 'paused'
    await flowTick(clock)
    flowStatus.value = 'stopping'
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(1)
    expect(session.followUp.value?.reason).toBe('flow_run')

    // the run is over: one call, on the message's AI; the line and 「대기」 go.
    flowStatus.value = 'idle'
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
    expect(callsOf('startChatRun')[1][0]).toBe(FU_CHAT_A)
    expect(callsOf('startChatRun')[1][1]).toBe('opus')
    expect(session.state.runId).toBe('run-1')
    expect(session.followUp.value).toBeNull()
    expect(statusLine(session, 'follow_up_flow_waiting')).toBeUndefined()
    expect(waitingSeqs(session)).toEqual([])
    expect(session.flowRunning.value).toBe(false)
    // called for once: after that run nothing is called again.
    await flowTick(clock)
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
  })

  it('several messages while it waits: they join the wait and one call answers them (no start per message)', async () => {
    const { session, countOf, callsOf, failNext, flowStatus } = flowRig()
    await openScope(session)
    failNext('startChatRun', locked())
    expect(await session.send('one')).toBe(true)
    await settle(6)
    expect(await session.send('two')).toBe(true)
    session.selectProvider('sonnet')
    expect(await session.send('three')).toBe(true)
    await settle(6)
    expect(countOf('startChatRun')).toBe(1)
    expect(session.followUp.value).toMatchObject({ reason: 'flow_run', waitingSeqs: [101, 102, 103], count: 3 })

    flowStatus.value = null
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
    // on the AI of the latest message.
    expect(callsOf('startChatRun')[1][1]).toBe('sonnet')
    expect(session.followUp.value).toBeNull()
  })

  it('refused again when it tries (the next card took the Flow): it waits on, no error, then answers', async () => {
    const { session, countOf, failNext, flowStatus } = flowRig()
    await openScope(session)
    failNext('startChatRun', locked())
    failNext('startChatRun', locked())
    expect(await session.send('change the button')).toBe(true)
    await settle(6)

    flowStatus.value = 'idle'
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
    expect(session.followUp.value?.reason).toBe('flow_run')
    expect(errorLines(session)).toEqual([])
    expect(session.state.notice).toBeNull()

    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(3)
    expect(session.state.runId).toBe('run-1')
    expect(session.followUp.value).toBeNull()
  })

  it('[Stop] cancels the wait only: the message stays, no call follows and the card is not touched', async () => {
    const { session, source, countOf, flowStatus, failNext } = flowRig()
    await openScope(session)
    failNext('startChatRun', locked())
    expect(await session.send('add tests')).toBe(true)
    await settle(6)
    expect(session.followUp.value?.reason).toBe('flow_run')

    expect(session.flowRunning.value).toBe(true)
    await session.stopRun()
    await settle(6)
    expect(session.followUp.value).toBeNull()
    expect(session.flowRunning.value).toBe(false)
    expect(statusLine(session, 'follow_up_flow_waiting')).toBeUndefined()
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
    expect(session.state.turns.some((t) => t.seq === 101)).toBe(true)
    expect(countOf('cancelRun')).toBe(0)
    expect('cancelChatStart' in source).toBe(false)

    flowStatus.value = 'idle'
    await flowTick(clock)
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(1)
  })

  it('the line\'s [Stop] (cancelFlowWait) does the same', async () => {
    const { session, countOf, flowStatus, failNext } = flowRig()
    await openScope(session)
    failNext('startChatRun', locked())
    expect(await session.send('add tests')).toBe(true)
    await settle(6)
    session.cancelFlowWait()
    flowStatus.value = 'idle'
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(1)
    expect(session.followUp.value).toBeNull()
  })

  it('409 run_in_progress of a card\'s run (not this chat\'s): not followed as the chat\'s run, it waits for the slot', async () => {
    const card = { runId: 'card-run', status: 'running', endReason: null, docRef: 'p.m.0001.0010-T', actionScope: 'task', groupId: FU_SCOPE.groupId } as AiRunState
    const { session, countOf, failNext } = flowRig({ value: null }, { runDetails: { 'card-run': card } })
    await openScope(session)
    failNext('startChatRun', Object.assign(new ConversationRequestError('busy', 409, 'run_in_progress'), { runId: 'card-run' }))
    expect(await session.send('fix the typo')).toBe(true)
    await settle(6)
    // first the run is looked at (it could be another tab's run of this chat) …
    expect(session.state.runId).toBe('card-run')
    await flowTick(clock)
    // … it is a card's: no run line, no "result unconfirmed", the message waits for the Flow.
    expect(session.state.runId).toBeNull()
    expect(statusLine(session, 'run_result_unconfirmed')).toBeUndefined()
    expect(statusLine(session, 'run_running')).toBeUndefined()
    expect(session.followUp.value).toMatchObject({ reason: 'flow_run', waitingSeqs: [101] })
    expect(errorLines(session)).toEqual([])

    // the slot is free (the Flow has no locked run): one call.
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
    expect(session.state.runId).toBe('run-1')
    expect(session.followUp.value).toBeNull()
  })

  it('409 run_in_progress of this chat\'s own run (another tab) is still followed as before', async () => {
    const reply = { chatId: FU_CHAT_A, turn: turn(102, 'ai', 'answered', null, { basedOnSeq: 101 }) }
    const { session, countOf, failNext } = flowRig({ value: 'running' }, { runs: { 'run-x': ['running', 'finished'] }, replies: { 'run-x': reply } })
    await openScope(session)
    failNext('startChatRun', Object.assign(new ConversationRequestError('busy', 409, 'run_in_progress'), { runId: 'run-x' }))
    expect(await session.send('question')).toBe(true)
    await settle(6)
    await clock.advance(RUN_POLL_MS)
    await settle(6)
    expect(session.state.runId).toBe('run-x')
    expect(session.followUp.value?.reason).toBe('run')
    await flowTick(clock)
    await flowTick(clock)
    expect(session.state.runId).toBeNull()
    expect(countOf('fetchFlowRunStatus')).toBe(0)
  })

  it('F5 while it waits: the new screen shows the wait again and answers once the Flow run is over', async () => {
    const first = flowRig()
    await openScope(first.session)
    first.failNext('startChatRun', locked())
    expect(await first.session.send('rename the file')).toBe(true)
    await settle(6)
    first.session.dispose() // the reload: a new session on the same browser storage and server.

    first.flowStatus.value = 'running'
    const session = first.reload()
    await openScope(session)
    expect(session.followUp.value).toMatchObject({ reason: 'flow_run', waitingSeqs: [101] })
    expect(waitingSeqs(session)).toEqual([101])
    expect(first.countOf('startChatRun')).toBe(1)

    await flowTick(clock)
    expect(first.countOf('startChatRun')).toBe(1)
    first.flowStatus.value = 'idle'
    await flowTick(clock)
    expect(first.countOf('startChatRun')).toBe(2)
    expect(session.followUp.value).toBeNull()
  })

  it('sent from another chat (off screen): the refusal waits for that chat, and opening it goes on waiting', async () => {
    const { session, countOf, callsOf, once, failNext, flowStatus } = flowRig()
    await openScope(session)
    // the message leaves for A, then the screen moves to B before its AI call runs.
    let release: () => void = () => undefined
    once('postTurn', async (_chatId: string, input: { body: string }) => {
      await new Promise<void>((resolve) => { release = resolve })
      const saved = turn(101, 'user', input.body, '2026-11-22T10:00:00Z')
      return { turn: saved, headSeq: 101 }
    })
    failNext('startChatRun', locked())
    const sent = session.send('edit while away')
    await settle(6)
    await session.selectChat(FU_CHAT_B)
    await settle(6)
    release()
    expect(await sent).toBe(true)
    await settle(6)
    expect(countOf('startChatRun')).toBe(1)
    expect(callsOf('startChatRun')[0][0]).toBe(FU_CHAT_A)
    expect(countOf('recordChatError')).toBe(0)
    expect(readFollowUps('guest', FU_CHAT_A)).toMatchObject([{ seq: 101, flow: true }])
    // B waits for nothing.
    expect(session.followUp.value).toBeNull()

    await session.selectChat(FU_CHAT_A)
    await settle(8)
    expect(session.followUp.value?.reason).toBe('flow_run')
    flowStatus.value = 'idle'
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
    expect(callsOf('startChatRun')[1][0]).toBe(FU_CHAT_A)
  })

  it('the Designer\'s run lock going off wakes the wait at once', async () => {
    const { session, countOf, failNext, flowStatus } = flowRig()
    await openScope(session)
    failNext('startChatRun', locked())
    expect(await session.send('go')).toBe(true)
    await settle(6)
    flowStatus.value = 'idle'
    session.wakeFlowWait()
    await settle(8)
    expect(countOf('startChatRun')).toBe(2)
  })

  it('a bare [Invoke AI] refused for the Flow waits too (answers the chat as it stands)', async () => {
    const { session, countOf, failNext, flowStatus } = flowRig()
    await openScope(session)
    failNext('startChatRun', locked())
    await session.invokeAi()
    await settle(6)
    expect(session.followUp.value).toMatchObject({ reason: 'flow_run', count: 0 })
    const line = statusLine(session, 'follow_up_flow_waiting')
    expect(line && line.kind === 'status' ? line.activity.text : 'x').toBeNull()
    flowStatus.value = 'idle'
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
    expect(session.followUp.value).toBeNull()
  })

  it('another failure on the retry ends the wait with that error (no loop)', async () => {
    const { session, countOf, failNext, flowStatus } = flowRig()
    await openScope(session)
    failNext('startChatRun', locked())
    failNext('startChatRun', new ConversationRequestError('bad', 500, 'internal'))
    expect(await session.send('go')).toBe(true)
    await settle(6)
    flowStatus.value = 'idle'
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
    expect(session.followUp.value).toBeNull()
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
    await flowTick(clock)
    await flowTick(clock)
    expect(countOf('startChatRun')).toBe(2)
  })
})
