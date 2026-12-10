import { describe, expect, it } from 'vitest'
import type { AiRunState } from '@/features/conversation/types'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { RECOVERY_CHAT_A, RECOVERY_SCOPE, recoveryCallsOf, openSession } from '@testkit/seed/features/conversation/recoverySession'
import { settle } from '@testkit/time/settle'

describe('how an ended run is told on the timeline', () => {
  it.each([1, 2, 3, 4, 5, 6])('condition %s ends with the expected status lines and reads', async (condition) => {
    const reply = conversationTurn(2, 'ai', 'isolated reply', null, { sourceRunId: 'r1' })
    // Each pause of the run poll waits until the test lets it go.
    const waiting: Array<() => void> = []
    const sleep = () => new Promise<void>((resolve) => { waiting.push(resolve) })
    const finishedRun: AiRunState = {
      runId: 'r1', status: 'finished', docRef: RECOVERY_CHAT_A, actionScope: 'chat', groupId: RECOVERY_SCOPE.groupId,
      endReason: condition === 4 ? 'timeout' : condition === 6 ? 'cancelled' : 'exited',
      outcome: condition === 5 ? null : condition === 4 || condition === 6 ? 'none' : 'complete',
      exitCode: condition === 5 || condition === 4 || condition === 6 ? null : 0,
    }
    const { session, calls, data, once } = await openSession(
      {
        chats: [{ id: RECOVERY_CHAT_A, title: 'isolated chat', updatedAt: null }],
        turns: { [RECOVERY_CHAT_A]: [conversationTurn(1, 'user', 'isolated input'), ...(condition === 2 ? [reply] : [])] },
        activeRun: condition === 2 ? 'r1' : null,
      },
      { session: { sleep }, overrides: { startChatRun: async () => 'r1', fetchRun: async () => finishedRun } },
    )
    const readsAtOpen = recoveryCallsOf(calls, 'fetchTurns').length
    if (condition === 3) for (let i = 0; i < 10; i++) once('fetchTurns', async () => { throw new Error('isolated GET failure') })
    if (condition !== 2) await session.invokeAi()
    if (condition === 1 || condition === 4 || condition === 6) data.turns[RECOVERY_CHAT_A].push(reply)
    for (let attempt = 0; attempt < 3; attempt++) {
      waiting.shift()?.()
      await settle()
    }

    const codes = session.state.activities.filter((a) => a.kind === 'status').map((a) => (a.kind === 'status' ? a.code : ''))
    const expected = condition === 3 ? ['run_query_unconfirmed'] : condition === 4 ? ['run_failed']
      : condition === 5 ? ['run_result_unconfirmed'] : condition === 6 ? ['run_cancelled'] : []
    expect(codes).toEqual(expected)
    expect(recoveryCallsOf(calls, 'fetchTurns').length - readsAtOpen).toBe(condition === 3 ? 3 : 1)
    expect(recoveryCallsOf(calls, 'startChatRun')).toHaveLength(condition === 2 ? 0 : 1)
    expect(recoveryCallsOf(calls, 'postTurn')).toHaveLength(0)
    expect(session.running.value).toBe(false)
  })
})
