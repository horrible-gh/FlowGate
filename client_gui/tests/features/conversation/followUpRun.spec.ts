import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { readFollowUps } from '@/features/conversation/followUps'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import {
  endRun, FU_CHAT_A, FU_CHAT_B, finishedRun, followUpLine, followUpRig, openScope, runState, waitingSeqs,
} from '@testkit/seed/features/conversation/followUpRig'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  localStorage.clear()
})

describe('one follow-up after the running answer', () => {
  it('a second message waits (Waiting + the follow-up line), then is answered once the first answer ends', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    expect(rig.session.state.runId).toBe('run-live')

    expect(await rig.session.send('also the sign-up screen')).toBe(true)
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(0)
    expect(waitingSeqs(rig.session)).toEqual([101])
    expect(rig.session.followUp.value).toMatchObject({ chatId: FU_CHAT_A, reason: 'run', waitingSeqs: [101], count: 1 })
    expect(followUpLine(rig.session)).toBeTruthy()

    await endRun(clock, rig.data)
    expect(rig.countOf('startChatRun')).toBe(1)
    expect(rig.callsOf('startChatRun')[0][0]).toBe(FU_CHAT_A)
    // the follow-up started: the marks and the line go.
    expect(waitingSeqs(rig.session)).toEqual([])
    expect(followUpLine(rig.session)).toBeUndefined()
    expect(rig.session.followUp.value).toBeNull()
  })

  it('carries the mode after the answer ended, never the mode the running answer had', async () => {
    const rig = followUpRig({
      settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai', sourceAccessMode: 'read_only', sourceAccessNextMode: 'edit' },
    })
    await openScope(rig.session)
    await rig.session.refreshSourceMode()
    expect(rig.session.state.settings.sourceAccessMode).toBe('read_only')
    expect(await rig.session.send('now fix it')).toBe(true)
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(0)

    rig.data.settings.sourceAccessMode = 'edit'
    rig.data.settings.sourceAccessNextMode = undefined
    await endRun(clock, rig.data)
    expect(rig.callsOf('startChatRun').map((args) => args[4])).toEqual(['edit'])
  })

  it('three messages: one follow-up only, on the AI of the latest, and the line counts them', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    expect(await rig.session.send('one')).toBe(true)
    expect(await rig.session.send('two')).toBe(true)
    rig.session.selectProvider('sonnet')
    expect(await rig.session.send('three')).toBe(true)
    await settle(6)
    expect(waitingSeqs(rig.session)).toEqual([101, 102, 103])
    const line = followUpLine(rig.session)
    expect(line && line.kind === 'status' ? line.activity : null).toMatchObject({ code: 'follow_up_waiting', text: '3' })

    await endRun(clock, rig.data)
    expect(rig.countOf('startChatRun')).toBe(1)
    expect(rig.callsOf('startChatRun')[0][1]).toBe('sonnet')
  })

  it('never calls twice for the same message: a follow-up that ends without answering does not call again', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    expect(await rig.session.send('one more')).toBe(true)
    await endRun(clock, rig.data)
    await settle(6)
    // run-live ended -> run-1 (the follow-up) started and ended without a reply: no third run.
    expect(rig.countOf('startChatRun')).toBe(1)
    expect(rig.session.state.runId).toBeNull()
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
  })

  it('no follow-up when the answer read the waiting message (based_on_seq)', async () => {
    const rig = followUpRig({
      replies: { 'run-live': { chatId: FU_CHAT_A, turn: turn(102, 'ai', 'answered both', null, { basedOnSeq: 101 }) } },
    })
    await openScope(rig.session)
    expect(await rig.session.send('one more')).toBe(true)
    await endRun(clock, rig.data)
    expect(rig.countOf('startChatRun')).toBe(0)
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
  })

  it('stale_since_seq on the answer: the message it did not see gets the follow-up', async () => {
    const rig = followUpRig({
      replies: { 'run-live': { chatId: FU_CHAT_A, turn: turn(102, 'ai', 'answered the first only', null, { staleSinceSeq: 101 }) } },
    })
    await openScope(rig.session)
    expect(await rig.session.send('one more')).toBe(true)
    await endRun(clock, rig.data)
    expect(rig.countOf('startChatRun')).toBe(1)
  })

  it('[Save only] (send action none): no Waiting, no line, no follow-up', async () => {
    const rig = followUpRig({ settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'none' } })
    await openScope(rig.session)
    expect(await rig.session.send('just a note')).toBe(true)
    await settle(6)
    expect(waitingSeqs(rig.session)).toEqual([])
    expect(followUpLine(rig.session)).toBeUndefined()
    await endRun(clock, rig.data)
    expect(rig.countOf('startChatRun')).toBe(0)
  })

  it('after [Stop] (the run ends cancelled) there is no follow-up; the message stays stored', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    expect(await rig.session.send('one more')).toBe(true)
    await settle(6)
    await rig.session.stopRun()
    expect(rig.callsOf('cancelRun')).toContainEqual(['run-live'])
    rig.data.runDetails['run-live'] = finishedRun('run-live', 'cancelled')
    await endRun(clock, rig.data)
    expect(rig.session.state.runId).toBeNull()
    expect(rig.countOf('startChatRun')).toBe(0)
    expect(waitingSeqs(rig.session)).toEqual([])
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
    expect(rig.data.turns[FU_CHAT_A].some((t) => t.body === 'one more')).toBe(true)
  })

  it('after a failed run there is no follow-up', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    expect(await rig.session.send('one more')).toBe(true)
    await settle(6)
    rig.data.runDetails['run-live'] = finishedRun('run-live', 'worker_error', { succeeded: false } as Parameters<typeof finishedRun>[2])
    await endRun(clock, rig.data)
    expect(rig.session.state.runId).toBeNull()
    expect(rig.countOf('startChatRun')).toBe(0)
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
  })
})

// [중지] lets the screen go as soon as the server takes the stop. The run's end is still read behind it and
// judged when it really ends; the next call waits for that end and reads the settings before it is sent (a cancelled
// edit-once is over: that call reads), and a call the server held back is never lost.
describe('[Stop] lets the screen go at once', () => {
  it('the input opens when the server takes the stop; the end is read and judged when the run really ends', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    expect(await rig.session.send('one more')).toBe(true)
    await settle(6)
    await rig.session.stopRun()
    expect(rig.session.state.runId).toBeNull()
    expect(rig.session.state.cancelling).toBe(false)
    rig.data.runDetails['run-live'] = runState('run-live', 'finished')
    await endRun(clock, rig.data)
    expect(rig.session.state.activities.some((a) => a.kind === 'status' && a.code === 'run_cancelled')).toBe(true)
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
    expect(rig.countOf('startChatRun')).toBe(0)
  })

  it('a call after the stop waits for the stopped run to end and reads the settings before it is sent', async () => {
    const rig = followUpRig({ settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai', sourceAccessMode: 'edit_once' } })
    await openScope(rig.session)
    await rig.session.stopRun()
    expect(rig.session.state.runId).toBeNull()
    const pressing = rig.session.invokeAi()
    await settle(6)
    expect(rig.session.state.runId).toBe('starting')
    expect(rig.countOf('startChatRun')).toBe(0)
    // the stopped edit-once is over on the server, then the stopped run ends
    rig.data.settings.sourceAccessMode = 'read_only'
    rig.data.runDetails['run-live'] = runState('run-live', 'finished')
    await endRun(clock, rig.data)
    await pressing
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(1)
    expect(rig.callsOf('startChatRun')[0]?.[4]).toBe('read_only')
    expect(rig.session.state.settings.sourceAccessMode).toBe('read_only')
  })

  it('a call held back while the stopped run is cleaned up goes on off screen when its chat is left', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    await rig.session.stopRun()
    rig.data.runDetails['run-live'] = runState('run-live', 'finished')
    rig.failNext('startChatRun', new ConversationRequestError('cleaning up', 409, 'start_pending', 'run-live'))
    const pressing = rig.session.invokeAi()
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(1)
    await rig.session.selectChat(FU_CHAT_B)
    await endRun(clock, rig.data)
    await pressing
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(2)
    expect(rig.callsOf('startChatRun')[1][0]).toBe(FU_CHAT_A)
  })
})
