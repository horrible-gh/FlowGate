import { beforeEach, describe, expect, it } from 'vitest'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import {
  endRun, FU_CHAT_A, FU_CHAT_B, followUpRig, openScope, runsGoOn,
} from '@testkit/seed/features/conversation/followUpRig'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// A message sent while the chat's AI answers is stored at once and shown as waiting; its AI call is not started next to the
// running one but once that run has ended (one follow-up per chat), unless the answer already read it.
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  localStorage.clear()
})

describe('sending while the AI answers', () => {
  it('stores the message at once, marks it Waiting and starts no second run while the first runs', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    expect(rig.session.state.runId).toBe('run-live')

    expect(await rig.session.send('one more thing')).toBe(true)
    await settle(6)
    expect(rig.countOf('postTurn')).toBe(1)
    expect(rig.countOf('startChatRun')).toBe(0)
    const sent = rig.session.timeline.value.find((item) => item.kind === 'message' && item.turn.body === 'one more thing')
    expect(sent).toMatchObject({ kind: 'message', pending: false, waiting: true })
    // The earlier messages were seen by the run; they do not wait.
    const first = rig.session.timeline.value.find((item) => item.kind === 'message' && item.turn.seq === 1)
    expect(first && 'waiting' in first ? first.waiting : undefined).toBeUndefined()

    // A second message while the same run goes on: still one follow-up, on the AI of the latest message.
    rig.session.selectProvider('sonnet')
    expect(await rig.session.send('and this')).toBe(true)
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(0)
    expect(rig.session.timeline.value.filter((item) => item.kind === 'message' && 'waiting' in item && item.waiting)).toHaveLength(2)
  })

  it('starts one follow-up call once the run has ended, then the Waiting marks go', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    rig.data.activeRun = null
    rig.session.selectProvider('sonnet')
    expect(await rig.session.send('one more thing')).toBe(true)
    expect(await rig.session.send('and this')).toBe(true)
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(0)

    await endRun(clock, rig.data)
    expect(rig.countOf('startChatRun')).toBe(1)
    expect(rig.callsOf('startChatRun')[0][0]).toBe(FU_CHAT_A)
    expect(rig.callsOf('startChatRun')[0][1]).toBe('sonnet')
    // The call names both waiting messages, so its context holds them whatever the chat's "latest N" setting is.
    expect(rig.callsOf('startChatRun')[0].slice(5)).toEqual([undefined, [101, 102]])
    expect(rig.session.timeline.value.some((item) => item.kind === 'message' && 'waiting' in item && item.waiting)).toBe(false)
  })

  it('starts no follow-up when the answer already read the waiting message', async () => {
    // postTurn numbers the first sent message 101; the run's answer (102) was written having read it.
    const rig = followUpRig({
      replies: { 'run-live': { chatId: FU_CHAT_A, turn: turn(102, 'ai', 'answered both', null, { basedOnSeq: 101 }) } },
    })
    await openScope(rig.session)
    rig.data.activeRun = null
    expect(await rig.session.send('one more thing')).toBe(true)
    await endRun(clock, rig.data)
    expect(rig.session.state.runId).toBeNull()
    expect(rig.countOf('startChatRun')).toBe(0)
  })

  it('a message sent without a run starts its call at once, as before', async () => {
    const rig = followUpRig({ activeRun: null, runs: {} })
    await openScope(rig.session)
    expect(await rig.session.send('hello')).toBe(true)
    await settle(6)
    expect(rig.countOf('startChatRun')).toBe(1)
    expect(rig.callsOf('startChatRun')[0]).toHaveLength(5) // no message waits: nothing is named
  })

  it('leaving the chat drops the follow-up (the message stays stored)', async () => {
    const rig = followUpRig()
    await openScope(rig.session)
    rig.data.activeRun = null
    expect(await rig.session.send('one more thing')).toBe(true)
    await settle(6)
    await rig.session.selectChat(FU_CHAT_B)
    await runsGoOn(clock)
    expect(rig.countOf('startChatRun')).toBe(0)
    expect(rig.data.turns[FU_CHAT_A].some((t) => t.body === 'one more thing')).toBe(true)
  })
})
