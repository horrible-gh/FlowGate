import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import {
  followUpAnswered, readFollowUps, turnReadUpTo, waitingFollowUps, waitingMessageSeqs, withFollowUp, writeFollowUps, type FollowUpMark,
} from '@/features/conversation/followUps'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import {
  endRun, FU_CHAT_A, FU_CHAT_B, finishedRun, followUpLine, followUpRig, openScope, waitingSeqs,
} from '@testkit/seed/features/conversation/followUpRig'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  localStorage.clear()
})

describe('judged from the chat, not the screen', () => {
  it('F5 while the run goes on: the new screen shows Waiting again and answers once the run ends', async () => {
    const first = followUpRig()
    await openScope(first.session)
    expect(await first.session.send('one more')).toBe(true)
    await settle(6)
    first.session.dispose() // the reload

    const session = first.reload()
    await openScope(session)
    expect(session.state.runId).toBe('run-live')
    expect(waitingSeqs(session)).toEqual([101])
    expect(followUpLine(session)).toBeTruthy()
    expect(first.countOf('startChatRun')).toBe(0)

    await endRun(clock, first.data)
    expect(first.countOf('startChatRun')).toBe(1)
  })

  it('F5 after the run ended (nobody watched its end): opening the chat answers once', async () => {
    const first = followUpRig()
    await openScope(first.session)
    expect(await first.session.send('one more')).toBe(true)
    await settle(6)
    first.session.dispose()
    first.data.activeRun = null
    first.data.runs['run-live'] = ['finished']

    await openScope(first.reload())
    expect(first.countOf('startChatRun')).toBe(1)
    expect(first.callsOf('startChatRun')[0][0]).toBe(FU_CHAT_A)
  })

  it('F5 after a stop: the chat\'s last run (cancelled) decides — no follow-up', async () => {
    const first = followUpRig()
    await openScope(first.session)
    expect(await first.session.send('one more')).toBe(true)
    await settle(6)
    first.session.dispose()
    first.data.activeRun = null
    first.data.runDetails['run-live'] = finishedRun('run-live', 'cancelled')

    await openScope(first.reload())
    expect(first.countOf('startChatRun')).toBe(0)
    expect(readFollowUps('guest', FU_CHAT_A)).toEqual([])
  })

  it('another chat, then back: the message is still answered once', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    expect(await rig.session.send('one more')).toBe(true)
    await settle(6)
    await rig.session.selectChat(FU_CHAT_B)
    await endRun(clock, rig.data)
    expect(rig.countOf('startChatRun')).toBe(0) // nothing runs in a chat that is not open
    rig.data.activeRun = null
    rig.data.runs['run-live'] = ['finished']
    await rig.session.selectChat(FU_CHAT_A)
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(1)
    expect(rig.callsOf('startChatRun')[0][0]).toBe(FU_CHAT_A)
  })

  it('another tab already runs the chat (409 run_in_progress): that run is followed, then one follow-up', async () => {
    const rig = followUpRig({ activeRun: null, runs: { 'run-tab': ['running', 'finished'] } })
    await openScope(rig.session)
    rig.failNext('startChatRun', new ConversationRequestError('busy', 409, 'run_in_progress', 'run-tab'))
    expect(await rig.session.send('one more')).toBe(true)
    await settle(6)
    expect(rig.session.state.runId).toBe('run-tab')
    expect(waitingSeqs(rig.session)).toEqual([101])
    await endRun(clock, rig.data)
    expect(rig.countOf('startChatRun')).toBe(2)
    expect(rig.session.state.runId).not.toBe('run-tab')
  })
})

describe('followUps.ts', () => {
  const mark = (seq: number, extra: Partial<FollowUpMark> = {}): FollowUpMark => ({ seq, providerId: 'opus', at: Date.now(), ...extra })

  it('what an AI turn read: based_on_seq, else before stale_since_seq, else nothing known', () => {
    expect(turnReadUpTo(turn(5, 'ai', 'x', null, { basedOnSeq: 4 }))).toBe(4)
    expect(turnReadUpTo(turn(5, 'ai', 'x', null, { staleSinceSeq: 3 }))).toBe(2)
    expect(turnReadUpTo(turn(5, 'ai', 'x'))).toBe(-1)
    const turns = [turn(3, 'user', 'q'), turn(4, 'user', 'q2'), turn(5, 'ai', 'a', null, { staleSinceSeq: 4 })]
    expect(followUpAnswered(turns, 3)).toBe(true)
    expect(followUpAnswered(turns, 4)).toBe(false)
    expect(waitingFollowUps(turns, [mark(3), mark(4), mark(4.5, { auto: true })]).map((m) => m.seq)).toEqual([4])
    expect(waitingMessageSeqs(turns, [mark(3), mark(4)])).toEqual([4])
  })

  it('kept per user and chat; expired and malformed marks are left out; an auto mark stays auto', () => {
    writeFollowUps('u1', FU_CHAT_A, [mark(7), mark(3, { at: Date.now() - 25 * 60 * 60 * 1000 })])
    localStorage.setItem('flowgate.user.u1.chat.followups.x', '{"bad":1}')
    expect(readFollowUps('u1', FU_CHAT_A).map((m) => m.seq)).toEqual([7])
    expect(readFollowUps('u2', FU_CHAT_A)).toEqual([])
    expect(readFollowUps('u1', 'x')).toEqual([])
    expect(withFollowUp([mark(7, { auto: true })], mark(7, { providerId: 'sonnet' }))).toEqual([expect.objectContaining({ seq: 7, providerId: 'sonnet', auto: true })])
    writeFollowUps('u1', FU_CHAT_A, [])
    expect(localStorage.getItem('flowgate.user.u1.chat.followups.' + FU_CHAT_A)).toBeNull()
  })
})
