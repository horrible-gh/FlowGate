import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { readFollowUps } from '@/features/conversation/followUps'
import type { AiRunState } from '@/features/conversation/types'
import {
  endRun, FU_CHAT_A, followUpRig, openScope, runState, waitingChat,
} from '@testkit/seed/features/conversation/followUpRig'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  localStorage.clear()
})

describe('[Stop now and reply again] replies after the stop', () => {
  it('stops the run like [Stop] and, once the run has ended, answers once with the new message', async () => {
    const { session, data, callsOf, countOf } = await waitingChat()

    await session.replyNow()
    expect(countOf('cancelRun')).toBe(1)
    expect(callsOf('cancelRun')).toContainEqual(['run-live'])
    expect(session.state.cancelling).toBe(true)

    data.runDetails['run-live'] = runState('run-live', 'finished') // the stop took effect: cancelled
    await endRun(clock, data)
    expect(countOf('startChatRun')).toBe(1)
    expect(callsOf('startChatRun')[0][0]).toBe(FU_CHAT_A)
    // the stopped run is recorded as a stopped run (what [중지] leaves), the follow-up marks are spent.
    expect(session.state.activities.some((a) => a.kind === 'status' && a.code === 'run_cancelled')).toBe(true)
    expect(session.followUp.value).toBeNull()
    expect(readFollowUps('guest', FU_CHAT_A).every((m) => m.auto && !m.replyNow)).toBe(true)
  })

  it('does not start the new run before the stop is confirmed (the run is still running)', async () => {
    const { session, countOf, data } = await waitingChat()

    await session.replyNow()
    await settle(6)
    // cancelRun was sent but the run has not ended: nothing else starts, the line shows the stop under way.
    expect(countOf('cancelRun')).toBe(1)
    expect(countOf('startChatRun')).toBe(0)
    expect(session.state.runId).toBe('run-live')
    expect(session.followUp.value).toMatchObject({ stopping: true })

    data.runDetails['run-live'] = runState('run-live', 'finished')
    await endRun(clock, data)
    expect(countOf('startChatRun')).toBe(1)
  })

  it('pressing twice sends one stop and starts one run', async () => {
    const { session, countOf, data } = await waitingChat()

    await Promise.all([session.replyNow(), session.replyNow()])
    await session.replyNow()
    expect(countOf('cancelRun')).toBe(1)

    data.runDetails['run-live'] = runState('run-live', 'finished')
    await endRun(clock, data)
    await session.replyNow() // after it all: nothing waits any more
    await settle(6)
    expect(countOf('cancelRun')).toBe(1)
    expect(countOf('startChatRun')).toBe(1)
  })

  it('with several waiting messages: one stop, one new run for all of them', async () => {
    const { session, countOf, data } = await waitingChat()
    expect(await session.send('and the sign-up page too')).toBe(true)
    await settle(6)
    expect(session.followUp.value).toMatchObject({ waitingSeqs: [101, 102], count: 2 })

    await session.replyNow()
    data.runDetails['run-live'] = runState('run-live', 'finished')
    await endRun(clock, data)
    expect(countOf('cancelRun')).toBe(1)
    expect(countOf('startChatRun')).toBe(1)
  })

  it('is not there without a waiting message: no followUp, and replyNow stops nothing', async () => {
    const { session, countOf } = followUpRig()
    await openScope(session)
    expect(session.state.runId).toBe('run-live')
    expect(session.followUp.value).toBeNull()
    await session.replyNow()
    expect(countOf('cancelRun')).toBe(0)
  })

  it('a message sent with [Save only] does not make the button appear', async () => {
    const rig = followUpRig({ settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'none' } })
    await openScope(rig.session)
    expect(await rig.session.send('just a note')).toBe(true)
    await settle(6)
    expect(rig.session.followUp.value).toBeNull()
    await rig.session.replyNow()
    expect(rig.countOf('cancelRun')).toBe(0)
  })

  it('a refused stop leaves the run and the waiting message as they were: no new run, the button can be pressed again', async () => {
    const { session, countOf, data, failNext } = await waitingChat()
    failNext('cancelRun', new ConversationRequestError('refused', 500, 'cancel_failed'))

    await session.replyNow()
    await settle(6)
    expect(session.state.runId).toBe('run-live')
    expect(session.state.cancelling).toBe(false)
    expect(session.followUp.value).toMatchObject({ stopping: false, count: 1 })
    expect(readFollowUps('guest', FU_CHAT_A).some((m) => m.replyNow)).toBe(false)
    expect(countOf('startChatRun')).toBe(0)

    // pressed again, this time the stop is accepted.
    await session.replyNow()
    expect(countOf('cancelRun')).toBe(2)
    data.runDetails['run-live'] = runState('run-live', 'finished')
    await endRun(clock, data)
    expect(countOf('startChatRun')).toBe(1)
  })

  it('a failed run is not answered again, even though the stop was pressed', async () => {
    const { session, countOf, data } = await waitingChat()
    await session.replyNow()
    data.runDetails['run-live'] = runState('run-live', 'finished', { endReason: 'worker_error', succeeded: false } as Partial<AiRunState>)
    await endRun(clock, data)
    expect(session.state.runId).toBeNull()
    expect(countOf('startChatRun')).toBe(0)
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
  })

  it('a plain [Stop] after an unanswered stop request cancels the new call (it is the person giving up)', async () => {
    const { session, countOf, data, failNext } = await waitingChat()
    // the stop got no answer (network): it may have arrived, so the press stays — until the person presses [중지].
    failNext('cancelRun', new ConversationRequestError('no answer', null, null))
    await session.replyNow()
    await settle(6)
    expect(session.state.cancelling).toBe(false)
    expect(readFollowUps('guest', FU_CHAT_A).some((m) => m.replyNow)).toBe(true)
    expect(session.followUp.value).toMatchObject({ stopping: true })

    await session.stopRun()
    expect(readFollowUps('guest', FU_CHAT_A).some((m) => m.replyNow)).toBe(false)
    data.runDetails['run-live'] = runState('run-live', 'finished')
    await endRun(clock, data)
    expect(countOf('startChatRun')).toBe(0)
  })

  it('[Stop] alone still never calls again ', async () => {
    const { session, countOf, data } = await waitingChat()
    await session.stopRun()
    data.runDetails['run-live'] = runState('run-live', 'finished')
    await endRun(clock, data)
    expect(countOf('startChatRun')).toBe(0)
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
  })

  it('F5 between the press and the confirmed stop: the new screen still answers once', async () => {
    const first = await waitingChat()
    await first.session.replyNow()
    first.session.dispose() // the reload
    first.data.activeRun = null
    first.data.runDetails['run-live'] = runState('run-live', 'finished')

    await openScope(first.reload())
    await settle(6)
    expect(first.countOf('startChatRun')).toBe(1)
    expect(first.callsOf('startChatRun')[0][0]).toBe(FU_CHAT_A)
  })

  it('edit mode: the line knows the stop may leave an edit half done (the run\'s own access wins once it is read)', async () => {
    const { session } = await waitingChat({ settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai', sourceAccessMode: 'edit' } })
    // an adopted run (F5): its detail is not read yet, the chat's mode stands in.
    expect(session.followUp.value).toMatchObject({ editsFiles: true })
  })

  it('read mode: no edit warning', async () => {
    const { session } = await waitingChat({ settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai', sourceAccessMode: 'read_only' } })
    expect(session.followUp.value).toMatchObject({ editsFiles: false })
  })

  it('a run started here in edit mode (the press pins the access) warns', async () => {
    const rig = followUpRig({
      activeRun: null,
      settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai', sourceAccessMode: 'edit' },
      runs: { 'run-1': ['running', 'running', 'finished'] },
    })
    await openScope(rig.session)
    await rig.session.invokeAi()
    await settle(6)
    expect(rig.session.state.runId).toBe('run-1')
    expect(await rig.session.send('no, the other one')).toBe(true)
    await settle(6)
    expect(rig.session.followUp.value).toMatchObject({ count: 1, editsFiles: true })
  })
})

describe('[Stop now and reply again] keeps the run on screen until it ends', () => {
  it('the run stays on screen until it ends; one that then ends failed is not answered again', async () => {
    const { session, data, countOf } = await waitingChat()
    await session.replyNow()
    await settle(6)
    expect(session.state.runId).toBe('run-live')
    data.runDetails['run-live'] = runState('run-live', 'finished', { endReason: 'worker_error', succeeded: false } as Partial<AiRunState>)
    await endRun(clock, data)
    expect(session.state.runId).toBeNull()
    expect(countOf('startChatRun')).toBe(0)
  })
})
