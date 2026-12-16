import { describe, expect, it } from 'vitest'
import { flowCalled, readFollowUps, withFlowWait, withoutFlowWait, writeFollowUps, type FollowUpMark } from '@/features/conversation/followUps'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { FU_CHAT_A } from '@testkit/seed/features/conversation/followUpRig'

describe('followUps helpers for the Flow wait', () => {
  const mark = (seq: number, extra: Partial<FollowUpMark> = {}): FollowUpMark => ({ seq, providerId: 'opus', at: Date.now(), ...extra })
  const turns = [turn(1, 'user', 'q'), turn(2, 'ai', 'a', null, { basedOnSeq: 1 }), turn(3, 'user', 'later')]

  it('withFlowWait: the called-for marks wait again, every waiting mark waits for the Flow, an answered one is left', () => {
    const next = withFlowWait(turns, [mark(1), mark(3, { auto: true })], mark(4))
    expect(next).toEqual([
      expect.objectContaining({ seq: 1 }),
      expect.objectContaining({ seq: 3, flow: true }),
      expect.objectContaining({ seq: 4, flow: true }),
    ])
    expect(next[0].flow).toBeUndefined()
    expect(next[1].auto).toBeUndefined()
  })

  it('flowCalled / withoutFlowWait, and the flag is kept in storage', () => {
    const marks = [mark(3, { flow: true }), mark(5)]
    expect(flowCalled(marks)).toEqual([expect.objectContaining({ seq: 3, auto: true }), expect.objectContaining({ seq: 5 })])
    expect(flowCalled(marks)[0].flow).toBeUndefined()
    expect(withoutFlowWait(marks).map((m) => m.seq)).toEqual([5])
    writeFollowUps('u1', FU_CHAT_A, marks)
    expect(readFollowUps('u1', FU_CHAT_A)).toEqual([expect.objectContaining({ seq: 3, flow: true }), expect.not.objectContaining({ flow: true })])
  })
})
